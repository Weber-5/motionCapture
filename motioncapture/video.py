"""Decode video in presentation order and align 2D tracks before triangulation."""

from dataclasses import dataclass
from itertools import islice
from pathlib import Path

import av
import numpy as np

from .geometry import Camera
from .recording import precise_times


@dataclass
class Track:
    camera: Camera
    time: np.ndarray
    points: np.ndarray

    def __post_init__(self):
        self.time = np.asarray(self.time, dtype=float)
        self.points = np.asarray(self.points, dtype=float)
        if (
            self.time.ndim != 1
            or not np.isfinite(self.time).all()
            or len(self.time) < 2
            or np.any(np.diff(self.time) <= 0)
        ):
            raise ValueError(f"{self.camera.name} requires strictly increasing timestamps")
        if (
            self.points.ndim != 3
            or self.points.shape[0] != len(self.time)
            or self.points.shape[2] != 3
        ):
            raise ValueError("Expected one set of [u, v, score] detections per timestamp")

    def sample(self, target):
        """Linear interpolation only across short gaps. Never extrapolate."""
        target = np.asarray(target, dtype=float)
        right = np.searchsorted(self.time, target).clip(1, len(self.time) - 1)
        left = right - 1
        dt = self.time[right] - self.time[left]
        mix = ((target - self.time[left]) / dt)[:, None, None]
        a, b = self.points[left], self.points[right]
        out = (1 - mix) * a + mix * b
        out[..., 2] = np.minimum(a[..., 2], b[..., 2])
        out[dt > 1.6 * np.median(np.diff(self.time))] = np.nan
        # An exact timestamp remains usable even when a neighbor is missing.
        for idx in (left, right):
            exact = np.isclose(target, self.time[idx], rtol=0.0, atol=1e-8)
            out[exact] = self.points[idx[exact]]
        out[(target < self.time[0] - 1e-8) | (target > self.time[-1] + 1e-8)] = np.nan
        return out


def frames(path: Path, *, stride=1):
    """Return seconds since the first decoded presentation timestamp and upright BGR."""
    times = precise_times(Path(path))
    with av.open(str(path)) as video:
        if not video.streams.video:
            raise ValueError(f"No video stream in {path.name}")
        stream = video.streams.video[0]
        start = None
        count = 0
        for frame in video.decode(stream):
            if frame.pts is None:
                raise ValueError(f"No presentation timestamp in {path.name}")
            if start is None:
                start = frame.pts
            if frame.rotation % 90:
                raise ValueError(f"Unsupported rotation in {path.name}")
            t = float((frame.pts - start) * frame.time_base)
            if times is not None:
                if count >= len(times) or abs(times[count] - t) > 0.00051:
                    raise ValueError(f"Timestamp file does not match {path.name}")
                t = times[count]
            count += 1
            if (count - 1) % stride:
                continue
            image = frame.to_ndarray(format="bgr24")
            if frame.rotation:
                image = np.ascontiguousarray(np.rot90(image, frame.rotation // 90))
            yield t, image
        if times is not None and count != len(times):
            raise ValueError(f"Truncated video or timestamp file in {path.name}")


def infer_track(camera, path, model, *, batch_size=4, limit=None):
    times, points = [], []
    source = islice(frames(path), limit)
    while batch := list(islice(source, batch_size)):
        stamps, images = zip(*batch)
        if any(image.shape[1::-1] != camera.size for image in images):
            raise ValueError(f"{camera.name}: video size does not match calibration {camera.size}")
        times.extend(stamps)
        points.extend(model(images))
    return Track(camera, times, points)


def align(tracks, clocks):
    """clocks[i] = (scale, delay) maps reference time to local seconds: s*t + delay."""
    clocks = np.asarray(clocks, dtype=float)
    if (
        len(tracks) < 2
        or clocks.shape != (len(tracks), 2)
        or not np.isfinite(clocks).all()
        or np.any(clocks[:, 0] <= 0)
    ):
        raise ValueError("Specify a positive clock rate and a finite offset per camera")
    times = (tracks[0].time - clocks[0, 1]) / clocks[0, 0]
    start = max((track.time[0] - d) / s for track, (s, d) in zip(tracks, clocks))
    end = min((track.time[-1] - d) / s for track, (s, d) in zip(tracks, clocks))
    times = times[(times >= start - 1e-8) & (times <= end + 1e-8)]
    if len(times) < 2:
        raise ValueError("The synchronized videos have no usable overlap")
    return times, np.stack([tr.sample(times * s + d) for tr, (s, d) in zip(tracks, clocks)])
