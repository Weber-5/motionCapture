"""Live ChArUco hints and repeatable, packet-indexed fitting of verified MJPEG takes."""

import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import perf_counter

import av
import cv2
import numpy as np

from . import calibration as cal
from .layout import NAMES, SIZE
from .recording import timestamps

STRIDE = 6
MAX_SAMPLES = 4096  # per camera, excess samples are processed offline
CACHE = "intrinsics.views.json"
POINTS = cal.BOARD.getChessboardCorners()
POINT_IDS = {tuple(point): idx for idx, point in enumerate(POINTS)}
CELLS = ("左上", "上方", "右上", "左侧", "中心", "右侧", "左下", "下方", "右下")


def _signature(square_mm):
    return {
        "version": 1,
        "opencv": cv2.__version__,
        "av": av.__version__,
        "size": list(SIZE),
        "stride": STRIDE,
        "board": [cal.COLS, cal.ROWS, cal.SQUARE, cal.MARKER, "5x5_100"],
        "square_mm": square_mm,
    }


def _ids(found):
    return np.array([POINT_IDS[tuple(p)] for p in found[0]], dtype=np.int32)


def _subset(views, limit):
    if len(views) <= limit:
        return views
    return [views[i] for i in np.linspace(0, len(views) - 1, limit, dtype=int)]


class Views:
    """Deduplicate corresponding IDs even when the operator returns to an earlier pose."""

    def __init__(self):
        self.accepted = []
        self.seen = np.full((32, len(POINTS), 2), np.nan, dtype=np.float32)
        self.covered = set()
        self.positions = []
        self.last = np.full((len(POINTS), 2), np.nan, dtype=np.float32)
        self.position = -1

    def add(self, found):
        if found is None:
            return False
        n = len(self.accepted)
        ids, uv = _ids(found), found[1]
        # Keep sampling positions on the original sequence of distinct movements.
        # Revisiting a pose must neither add evidence nor shift all later quantiles.
        step = np.linalg.norm(self.last[ids] - uv, axis=1)
        shared = step[np.isfinite(step)]
        if len(shared) < 8 or np.median(shared) >= 3:
            self.last.fill(np.nan)
            self.last[ids] = uv
            self.position += 1
        if n:
            delta = self.seen[:n, ids] - uv
            distance = np.hypot(delta[..., 0], delta[..., 1])
            # Four close pairs are necessary for an overlapping set of at least eight.
            possible = (distance < 3).sum(axis=1) >= 4
            for row in distance[possible]:
                valid = row[np.isfinite(row)]
                if len(valid) >= 8 and np.median(valid) < 3:
                    return False
        if n == len(self.seen):
            self.seen = np.concatenate([self.seen, np.full_like(self.seen, np.nan)])
        self.seen[n, ids] = uv
        self.accepted.append(found)
        self.positions.append(self.position)
        grid = np.clip((uv * 3 / SIZE).astype(int), 0, 2)
        self.covered.update((grid[:, 1] * 3 + grid[:, 0]).tolist())
        return True

    def fitting_views(self, limit):
        if len(self.accepted) <= limit:
            return self.accepted
        # Map original time quantiles to nearby unique views, leaving enough
        # unselected entries for later quantiles even after a long repeated pose.
        targets = np.linspace(0, self.position, limit, dtype=int)
        positions = np.asarray(self.positions)
        chosen = []
        first = 0
        for k, target in enumerate(targets):
            stop = len(positions) - (limit - k) + 1
            index = first + int(np.argmin(np.abs(positions[first:stop] - target)))
            chosen.append(self.accepted[index])
            first = index + 1
        return chosen

    def tilt(self, square_mm):
        if len(self.accepted) < 6:
            return None
        try:
            rms, k, d, tilt = cal.estimate_lens(SIZE, _subset(self.accepted, 16), square_mm)
        except cv2.error:
            return None
        if (
            not np.isfinite([rms, tilt, *k.ravel(), *d.ravel()]).all()
            or not (100 < k[0, 0] < 10000 and 100 < k[1, 1] < 10000)
            or not (0 < k[0, 2] < SIZE[0] and 0 < k[1, 2] < SIZE[1])
        ):
            return None
        return round(tilt, 1)


class Detector:
    """Use the same full-resolution FFmpeg conversion in live and offline passes."""

    def __init__(self):
        self.codec = av.CodecContext.create("mjpeg", "r")
        self.codec.options = {"err_detect": "explode"}
        self.detectors = cal._detectors(None)

    def read(self, data):
        frames = self.codec.decode(av.Packet(data))
        if len(frames) != 1 or frames[0].is_corrupt:
            raise ValueError("采样帧损坏")
        frame = frames[0]
        if (frame.width, frame.height) != SIZE or frame.rotation:
            raise ValueError("标定录像应为 1920 × 1080 横屏画面")
        return cv2.cvtColor(frame.to_ndarray(format="bgr24"), cv2.COLOR_BGR2GRAY)

    def detect(self, gray):
        return cal._detect(gray, self.detectors)


