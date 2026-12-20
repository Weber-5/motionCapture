"""Find two ordered static postures on the reconstructed, Z-up recording timeline."""

from dataclasses import dataclass

import numpy as np

from .landmarks import JOINTS, geometry_angle

GUIDED = ((0.6, 2.8), (3.8, 5.9))
SEARCH_S = 12.0
WINDOW_S = 1.8
STEP_S = 0.10


@dataclass
class Window:
    first: int
    last: int  # included
    center: np.ndarray
    visibility: float
    displacement: float
    arm_deg: np.ndarray
    stable: bool
    upright: bool
    spread: bool

    def describe(self, time):
        return {
            "start_frame": self.first,
            "end_frame": self.last,
            "start_s": round(float(time[self.first]), 5),
            "end_s": round(float(time[self.last]), 5),
            "frames": self.last - self.first + 1,
            "min_visibility": round(self.visibility, 4),
            "p90_displacement_m": round(self.displacement, 5),
            "stable": self.stable,
            "upright": self.upright,
            "arm_spread_deg": self.arm_deg.round(1).tolist(),
        }

    @property
    def pelvis(self):
        return self.center[6:8].mean(axis=0)

    @property
    def quality_cost(self):
        return self.displacement + (1 - self.visibility) * 0.04


def _window(t, body, start, stop, dt):
    first = int(np.searchsorted(t, start - 1e-8))
    end = int(np.searchsorted(t, stop + 1e-8))
    pose = body[first:end]
    if (
        len(pose) < max(12, 0.75 * (stop - start) / dt)
        or t[end - 1] - t[first] < 1.6 - 1e-8
        or np.max(np.diff(t[first:end])) > 1.6 * dt
    ):
        return None
    visible = float(np.isfinite(pose).all(axis=2).mean(axis=0).min())
    if visible < 0.65:
        return None
    p = np.nanmedian(pose, axis=0)
    shift = np.linalg.norm(pose - p, axis=2)
    displacement = float(np.nanpercentile(shift, 90))
    # A short arm transition at either end can disappear under a whole-window percentile.
    edge = max(2, round(0.16 / dt))
    stable = (
        displacement <= 0.06
        and np.nanpercentile(shift, 85, axis=0).max() <= 0.09
        and all((sub <= 0.09).mean(axis=0).min() >= 0.6 for sub in (shift[:edge], shift[-edge:]))
    )
    # Compact indices 0..11 correspond to COCO 5..16. Test outward motion in
    # each subject's shoulder direction so that forward reaches are not an A pose.
    delta = p[4:6] - p[:2]
    angles = np.degrees(np.arctan2(np.linalg.norm(delta[:, :2], axis=1), -delta[:, 2]))
    axis = p[1, :2] - p[0, :2]
    width = np.linalg.norm(axis)
    outward = (delta[:, :2] @ axis) * [-1, 1] / max(width, 1e-6)
    spread = (
        width > 0.1
        and np.all(outward >= 0.09)
        and np.linalg.norm(p[4] - p[5]) >= width + 0.2
        and np.all((angles >= 20) & (angles <= 75))
    )
    trunk = (p[:2] - p[6:8]).mean(axis=0)
    knee = geometry_angle(np.stack((p[6:12:2], p[7:12:2])), (0, 1), (1, 2))
    upright = (
        np.all(p[6:8, 2] > p[8:10, 2])
        and np.all(p[8:10, 2] > p[10:12, 2])
        and trunk[2] > np.linalg.norm(trunk[:2])
        and np.all(knee <= 30)
    )
    return Window(
        first, end - 1, p, visible, displacement, angles, bool(stable), bool(upright), bool(spread)
    )


def _compatible(neutral, arms, t):
    return (
        t[neutral.last] < t[arms.first]
        and t[arms.first] - t[neutral.last] <= 5
        and np.all(arms.arm_deg - neutral.arm_deg >= 10)
        and np.linalg.norm(arms.pelvis - neutral.pelvis) <= 0.15
    )


