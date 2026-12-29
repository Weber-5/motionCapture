"""Mux JPEG packets (native or converted from YUY2) and verify closed takes."""

import json
import os
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
from fractions import Fraction
from hashlib import file_digest, sha256
from pathlib import Path
from queue import Full, Queue

import av
import cv2
import numpy as np

from .devices import STANDARD_MODE, supported
from .layout import FPS, NAMES, SIZE

STAGES = ("intrinsics", "floor", "motion")
MANIFEST = "usb.capture.json"
INCOMPLETE = "usb.incomplete.json"
NS = 1_000_000_000
RESERVE = 256 * 1024**2


def storage(path, bytes_per_second):
    """Reserve space for container indexes, host activity and an orderly close."""
    path = Path(path).resolve()
    while not path.exists():
        if path.parent == path:
            raise OSError("数据盘不可用")
        path = path.parent
    usage = shutil.disk_usage(path)
    free = usage.free
    rate = max(0, round(bytes_per_second))
    usable = max(0, free - RESERVE)
    return {
        "free_bytes": free,
        "total_bytes": getattr(usage, "total", None),
        "bytes_per_second": rate,
        "remaining_s": usable // rate if rate else None,
        "enough": usable > max(1, rate * 5),
    }


def timestamps(path):
    sidecar = path.with_suffix(".timestamps.csv")
    with sidecar.open(encoding="ascii") as f:
        if f.readline().strip() != "source_ns,host_ns":
            raise ValueError("Invalid timestamps header")
        ns = np.loadtxt(f, delimiter=",", dtype=np.int64, ndmin=2, comments=None)
    if len(ns) < 2 or ns.shape[1] != 2 or np.any(np.diff(ns, axis=0) <= 0):
        raise ValueError(f"Invalid or non-increasing timestamps for {path.parent.name}")
    return ns


def precise_times(path):
    """Matroska PTS are rounded to ms. Keep the camera clock for interpolation."""
    if not path.with_suffix(".timestamps.csv").exists():
        return None
    ns = timestamps(path)
    return (ns[:, 0] - ns[0, 0]) / NS


def _stats(ns, rate):
    duration = int(ns[-1, 0] - ns[0, 0]) / NS
    intervals = np.diff(ns[:, 0])
    cycles = intervals.astype(float) * float(rate) / NS
    gaps = cycles > 1.6
    return {
        "frames": len(ns),
        "duration_s": duration,
        "fps": round((len(ns) - 1) / duration, 3),
        "gaps": int(gaps.sum()),
        "estimated_missing": int((np.rint(cycles[gaps]) - 1).sum()),
        "max_gap_ms": round(float(intervals.max()) / 1e6, 3),
        "source_start_ns": int(ns[0, 0]),
        "source_end_ns": int(ns[-1, 0]),
        "host_start_ns": int(ns[0, 1]),
        "host_end_ns": int(ns[-1, 1]),
    }


def _sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


class _Writer:
    def __init__(self, folder, stage, stack, mode):
        folder.mkdir()
        self.name = folder.name
        self.rate = Fraction(*mode["rate"])
        self.check_repeats = mode["format"] == "YUY2" or mode.get("source") == "rng-lens"
        self.previous = None
        self.last_change_ns = 0
        self.repeated = self.longest_repeat_ns = 0
        self.path = folder / f"{stage}.mkv"
        self.timing = stack.enter_context(
            self.path.with_suffix(".timestamps.csv").open("x", encoding="ascii", newline="")
        )
        self.timing.write("source_ns,host_ns\n")
        self.file = stack.enter_context(av.open(str(self.path), mode="w", format="matroska"))
        self.stream = self.file.add_stream("mjpeg", rate=self.rate)
        self.stream.width, self.stream.height = SIZE
        self.stream.pix_fmt = "yuvj422p"
        self.stream.time_base = Fraction(1, 1000)
        self.count = self.nbytes = 0
        self.hash = sha256()
        self.stamps = []

    def push(self, source_ns, host_ns, jpeg):
        if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
            raise ValueError(f"{self.name}: incomplete JPEG packet")
        if not self.count:
            image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
            if image is None or image.shape[1::-1] != SIZE:
                raise ValueError(f"{self.name}: expected a 1920x1080 MJPEG stream")
        elif source_ns - self.stamps[-1][0] < NS // 1000 or host_ns <= self.stamps[-1][1]:
            raise ValueError(f"{self.name}: Invalid or non-increasing camera timestamps")
        packet = av.Packet(jpeg)
        packet.stream = self.stream
        packet.time_base = Fraction(1, NS)
        packet.pts = packet.dts = source_ns - (self.stamps[0][0] if self.count else source_ns)
        packet.duration = round(NS / self.rate)
        self.file.mux(packet)
        if self.check_repeats:
            if jpeg == self.previous:
                self.repeated += 1
                self.longest_repeat_ns = max(
                    self.longest_repeat_ns, source_ns - self.last_change_ns
                )
            else:
                self.previous = jpeg
                self.last_change_ns = source_ns
        self.timing.write(f"{source_ns},{host_ns}\n")
        self.stamps.append((source_ns, host_ns))
        self.hash.update(jpeg)
        self.count += 1
        self.nbytes += len(jpeg)

    def report(self):
        if self.count < 2:
            raise ValueError(f"{self.name}: Too few frames. Take is incomplete.")
        stamps = np.asarray(self.stamps, dtype=np.int64)
        if not np.array_equal(timestamps(self.path), stamps):
            raise ValueError(f"{self.name}: timestamps changed while writing")
        stats = _stats(stamps, self.rate)
        if self.check_repeats:
            stats.update(
                repeated_frames=self.repeated,
                max_repeat_ms=round(self.longest_repeat_ns / 1e6, 3),
            )
        return {
            **stats,
            "bytes": self.nbytes,
            "video_bytes": self.path.stat().st_size,
            "packets_sha256": self.hash.hexdigest(),
            "timestamps_sha256": _sha(self.path.with_suffix(".timestamps.csv")),
        }