def _hint(count, missing, tilt, misses, frozen, stationary):
    if frozen:
        return "画面冻结或完全静止，请检查连接并移动板"
    if misses >= 3:
        return "未识别到板，请靠近、减速并避开遮挡"
    if stationary >= 5:
        return "板面位置重复，请移动并改变倾角"
    if count < 12:
        return f"还需 {12 - count} 个不同视图，缓慢移动并倾斜"
    if tilt is None or tilt < 15:
        return "请绕横轴和竖轴倾斜，跨度至少 15°"
    if missing:
        return "建议补拍" + "、".join(missing[:3])
    return "视图和倾角已达标，停止后复核"


class _Lane:
    def __init__(self, square_mm):
        self.square_mm = square_mm
        self.queue = Queue(maxsize=3)
        self.skipped = self.errors = 0
        self.rows = []
        self.status = {
            "views": 0,
            "covered": [],
            "tilt": None,
            "hint": "等待标定板",
            "outline": None,
        }
        self.views = Views()
        self.tilt = self.previous = self.changed = None
        self.misses = self.stationary = 0

    def submit(self, index, source, host, jpeg, busy):
        if index % STRIDE:
            return
        if busy or index // STRIDE >= MAX_SAMPLES:
            self.skipped += 1
            return
        try:
            self.queue.put_nowait((index, source, host, jpeg))
        except Full:
            self.skipped += 1

    def observe(self, detector, index, source, host, jpeg):
        digest = sha256(jpeg).hexdigest()
        if digest != self.previous:
            self.changed, self.previous = source, digest
        found = detector.detect(detector.read(jpeg))
        ids, uv = (_ids(found).tolist(), found[1].tolist()) if found is not None else ([], [])
        self.rows.append([index, source, host, digest, ids, uv])
        unique = self.views.add(found)
        count = len(self.views.accepted)
        self.misses = self.misses + 1 if found is None else 0
        self.stationary = self.stationary + 1 if found is not None and not unique else 0
        if unique and (count in (6, 9, 12) or (count > 12 and count % 4 == 0)):
            self.tilt = self.views.tilt(self.square_mm)
        missing = [c for i, c in enumerate(CELLS) if i not in self.views.covered]
        frozen = source - self.changed >= 2_000_000_000
        self.status = {
            "views": count,
            "covered": sorted(self.views.covered),
            "tilt": self.tilt,
            "hint": _hint(
                count,
                missing,
                self.tilt,
                self.misses,
                frozen,
                self.stationary,
            ),
            "attention": frozen or self.misses >= 3 or self.stationary >= 5,
            "outline": cal.outline(found),
            "frame": index,
            "source_ns": source,
        }

    def run(self, closed):
        detector = None
        while not closed.is_set() or not self.queue.empty():
            try:
                item = self.queue.get(timeout=0.1)
            except Empty:
                continue
            try:
                if detector is None:
                    detector = Detector()
                self.observe(detector, *item)
            except Exception:  # noqa: BLE001 - optional hints never own the video writer
                self.errors += 1
                detector = None
                self.status = {
                    **self.status,
                    "attention": True,
                    "hint": "检测延迟，停止后补算",
                    "outline": None,
                }


class LiveSweep:
    """One bounded queue per slot. Missing samples always fall back to recorded packets."""

    def __init__(self, square_mm):
        self.square_mm = square_mm
        self.closed = Event()
        self.lanes = {n: _Lane(square_mm) for n in NAMES}
        self.workers = [
            Thread(target=lane.run, args=(self.closed,), name=f"ChArUco {n}", daemon=True)
            for n, lane in self.lanes.items()
        ]
        try:
            for worker in self.workers:
                worker.start()
        except RuntimeError:
            self.closed.set()
            raise

    def snapshot(self):
        return {
            n: {**lane.status, "pending": lane.queue.qsize(), "skipped": lane.skipped + lane.errors}
            for n, lane in self.lanes.items()
        }

    def close(self):
        self.closed.set()
        deadline = perf_counter() + 2
        for worker in self.workers:
            worker.join(max(0, deadline - perf_counter()))

    def save(self, root, info):
        if any(w.is_alive() for w in self.workers):
            return
        data = {
            **_signature(self.square_mm),
            "streams": {
                name: {
                    "packets": info["streams"][name]["packets_sha256"],
                    "timestamps": info["streams"][name]["timestamps_sha256"],
                    "samples": lane.rows,
                }
                for name, lane in self.lanes.items()
            },
        }
        content = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
        with (root / CACHE).open("xb") as output:
            output.write(content)
        info["views_sha256"] = sha256(content).hexdigest()
        info["views_skipped"] = {n: d["skipped"] for n, d in self.snapshot().items()}


