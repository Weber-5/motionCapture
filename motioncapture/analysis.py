"""Reconstruct a recording and report geometry separately from anatomical measurements."""

import csv
import json
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path

import numpy as np

from .geometry import Reconstruction, triangulate
from .kinematics import optimize
from .landmarks import ANGLES, JOINTS, MIDPOINTS, catalog, derived_points, geometry_angle
from .markers import NAMES
from .refine import leave_one_out, refine_rotations, view_consistency
from .video import align

PARTS = {
    "main_12": slice(5, 17),
    "feet_6": slice(17, 23),
    "face_68": slice(23, 91),
    "hands_42": slice(91, 133),
}
METHODS = ("joint", "robust", "classic")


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
    return geometry_angle(xyz, (a, b), (b, c))


def motion_quality(times, geometry):
    """Descriptive continuity measures. A rapid step can also be genuine motion."""
    xyz = geometry.xyz
    dt = np.diff(times)
    adjacent = dt <= 1.6 * np.median(dt)
    steps = np.linalg.norm(np.diff(xyz[:, 5:17], axis=0), axis=-1)[adjacent]
    knees = np.column_stack([bend(xyz, JOINTS[k]) for k in ("left_knee", "right_knee")])
    change = np.abs(np.diff(knees, axis=0))[adjacent]
    lengths = []
    for a, b, c in JOINTS.values():
        for i, j in ((a, b), (b, c)):
            values = np.linalg.norm(xyz[:, i] - xyz[:, j], axis=1)
            valid = values[np.isfinite(values)]
            if len(valid) >= 8 and np.median(valid) > 1e-6:
                lengths.append(float(np.std(valid) / np.median(valid)))
    return {
        "steps": int(np.isfinite(steps).sum()),
        "over_10cm": int((steps > 0.10).sum()),
        "over_20cm": int((steps > 0.20).sum()),
        "hip_steps": int(np.isfinite(steps[:, 6:8]).sum()),
        "hip_over_10cm": int((steps[:, 6:8] > 0.10).sum()),
        "knee_steps": int(np.isfinite(change).sum()),
        "knee_over_15deg": int((change > 15).sum()),
        "knee_step_p95_deg": float(np.nanpercentile(change, 95))
        if np.isfinite(change).any()
        else None,
        "median_limb_std_over_median": float(np.median(lengths)) if lengths else None,
    }


