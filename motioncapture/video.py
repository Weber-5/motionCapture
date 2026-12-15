"""Decode video in presentation order and align 2D tracks before triangulation."""

from dataclasses import dataclass
from itertools import islice
from pathlib import Path

import av
import numpy as np

from .geometry import Camera
from .recording import precise_times, timestamps


@dataclass
class Track:
    camera: Camera
    time: np.ndarray
    points: np.ndarray
    readout_ms: float = 0.0
    reference_row: float | None = None
    stamps_ns: np.ndarray | None = None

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

        height = self.camera.size[1]
        if self.reference_row is None:
            self.reference_row = (height - 1) / 2
        if (
            not np.isfinite(self.readout_ms)
            or abs(self.readout_ms) >= 1000 * np.median(np.diff(self.time))
            or not 0 <= self.reference_row <= height - 1
            or (self.readout_ms and height < 2)
        ):
            raise ValueError(
                "Measured readout must be shorter than a frame and have a valid reference row"
            )

    def sample(self, target):
        """Use raw time gaps even when row delays shift a landmark's exposure."""
        target = np.atleast_1d(np.asarray(target, dtype=float))
        if target.ndim != 1 or not np.isfinite(target).all():
            raise ValueError("Provide a finite one-dimensional sampling timeline")
        if not self.readout_ms:
            return self._interpolate(target, self.time, self.points)
        out = np.empty((len(target), *self.points.shape[1:]), dtype=float)
        last = self.camera.size[1] - 1
        for i in range(self.points.shape[1]):
            points = self.points[:, i : i + 1].copy()
            y = points[:, 0, 1]
            valid = (y >= 0) & (y <= last)
            corrected = self.time + np.where(valid, y - self.reference_row, 0) * self.readout_ms / (
                1000 * last
            )
            if np.any(np.diff(corrected) <= 0):
                raise ValueError("Measured readout creates non-increasing exposure times")
            points[~valid] = np.nan
            out[:, i : i + 1] = self._interpolate(target, corrected, points)
        return out

    def _interpolate(self, target, times, points):
        right = np.searchsorted(times, target).clip(1, len(times) - 1)
        left = right - 1
        mix = ((target - times[left]) / (times[right] - times[left]))[:, None, None]
        a, b = points[left], points[right]
        out = (1 - mix) * a + mix * b
        out[..., 2] = np.minimum(a[..., 2], b[..., 2])
        out[self.time[right] - self.time[left] > 1.6 * np.median(np.diff(self.time))] = np.nan
        for idx in (left, right):
            exact = np.isclose(target, times[idx], rtol=0.0, atol=1e-8)
            out[exact] = points[idx[exact]]
        out[(target < times[0] - 1e-8) | (target > times[-1] + 1e-8)] = np.nan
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


def recorded_frame(path, index):
    """Seek to a recorded MJPEG packet and verify the exact PTS before showing it."""
    times = precise_times(path)
    if times is None or type(index) is not int or not 0 <= index < len(times):
        raise ValueError("Invalid USB frame index")
    t = float(times[index])
    with av.open(str(path)) as video:
        stream = video.streams.video[0]
        if stream.codec_context.name != "mjpeg":
            raise ValueError("Expected an MJPEG recording")
        video.seek(max(0, int(t / stream.time_base) - 2), stream=stream, backward=True)
        for packet in video.demux(stream):
            if not packet.size or packet.pts is None:
                continue
            delta = float(packet.pts * packet.time_base) - t
            if abs(delta) <= 0.00051:
                return t, bytes(packet)
            if delta > 0:
                break
    raise ValueError(f"Frame {index} does not match its timestamp")


def infer_track(camera, path, model, *, batch_size=4, limit=None, progress=None):
    times, points = [], []
    source = islice(frames(path), limit)
    while batch := list(islice(source, batch_size)):
        stamps, images = zip(*batch)
        if any(image.shape[1::-1] != camera.size for image in images):
            raise ValueError(f"{camera.name}: video size does not match calibration {camera.size}")
        times.extend(stamps)
        if progress:
            progress(len(times))
        points.extend(model(images))
    stamps = (
        timestamps(path)[: len(times)] if path.with_suffix(".timestamps.csv").is_file() else None
    )
    return Track(camera, times, points, stamps_ns=stamps)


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