def _validate_stream(root, info, name, *, decode):
    """Check packet identity, exact PTS and media properties against the closed sidecar."""
    path = root / name / (info["stage"] + ".mkv")
    sidecar = path.with_suffix(".timestamps.csv")
    if not path.is_file() or not sidecar.is_file():
        raise ValueError(f"Incomplete {info['stage']} files for {name}")
    entry = info["streams"][name]
    try:
        ns = timestamps(path)
        stats = _stats(ns, Fraction(*info["modes"][name]["rate"]))
        if (
            any(entry.get(k) != v for k, v in stats.items())
            or _sha(sidecar) != entry["timestamps_sha256"]
        ):
            raise ValueError("Missing or mismatched timestamps")
        if path.stat().st_size != entry["video_bytes"]:
            raise ValueError("Truncated or modified video")
        count = nbytes = 0
        digest = sha256()
        with av.open(str(path)) as stream:
            if len(stream.streams.video) != 1 or len(stream.streams) != 1:
                raise ValueError("Expected one video-only stream")
            video = stream.streams.video[0]
            codec = video.codec_context
            if codec.name != "mjpeg" or (codec.width, codec.height) != SIZE:
                raise ValueError("Expected MJPEG 1920x1080")
            codec.options = {"err_detect": "explode"}
            for packet in stream.demux(video):
                if not packet.size:
                    continue
                if packet.is_corrupt or packet.pts is None or count >= len(ns):
                    raise ValueError("Invalid packet or missing timestamp")
                expected = (ns[count, 0] - ns[0, 0]) / NS
                if abs(float(packet.pts * packet.time_base) - expected) > 0.00051:
                    raise ValueError(f"Video PTS and timestamps disagree at frame {count}")
                if decode:
                    frames = packet.decode()
                    if (
                        len(frames) != 1
                        or frames[0].is_corrupt
                        or (frames[0].width, frames[0].height) != SIZE
                    ):
                        raise ValueError(f"Damaged or resized frame {count}")
                digest.update(packet)
                nbytes += packet.size
                count += 1
        if (
            count != len(ns)
            or nbytes != entry["bytes"]
            or digest.hexdigest() != entry["packets_sha256"]
        ):
            raise ValueError("Truncated or altered MJPEG stream")
    except (ValueError, OSError, av.FFmpegError, KeyError, TypeError) as exc:
        raise ValueError(f"{name}: {exc}") from exc


def _verify(root, info, *, decode):
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="verify-mjpeg") as pool:
        jobs = [pool.submit(_validate_stream, root, info, name, decode=decode) for name in NAMES]
        for job in jobs:
            job.result()


def _valid_devices(devices):
    return (
        isinstance(devices, dict)
        and set(devices) == set(NAMES)
        and all(isinstance(d, str) and d for d in devices.values())
        and len(set(devices.values())) == len(NAMES)
    )


def _valid_modes(modes):
    return (
        isinstance(modes, dict)
        and set(modes) == set(NAMES)
        and all(isinstance(m, dict) and supported(m) for m in modes.values())
    )


