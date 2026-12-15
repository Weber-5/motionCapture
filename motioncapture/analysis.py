"""Reconstruct a recording and report geometry separately from anatomical measurements."""

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .geometry import Reconstruction, triangulate
from .refine import leave_one_out, refine_rotations
from .video import align

JOINTS = {
    "left_elbow": (5, 7, 9),
    "right_elbow": (6, 8, 10),
    "left_knee": (11, 13, 15),
    "right_knee": (12, 14, 16),
}
PARTS = {
    "main_12": slice(5, 17),
    "feet_6": slice(17, 23),
    "face_68": slice(23, 91),
    "hands_42": slice(91, 133),
}


def event_clocks(events):
    """Two common events per view in local seconds. Reference = first camera."""
    events = np.asarray(events, dtype=float)
    if (
        events.ndim != 2
        or events.shape[1] != 2
        or not len(events)
        or not np.isfinite(events).all()
        or (events[:, 0] < 0).any()
    ):
        raise ValueError("Provide two event times in seconds per camera")
    span = events[:, 1] - events[:, 0]
    if (span <= 0).any():
        raise ValueError("End events must follow start events")
    rate = span / span[0]
    return np.column_stack((rate, events[:, 0] - rate * events[0, 0]))


def bend(xyz, triplet):
    """Unsigned 3D segment deflection in degrees. Straight is 0, missing stays NaN."""
    a, b, c = triplet
    u = xyz[:, b] - xyz[:, a]
    v = xyz[:, c] - xyz[:, b]
    angle = np.arctan2(np.linalg.norm(np.cross(u, v), axis=1), (u * v).sum(axis=1))
    angle[(np.linalg.norm(u, axis=1) < 1e-6) | (np.linalg.norm(v, axis=1) < 1e-6)] = np.nan
    return np.degrees(angle)


@dataclass
class Capture:
    time: np.ndarray
    observations: np.ndarray
    cameras: list
    geometry: Reconstruction
    validation: dict

    @property
    def bends(self):
        return {name: bend(self.geometry.xyz, triplet) for name, triplet in JOINTS.items()}

    def coverage(self):
        count = self.geometry.inliers.sum(axis=0)
        return {
            part: {
                f"views_ge_{n}": round(float((count[:, sl] >= n).mean()), 5)
                for n in range(2, len(self.cameras) + 1)
            }
            for part, sl in PARTS.items()
        }

    def save(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=False)
        g = self.geometry
        np.savez_compressed(
            folder / "capture.npz",
            time_s=self.time,
            observations_uv_score=self.observations,
            xyz_m=g.xyz,
            inliers=g.inliers,
            rms_px=g.rms_px,
            angle_deg=g.angle_deg,
            camera_names=[c.name for c in self.cameras],
            K=[c.K for c in self.cameras],
            R=[c.R for c in self.cameras],
            t_m=[c.t for c in self.cameras],
            **{f"distortion_{i}": c.distortion for i, c in enumerate(self.cameras)},
        )
        with (folder / "angles.csv").open("w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["time_s", *(name + "_bend_deg" for name in JOINTS)])
            for row in zip(self.time, *self.bends.values()):
                out.writerow([format(x, ".7g") if np.isfinite(x) else "" for x in row])
        count = g.inliers.sum(axis=0)
        with (folder / "landmarks.csv").open("w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["time_s", "coco_wholebody_id", "x_m", "y_m", "z_m", "views", "rms_px"])
            for i, t in enumerate(self.time):
                for j, point in enumerate(g.xyz[i]):
                    coords = [format(x, ".7g") if np.isfinite(x) else "" for x in point]
                    rms = format(g.rms_px[i, j], ".5g") if count[i, j] else ""
                    out.writerow([format(t, ".8g"), j, *coords, count[i, j], rms])


def _refine(cameras, obs, prefix):
    if not 0 < prefix < obs.shape[1]:
        raise ValueError("Use a calibration prefix followed by separate evaluation frames")
    body = obs[:, :, 5:17]
    train = body[:, :prefix].reshape(len(cameras), -1, 3)
    test = body[:, prefix:].reshape(len(cameras), -1, 3)
    fitted, degrees = refine_rotations(cameras, train)
    before = leave_one_out(cameras, test)
    after = leave_one_out(fitted, test)
    common = np.isfinite(before) & np.isfinite(after)
    if not common.any():
        raise ValueError("No shared holdout observations to check the correction")
    med0, p950 = np.percentile(before[common], [50, 95])
    med1, p951 = np.percentile(after[common], [50, 95])
    metrics = {
        "fit_frames": prefix,
        "validation_frames": body.shape[1] - prefix,
        "rotation_change_deg": degrees.round(4).tolist(),
        "view_holdout_common": int(common.sum()),
        "view_holdout_total": int(common.size),
        "median_px_before_after": [round(float(med0), 3), round(float(med1), 3)],
        "p95_px_before_after": [round(float(p950), 3), round(float(p951), 3)],
    }
    # No changes to the source rig. Use the candidate only if both validation metrics improve.
    metrics["applied"] = bool(med1 < med0 and p951 <= p950)
    return (fitted if metrics["applied"] else cameras), metrics


def reconstruct(tracks, clocks, *, refine_frames=0):
    times, obs = align(tracks, clocks)
    cameras = [tr.camera for tr in tracks]
    metrics = {}
    if refine_frames:
        cameras, metrics = _refine(cameras, obs, refine_frames)
    parts = []
    # Bound the SVD working set even for long recordings.
    for start in range(0, len(times), 64):
        batch = obs[:, start : start + 64]
        parts.append(triangulate(cameras, batch.reshape(len(cameras), -1, 3)))
    count = obs.shape[2]
    geo = Reconstruction(
        np.concatenate([p.xyz for p in parts]).reshape(-1, count, 3),
        np.concatenate([p.inliers for p in parts], axis=1).reshape(len(cameras), -1, count),
        np.concatenate([p.rms_px for p in parts]).reshape(-1, count),
        np.concatenate([p.angle_deg for p in parts]).reshape(-1, count),
    )
    return Capture(times, obs, cameras, geo, metrics)