@dataclass
class Capture:
    time: np.ndarray
    observations: np.ndarray
    cameras: list
    geometry: Reconstruction
    validation: dict
    tracks: list | None = None
    clocks: np.ndarray | None = None
    frame_geometry: Reconstruction | None = None
    optimization: dict = field(default_factory=dict)

    @property
    def angles(self):
        return {name: geometry_angle(self.geometry.xyz, u, v) for name, (_, u, v) in ANGLES.items()}

    @property
    def derived(self):
        return derived_points(self.geometry.xyz)

    @property
    def bends(self):
        return {name: bend(self.geometry.xyz, triplet) for name, triplet in JOINTS.items()}

    def coverage(self):
        count = self.geometry.inliers.sum(axis=0)
        parts = PARTS.copy()
        if count.shape[1] > 133:
            parts["anatomical_35"] = slice(133, 168)
        coverage = {
            part: {
                f"views_ge_{n}": round(float((count[:, sl] >= n).mean()), 5)
                for n in range(2, len(self.cameras) + 1)
            }
            for part, sl in parts.items()
            if sl.start < count.shape[1]
        }

        main = count[:, 5:17]
        complete = (main >= 2).all(axis=1)
        coverage["main_12"].update(
            observations=main.size,
            missing=int((main < 2).sum()),
            frames=len(main),
            complete_frames=int(complete.sum()),
            incomplete_frames=int((~complete).sum()),
            complete_fraction=round(float(complete.mean()), 6),
            **{f"count_ge_{n}": int((main >= n).sum()) for n in range(2, len(self.cameras) + 1)},
        )
        return coverage

    def compare_views(self):
        """Hold calibration fixed and compare main-joint completeness on the unused suffix."""
        start = self.validation.get("fit_frames", 0)
        body = self.observations[:, start:, 5:17]
        output = {"frames": body.shape[1], "complete_12_point_frames": {}}
        for size in range(2, len(self.cameras) + 1):
            for indices in combinations(range(len(self.cameras)), size):
                cams = [self.cameras[i] for i in indices]
                obs = body[list(indices)].reshape(size, -1, 3)
                result = triangulate(cams, obs, robust=self.optimization.get("method") != "classic")
                ok = result.inliers.sum(axis=0).reshape(-1, 12) >= 2
                names = "+".join(c.name for c in cams)
                output["complete_12_point_frames"][names] = int(ok.all(axis=1).sum())
        return output

    def save(self, folder: Path, *, check=None):
        folder.mkdir(parents=True, exist_ok=False)
        g = self.geometry
        anatomy = g.xyz.shape[1] > 133
        mapping = catalog(anatomy)
        derived = self.derived
        angles = self.angles
        source = {}
        if self.frame_geometry is not None:
            frame = self.frame_geometry
            source.update(
                frame_xyz_m=frame.xyz,
                frame_inliers=frame.inliers,
                frame_rms_px=frame.rms_px,
                frame_angle_deg=frame.angle_deg,
            )
        if self.optimization:
            source["reconstruction_method"] = self.optimization["method"]
        if self.tracks:
            for i, track in enumerate(self.tracks):
                source[f"source_time_s_{i}"] = track.time
                source[f"source_uv_score_{i}"] = track.points.astype(np.float32, copy=False)
                if track.stamps_ns is not None:
                    source[f"source_ns_{i}"] = track.stamps_ns[:, 0]
                    source[f"host_ns_{i}"] = track.stamps_ns[:, 1]
            source["clock_rate_offset_s"] = self.clocks
            source["aligned_camera_time_s"] = np.array([a * self.time + b for a, b in self.clocks])
            source["readout_ms"] = [track.readout_ms for track in self.tracks]
            source["reference_rows"] = [track.reference_row for track in self.tracks]
        np.savez_compressed(
            folder / "capture.npz",
            time_s=self.time,
            observations_uv_score=self.observations,
            xyz_m=g.xyz,
            valid=np.isfinite(g.xyz).all(axis=2),
            inliers=g.inliers,
            rms_px=g.rms_px,
            angle_deg=g.angle_deg,
            coco_wholebody_ids=np.arange(133),
            additional_marker_names=np.asarray(NAMES if anatomy else [], dtype=str),
            derived_ids=list(MIDPOINTS),
            derived_xyz_m=derived,
            derived_valid=np.isfinite(derived).all(axis=2),
            angle_columns=list(angles),
            joint_angles_deg=np.column_stack(list(angles.values())),
            camera_names=[c.name for c in self.cameras],
            camera_size_wh=[c.size for c in self.cameras],
            K=[c.K for c in self.cameras],
            R=[c.R for c in self.cameras],
            t_m=[c.t for c in self.cameras],
            **{f"distortion_{i}": c.distortion for i, c in enumerate(self.cameras)},
            **source,
        )
        (folder / "points.json").write_text(
            json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        with (folder / "angles.csv").open("w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["time_s", *angles])
            for row in zip(self.time, *angles.values()):
                out.writerow([number(x) for x in row])
        with (folder / "derived.csv").open("w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["time_s", "derived_id", "x_m", "y_m", "z_m", "valid", "source_ids"])
            for t, frame in zip(self.time, derived):
                for point, (key, (a, b)) in zip(frame, MIDPOINTS.items()):
                    out.writerow(
                        [
                            number(t),
                            key,
                            *map(number, point),
                            int(np.isfinite(point).all()),
                            f"{a}|{b}",
                        ]
                    )
        self._write_points(folder / "landmarks.csv", "coco_wholebody_id", range(133), 0, check)
        if anatomy:
            self._write_points(folder / "markers.csv", "synthpose_marker", NAMES, 133, check)

    def _write_points(self, path, column, names, start, check):
        g = self.geometry
        count = g.inliers.sum(axis=0)
        camera_names = [c.name for c in self.cameras]
        with path.open("w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(
                [
                    "time_s",
                    column,
                    "x_m",
                    "y_m",
                    "z_m",
                    "views",
                    "rms_px",
                    "valid",
                    "inlier_cameras",
                    "ray_angle_deg",
                ]
            )
            masks = {}
            for i, t in enumerate(self.time):
                if check and i % 64 == 0:
                    check()
                for j, name in enumerate(names, start):
                    mask = g.inliers[:, i, j].tobytes()
                    if mask not in masks:
                        masks[mask] = json.dumps(
                            [c for c, used in zip(camera_names, mask) if used],
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                    valid = count[i, j] >= 2
                    out.writerow(
                        [
                            number(t),
                            name,
                            *map(number, g.xyz[i, j]),
                            count[i, j],
                            number(g.rms_px[i, j]) if valid else "",
                            int(valid),
                            masks[mask],
                            number(g.angle_deg[i, j]) if valid else "",
                        ]
                    )


def number(value):
    return format(value, ".12g") if np.isfinite(value) else ""


def _refine(cameras, obs, prefix, *, robust=True):
    if not 0 < prefix < obs.shape[1]:
        raise ValueError("Use a calibration prefix followed by separate evaluation frames")
    body = obs[:, :, 5:17]
    train = body[:, :prefix].reshape(len(cameras), -1, 3)
    test = body[:, prefix:].reshape(len(cameras), -1, 3)
    fitted, degrees = refine_rotations(cameras, train)
    before = leave_one_out(cameras, test, robust=robust)
    after = leave_one_out(fitted, test, robust=robust)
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


def reconstruct(tracks, clocks, *, refine_frames=0, check=None, method="joint"):
    if method not in METHODS:
        raise ValueError("Unknown reconstruction method")
    times, obs = align(tracks, clocks)
    cameras = [tr.camera for tr in tracks]
    metrics = {}
    if refine_frames:
        cameras, metrics = _refine(cameras, obs, refine_frames, robust=method != "classic")
    weights, pairs = (
        view_consistency(cameras, obs) if method != "classic" else (np.ones(len(cameras)), [])
    )
    parts = []
    # Bound the SVD working set even for long recordings.
    for start in range(0, len(times), 64):
        if check:
            check()
        batch = obs[:, start : start + 64]
        parts.append(
            triangulate(
                cameras,
                batch.reshape(len(cameras), -1, 3),
                robust=method != "classic",
                view_weights=weights,
            )
        )
    count = obs.shape[2]
    geo = Reconstruction(
        np.concatenate([p.xyz for p in parts]).reshape(-1, count, 3),
        np.concatenate([p.inliers for p in parts], axis=1).reshape(len(cameras), -1, count),
        np.concatenate([p.rms_px for p in parts]).reshape(-1, count),
        np.concatenate([p.angle_deg for p in parts]).reshape(-1, count),
    )
    before = None
    report = {}
    if method == "joint":
        before = geo
        geo, report = optimize(cameras, times, obs, before, weights, check)
    return Capture(
        times,
        obs,
        cameras,
        geo,
        metrics,
        tracks,
        np.asarray(clocks, dtype=float),
        before,
        {
            "method": method,
            "view_weights": dict(zip((c.name for c in cameras), weights.tolist())),
            "view_pairs": pairs,
            **report,
        },
    )


def initialize(capture, first_flash_s):
    """Two static poses after the first light. Keep absolute world coordinates and angles."""
    t = capture.time - first_flash_s
    xyz = capture.geometry.xyz
    warnings = []
    if not np.isfinite(first_flash_s) or len(t) < 2:
        return {"status": "insufficient", "warnings": ["请检查首闪时间"]}
    poses = []
    for start, stop, label in ((0.6, 2.8, "自然站立"), (3.8, 5.9, "A 字姿势")):
        within = (t >= start) & (t <= stop)
        pose = xyz[within, 5:17]
        visible = np.isfinite(pose).all(axis=2)
        expected = round((stop - start) / np.median(np.diff(t)))
        if (
            len(pose) < max(12, 0.75 * expected)
            or np.ptp(t[within]) < 1.6
            or visible.mean(axis=0).min() < 0.65
        ):
            return {
                "status": "insufficient",
                "warnings": [f"{label}时长或关节可见率不足，请检查遮挡和时间轴"],
            }
        center = np.nanmedian(pose, axis=0)
        if np.nanpercentile(np.linalg.norm(pose - center, axis=2), 90) > 0.06:
            warnings.append(f"{label}阶段移动或关键点抖动较大")
        poses.append(center)
    neutral, arms = poses
    bends = {}
    lengths = {}
    for name, (a, b, c) in JOINTS.items():
        start = (0.6 <= t) & (t <= 2.8)
        data = bend(xyz[start], (a, b, c))
        side, joint = name.split("_")
        segments = ("thigh", "shank") if joint == "knee" else ("upper_arm", "forearm")
        for seg, (i, j) in zip(segments, ((a, b), (b, c))):
            distances = np.linalg.norm(xyz[start, i] - xyz[start, j], axis=1)
            if (
                np.isfinite(distances).mean() < 0.6
                or np.nanmedian(distances) < 0.05
                or np.isfinite(data).mean() < 0.5
            ):
                return {"status": "insufficient", "warnings": ["自然站立时缺少连续的有效肢段"]}
            lengths[f"{side}_{seg}"] = round(float(np.nanmedian(distances)), 5)
        bends[name] = round(float(np.nanmedian(data)), 2)

    # Check each arm against the downward vertical, relative to its own shoulder.
    def arm_angles(pose):
        delta = pose[4:6] - pose[:2]
        return np.degrees(np.arctan2(np.linalg.norm(delta[:, :2], axis=1), -delta[:, 2]))

    spread = arm_angles(arms)
    if (arm_angles(neutral) > 30).any() or (spread < 20).any() or (spread > 75).any():
        warnings.append("请先垂臂站立，再将双臂向外打开约 30 至 45 度")
    if np.linalg.norm(arms[4] - arms[5]) < np.linalg.norm(arms[0] - arms[1]) + 0.2:
        warnings.append("A 字姿势双手间距偏小，请检查双臂是否展开")
    if max(bends["left_knee"], bends["right_knee"]) > 30:
        warnings.append("自然站立时膝弯曲较大，请检查起始姿势")
    return {
        "status": "review" if warnings else "ready",
        "warnings": warnings,
        "pelvis_center_m": neutral[6:8].mean(axis=0).round(5).tolist(),
        "neutral_bend_deg": bends,
        "segment_lengths_m": lengths,
        "arm_spread_deg": spread.round(1).tolist(),
    }