class Clip:
    """A private new directory per take. Only the final atomic rename signals success."""

    def __init__(
        self,
        root,
        stage,
        devices,
        *,
        simulated=False,
        controls=None,
        rois=None,
        modes=None,
        trial=None,
        rig_sha256=None,
        lens_square_mm=None,
        lens_seed=None,
        background=None,
        preflight=None,
    ):
        if stage not in STAGES:
            raise ValueError("Unknown recording stage")
        if not _valid_devices(devices):
            raise ValueError("Bind four distinct video devices to cam01 through cam04")
        modes = dict.fromkeys(NAMES, STANDARD_MODE) if modes is None else modes
        if not _valid_modes(modes) or type(simulated) is not bool:
            raise ValueError("Expected four supported 1920x1080 modes at 30 fps")
        self.root, self.stage = Path(root), stage
        self.info = {
            "schema": 2,
            "stage": stage,
            "devices": dict(devices),
            "simulated": simulated,
            "format": "MJPEG",
            "size": list(SIZE),
            "fps": FPS,
            "modes": modes,
            "audio": False,
            "controls": controls or {},
            "led_rois": rois or {},
            "trial": trial,
            "rig_sha256": rig_sha256,
            "time_unit": "ns",
            "source_clock": "Media Foundation sample time" if not simulated else "simulation",
            "host_clock": "QPC arrival",
        }
        self.error = None
        self.lens_square_mm = lens_square_mm
        self.lens_seed = lens_seed
        self.sweep = None
        self.background = background
        if preflight is not None:
            self.info["preflight"] = preflight
        if any(m.get("source") == "rng-lens" for m in modes.values()):
            self.info["source_clock"] = "per camera"
            self.info["source_clocks"] = {
                name: "rng-lens MediaCodec PTS (us to ns)"
                if m.get("source") == "rng-lens"
                else "Media Foundation sample time"
                for name, m in modes.items()
            }
            self.info["host_clock"] = "QPC arrival before conversion"
        self.queue = Queue(maxsize=128)
        self.worker = None

    def _incomplete(self, reason):
        # Best effort on a full disk. Absence of the success manifest always blocks import.
        with suppress(OSError):
            (self.root / INCOMPLETE).write_text(
                json.dumps({**self.info, "reason": str(reason)}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    def __enter__(self):
        self.root.mkdir(parents=True, exist_ok=False)
        self._incomplete("Recording interrupted before verification")
        try:
            with ExitStack() as stack:
                self.writers = {
                    n: _Writer(self.root / n, self.stage, stack, self.info["modes"][n])
                    for n in NAMES
                }
                if self.stage == "intrinsics" and self.lens_square_mm is not None:
                    from .sweep import LiveSweep

                    with suppress(RuntimeError):
                        self.sweep = LiveSweep(self.lens_square_mm, self.lens_seed)
                self.stack = stack.pop_all()
            return self
        except Exception as exc:
            self._incomplete(exc)
            raise

    def push(self, name, source_ns, host_ns, jpeg):
        writer = self.writers[name]
        writer.push(source_ns, host_ns, jpeg)
        if self.sweep:
            self.sweep.lanes[name].submit(
                writer.count - 1, source_ns, host_ns, jpeg, self.queue.qsize() > 32
            )

    def _consume(self):
        while (record := self.queue.get()) is not None:
            if self.error is None:
                try:
                    self.push(*record)
                except Exception as exc:  # noqa: BLE001 - forward the original disk or codec failure
                    self.error = RuntimeError(f"{record[0]}: recording write failed: {exc}")

    def submit(self, name, source_ns, host_ns, jpeg):
        """The camera pump never waits for slow disk I/O or silently drops a frame."""
        if self.worker is None:
            self.worker = threading.Thread(target=self._consume, daemon=True, name="MJPEG writer")
            self.worker.start()
        if self.error:
            raise self.error
        try:
            self.queue.put_nowait((name, source_ns, host_ns, jpeg))
        except Full as exc:
            self.error = RuntimeError(f"{name}: recording queue full. Check disk speed.")
            raise self.error from exc

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.worker is not None:
                self.queue.put(None)
                self.worker.join()
            try:
                self.stack.close()
            finally:
                if self.sweep:
                    self.sweep.close()
            if exc is not None:
                self._incomplete(exc)
                return
            if self.error:
                raise self.error
            self.info["streams"] = {n: w.report() for n, w in self.writers.items()}
            _verify(self.root, self.info, decode=True)
            if self.stage == "motion" and self.background is not None:
                from .placement import check_recording

                try:
                    self.info["placement"] = check_recording(self.root, self.info, self.background)
                except Exception:  # noqa: BLE001 - protect an already verified recording
                    self.info["placement"] = {
                        "state": "unknown",
                        "message": "背景复核失败，请人工核对机位与原片。",
                    }
            if self.sweep:
                # Derived observations are disposable. Their loss cannot invalidate a take.
                with suppress(OSError, ValueError, TypeError):
                    self.sweep.save(self.root, self.info)
            pending = self.root / (MANIFEST + ".part")
            with pending.open("x", encoding="utf-8") as f:
                json.dump(self.info, f, ensure_ascii=False, indent=2, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            pending.rename(self.root / MANIFEST)
            with suppress(OSError):
                (self.root / INCOMPLETE).unlink(missing_ok=True)
        except Exception as failure:
            self._incomplete(failure)
            if exc_type is None:
                raise

    def finish(self):
        self.__exit__(None, None, None)
        return self.info


def load_clip(root, stage, *, decode=False):
    root = Path(root)
    info = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    if (
        not isinstance(info, dict)
        or info.get("schema") != 2
        or stage not in STAGES
        or info.get("stage") != stage
        or info.get("size") != list(SIZE)
        or info.get("fps") != FPS
        or info.get("format") != "MJPEG"
        or info.get("audio") is not False
        or type(info.get("simulated")) is not bool
        or not _valid_devices(info.get("devices"))
        or not _valid_modes(info.get("modes"))
        or not isinstance(info.get("streams"), dict)
        or set(info["streams"]) != set(NAMES)
        or not all(isinstance(v, dict) for v in info["streams"].values())
    ):
        raise ValueError(f"Invalid USB {stage} take. Use a verified v2 recording.")
    _verify(root, info, decode=decode)
    return info