def _measure(body, neutral):
    """Each segment uses actual simultaneous endpoints, never differences of filled gaps."""
    pose = body[neutral.first : neutral.last + 1]
    lengths, bends = {}, {}
    for name, triplet in JOINTS.items():
        a, b, c = (i - 5 for i in triplet)
        angles = geometry_angle(pose, (a, b), (b, c))
        if np.isfinite(angles).mean() < 0.5:
            return None
        bends[name] = round(float(np.nanmedian(angles)), 2)
        side, joint = name.split("_")
        if joint == "knee" and bends[name] > 30:
            return None
        segments = ("thigh", "shank") if joint == "knee" else ("upper_arm", "forearm")
        for seg, (i, j) in zip(segments, ((a, b), (b, c))):
            distance = np.linalg.norm(pose[:, i] - pose[:, j], axis=1)
            if np.isfinite(distance).mean() < 0.6 or np.nanmedian(distance) < 0.05:
                return None
            lengths[f"{side}_{seg}"] = round(float(np.nanmedian(distance)), 5)
    return {"segment_lengths_m": lengths, "neutral_bend_deg": bends}


def initialize(capture, first_flash_s):
    """Preserve fixed-window diagnostics, but only publish a measured, stable posture pair."""
    time = np.asarray(capture.time, dtype=float)
    t = time - first_flash_s
    result = {"status": "insufficient", "method": "stable_pair", "warnings": []}
    if len(t) < 2 or not np.isfinite(t).all() or np.any(np.diff(t) <= 0):
        result["warnings"].append("请检查引导起点与录像时间轴")
        return result
    dt = float(np.median(np.diff(t)))
    body = capture.geometry.xyz[:, 5:17]
    supported = capture.geometry.inliers[:, :, 5:17].sum(axis=0) >= 2
    body = np.where(supported[..., None] & np.isfinite(body), body, np.nan)
    result["guide_start_s"] = float(first_flash_s)
    result["guide_windows"] = {}
    for label, (a, b) in zip(("neutral", "a_pose"), GUIDED):
        ref = _window(t, body, a, b, dt)
        result["guide_windows"][label] = ref.describe(time) if ref else None
    windows = []
    for start in np.arange(0, min(SEARCH_S, t[-1]) - 1.6 + 1e-8, STEP_S):
        window = _window(t, body, start, min(start + WINDOW_S, SEARCH_S), dt)
        if window:
            windows.append(window)
    if not windows or windows[-1].first <= windows[0].last:
        result["warnings"].append(
            "缺少两段连续可见的站姿，请检查遮挡和时间戳，两个姿势各保持约 3 秒"
        )
        return result
    result["status"] = "review"
    still = [w for w in windows if w.stable and w.upright]
    neutral = [w for w in still if np.all(w.arm_deg <= 30)]
    spread = [w for w in still if w.spread]
    if not neutral or not spread:
        if not still:
            warning = "未找到稳定直立阶段，请检查抖动、遮挡、膝部弯曲和标定"
        elif not neutral:
            warning = "未找到稳定的垂臂站立，请先自然站立并放下双臂"
        else:
            warning = "未找到稳定的 A 字姿势，请将双臂分别向外打开约 30 至 45 度"
        result["warnings"].append(warning)
        return result
    pairs = []
    for base in neutral:
        for arms in spread:
            if _compatible(base, arms, t):
                # Prefer steady and visible poses, then proximity to the guide.
                cost = base.quality_cost + arms.quality_cost
                cost += 0.001 * (abs(t[base.first] - 0.6) + abs(t[arms.first] - 3.8))
                pairs.append((cost, base, arms))
    if not pairs:
        result["warnings"].append("请保持原地，先垂臂站立，再明显向两侧展开双臂")
        return result
    for _, base, arms in sorted(pairs, key=lambda item: item[0]):
        measures = _measure(body, base)
        if measures is not None:
            result.update(
                measures,
                status="ready",
                pelvis_center_m=base.pelvis.round(5).tolist(),
                arm_spread_deg=arms.arm_deg.round(1).tolist(),
                windows={"neutral": base.describe(time), "a_pose": arms.describe(time)},
            )
            return result
    result["status"] = "insufficient"
    result["warnings"].append("自然站立时缺少连续的有效肢段，请检查遮挡和重建结果")
    return result