def _cache(root, info, square_mm):
    path = root / CACHE
    try:
        if not info.get("views_sha256") or path.stat().st_size > 48 * 1024**2:
            return {}
        content = path.read_bytes()
        if sha256(content).hexdigest() != info["views_sha256"]:
            return {}
        parsed = json.loads(content)
        if any(parsed[k] != v for k, v in _signature(square_mm).items()):
            return {}
        streams = parsed["streams"]
        return streams if isinstance(streams, dict) else {}
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return {}


def _cached_samples(entry, stream, times):
    try:
        if (
            entry["packets"] != stream["packets_sha256"]
            or entry["timestamps"] != stream["timestamps_sha256"]
        ):
            return {}
        records = {}
        for idx, source, host, digest, ids, corners in entry["samples"]:
            if (
                type(idx) is not int
                or idx % STRIDE
                or idx in records
                or not 0 <= idx < len(times)
                or [source, host] != times[idx].tolist()
            ):
                return {}
            found = None
            if ids or corners:
                if (
                    not 10 <= len(ids) <= len(POINTS)
                    or any(type(i) is not int or not 0 <= i < len(POINTS) for i in ids)
                    or len(set(ids)) != len(ids)
                    or cal.BOARD.checkCharucoCornersCollinear(np.int32(ids))
                ):
                    return {}
                uv = np.array(corners, dtype=np.float32)
                if uv.shape != (len(ids), 2) or not ((uv >= 0) & (uv < SIZE)).all():
                    return {}
                found = POINTS[ids], uv
            records[idx] = digest, found
        return records
    except (ValueError, TypeError, IndexError, OverflowError, KeyError, cv2.error):
        return {}


def _scan(path, stream, entry, progress):
    times = timestamps(path)
    samples = _cached_samples(entry, stream, times)
    detector, views = Detector(), Views()
    cached = missed = 0
    with av.open(str(path)) as video:
        index = 0
        for packet in video.demux(video.streams.video[0]):
            if not packet.size:
                continue
            i = index
            index += 1
            if i % STRIDE:
                continue
            expected = (times[i, 0] - times[0, 0]) / 1e9
            if (
                packet.is_corrupt
                or packet.pts is None
                or abs(float(packet.pts * packet.time_base) - expected) > 0.00051
            ):
                raise ValueError(f"{path.parent.name}: 第 {i} 帧与时间戳不一致")
            if i in samples and sha256(packet).hexdigest() == samples[i][0]:
                found = samples[i][1]
                cached += 1
            else:
                found = detector.detect(detector.read(packet))
                missed += 1
            views.add(found)
            if progress and i % (STRIDE * 10) == 0:
                progress(i + 1, len(views.accepted))
        if index != len(times):
            raise ValueError(f"{path.parent.name}: 视频与时间戳帧数不符")
    if not views.accepted:
        raise ValueError(
            f"{path.parent.name}: 未识别到可用标定板，请检查是否有实时画面、板面清晰度及遮挡。"
        )
    return views, cached, missed


def fit_sweep(root, info, square_mm, progress, *, legacy=False):
    """The caller first checks all packet hashes and timestamps, including skipped frames."""
    cache = {} if legacy else _cache(root, info, square_mm)

    def fit(name):
        stream = info["streams"][name]

        def report(frame, count):
            if progress:
                progress(
                    f"镜头标定 · {name} · 第 {frame}/{stream['frames']} 帧 · 已检出 {count} 个有效视图"
                )

        try:
            if legacy:
                return cal.fit_lens(root / name, usb=True, square_mm=square_mm, progress=report)
            path = root / name / "intrinsics.mkv"
            views, cached, missed = _scan(path, stream, cache.get(name, {}), report)
            used = views.fitting_views(40)
            lens = cal.fit_views(name, SIZE, used, square_mm)
            lens.report.update(
                unique_views=len(views.accepted),
                covered_cells=sorted(views.covered),
                cached_samples=cached,
                computed_samples=missed,
            )
            return lens
        except cv2.error as exc:
            raise ValueError(f"{name}: 镜头标定未收敛，请检查清晰度和倾角并重拍") from exc
        except av.FFmpegError as exc:
            raise ValueError(f"{name}: 采样帧解码失败，请检查原片") from exc

    with ThreadPoolExecutor(max_workers=1 if legacy else 4, thread_name_prefix="lens") as pool:
        return dict(zip(NAMES, pool.map(fit, NAMES)))
