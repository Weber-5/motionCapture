"""Write camera MJPEG packets unchanged. A manifest commits a complete, named take."""

import json
from contextlib import ExitStack
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

from .layout import FPS, NAMES, SIZE

STAGES = ("intrinsics", "floor", "motion")
MANIFEST = "usb.capture.json"
NS = 1_000_000_000


class _Writer:
    def __init__(self, folder, stage, stack):
        folder.mkdir()
        path = folder / f"{stage}.mkv"
        self.timing = stack.enter_context(
            path.with_suffix(".timestamps.csv").open("x", encoding="ascii")
        )
        self.timing.write("source_ns,host_ns\n")
        self.file = stack.enter_context(av.open(str(path), mode="w", format="matroska"))
        self.stream = self.file.add_stream("mjpeg", rate=FPS)
        self.stream.width, self.stream.height = SIZE
        self.stream.pix_fmt = "yuvj422p"
        self.stream.time_base = Fraction(1, 1000)
        self.count = self.gaps = self.max_gap = self.nbytes = 0

    def push(self, source_ns, host_ns, jpeg):
        if not self.count:
            image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
            if image is None or image.shape[1::-1] != SIZE:
                raise ValueError("Expected a 1920x1080 MJPEG stream")
            self.first, self.host_start = source_ns, host_ns
        else:
            delta = source_ns - self.last
            if delta < NS // 1000 or host_ns < self.host_end:
                raise ValueError("Invalid or non-increasing camera timestamps")
            self.max_gap = max(self.max_gap, delta)
            self.gaps += int(delta > 1.6 * NS / FPS)
        packet = av.Packet(jpeg)
        packet.stream = self.stream
        packet.time_base = Fraction(1, NS)
        packet.pts = packet.dts = source_ns - self.first
        packet.duration = round(NS / FPS)
        self.file.mux(packet)
        self.timing.write(f"{source_ns},{host_ns}\n")
        self.last, self.host_end = source_ns, host_ns
        self.count += 1
        self.nbytes += len(jpeg)

    def report(self):
        if self.count < 2:
            raise ValueError("Too few frames in one or more streams. Take is incomplete.")
        duration = (self.last - self.first) / NS
        return {
            "frames": self.count,
            "duration_s": duration,
            "fps": round((self.count - 1) / duration, 3),
            "gaps": self.gaps,
            "max_gap_ms": round(self.max_gap / 1e6, 3),
            "host_start_ns": self.host_start,
            "host_end_ns": self.host_end,
            "bytes": self.nbytes,
        }


class Clip:
    """One writer per named camera. Stop all producers before leaving the context."""

    def __init__(self, root, stage, devices, *, simulated=False, controls=None, rois=None):
        if stage not in STAGES:
            raise ValueError("Unknown recording stage")
        if (
            set(devices) != set(NAMES)
            or any(not d for d in devices.values())
            or len(set(devices.values())) != len(NAMES)
        ):
            raise ValueError("Bind four distinct USB devices to cam01 through cam04")
        self.root, self.stage = Path(root), stage
        self.info = {
            "schema": 1,
            "stage": stage,
            "devices": dict(devices),
            "simulated": simulated,
            "format": "MJPEG",
            "size": list(SIZE),
            "fps": FPS,
            "controls": controls or {},
            "led_rois": rois or {},
        }

    def __enter__(self):
        self.root.mkdir(parents=True, exist_ok=False)
        with ExitStack() as stack:
            self.writers = {n: _Writer(self.root / n, self.stage, stack) for n in NAMES}
            self.stack = stack.pop_all()
        return self

    def push(self, name, source_ns, host_ns, jpeg):
        self.writers[name].push(source_ns, host_ns, jpeg)

    def __exit__(self, exc_type, exc, tb):
        self.stack.close()
        if exc_type is None:
            self.info["streams"] = {n: w.report() for n, w in self.writers.items()}
            with (self.root / MANIFEST).open("x", encoding="utf-8") as f:
                json.dump(self.info, f, indent=2, allow_nan=False)


def load_clip(root, stage):
    root = Path(root)
    info = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    if (
        info.get("schema") != 1
        or info.get("stage") != stage
        or info.get("size") != list(SIZE)
        or info.get("fps") != FPS
        or info.get("format") != "MJPEG"
        or set(info.get("devices", {})) != set(NAMES)
        or len(set(info["devices"].values())) != len(NAMES)
        or set(info.get("streams", {})) != set(NAMES)
    ):
        raise ValueError(f"Invalid USB {stage} take in {root}")
    for name in NAMES:
        path = root / name / f"{stage}.mkv"
        if not path.is_file() or not path.with_suffix(".timestamps.csv").is_file():
            raise ValueError(f"Incomplete {stage} files for {name}")
        stamps = precise_times(path)
        if len(stamps) != info["streams"][name]["frames"]:
            raise ValueError(f"Missing timestamps for {name}")
        with av.open(str(path)) as stream:
            if len(stream.streams.video) != 1 or len(stream.streams) != 1:
                raise ValueError(f"Expected one video stream for {name}")
            codec = stream.streams.video[0].codec_context
            if codec.name != "mjpeg" or (codec.width, codec.height) != SIZE:
                raise ValueError(f"Expected MJPEG 1920x1080 for {name}")
    return info


def precise_times(path):
    """Matroska PTS are rounded to ms. Keep the original camera clock for interpolation."""
    csv = path.with_suffix(".timestamps.csv")
    if not csv.exists():
        return None
    ns = np.loadtxt(csv, delimiter=",", skiprows=1, dtype=np.int64, ndmin=2)
    if (
        len(ns) < 2
        or ns.shape[1] != 2
        or (np.diff(ns[:, 0]) <= 0).any()
        or (np.diff(ns[:, 1]) < 0).any()
    ):
        raise ValueError(f"Invalid timestamps in {csv}")
    return (ns[:, 0] - ns[0, 0]) / NS
