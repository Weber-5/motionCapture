"""Conservative, post-inference clock refinement for host-timed single-person recordings."""

from dataclasses import replace
from itertools import combinations

import numpy as np

from .refine import _sampson, _skew

HZ = 120
RADIUS = 30  # ±250 ms around the measured host mapping
BASE = 12  # motion over a 200 ms interval
MARGIN = RADIUS + BASE
LAGS = np.arange(-RADIUS, RADIUS + 1)


def _timeline(tracks, clocks):
    start = max((tr.time[0] - b) / a for tr, (a, b) in zip(tracks, clocks))
    stop = min((tr.time[-1] - b) / a for tr, (a, b) in zip(tracks, clocks))
    if stop - start < 3.0:
        return None
    # Cover long takes at several locations without constructing a dense 120 Hz movie.
    count = int((stop - start) * HZ)
    extent = min(count, HZ * 4)
    blocks = min(10, max(1, count // extent))
    if count <= 40 * HZ:
        groups = [np.arange(count)]
    else:
        groups = [i + np.arange(extent) for i in np.linspace(0, count - extent, blocks, dtype=int)]
    seconds = start + np.concatenate(groups) / HZ
    centers = np.concatenate(
        [np.arange(MARGIN, len(g) - MARGIN, 4) + i * extent for i, g in enumerate(groups)]
    )
    # Exclude both search margins from the split so fit and check use disjoint samples.
    midpoint = (start + stop) / 2
    fit = seconds[centers] < midpoint - (MARGIN + 5) / HZ
    check = seconds[centers] > midpoint + (MARGIN + 5) / HZ
    return seconds, centers, fit, check


def _rays(tr, clock, seconds):
    camera = tr.camera
    short = replace(tr, points=tr.points[:, 5:17])
    sample = short.sample(clock[0] * seconds + clock[1])
    usable = camera.usable(sample)
    xy = camera.normalized(sample[..., :2]).reshape(len(seconds), 12, 2)
    rays = np.concatenate([xy, np.ones_like(xy[..., :1])], axis=2)
    rays[~usable] = np.nan
    return rays


def _curve(a, b, x, y, centers, fit, check):
    """Compare changes in signed epipolar residual. Constant geometric bias cancels."""
    baseline = b.center - a.center
    distance = np.linalg.norm(baseline)
    if distance < 1e-5:
        return None
    E = b.R @ _skew(baseline / distance) @ a.R.T
    fa, fb = a.K.diagonal()[:2], b.K.diagonal()[:2]
    x0, x1 = x[centers - BASE], x[centers + BASE]
    moving = np.linalg.norm((x1 - x0)[..., :2] * fa, axis=2) >= 8
    # Require continuous valid measurements in the searched interval on the moving view.
    invalid = np.vstack([np.zeros(12), np.cumsum(~np.isfinite(y).all(axis=-1), axis=0)])
    moving &= invalid[centers + MARGIN + 1] == invalid[centers - MARGIN]
    masks = [moving & group[:, None] for group in (fit, check)]
    if any(mask.sum() < 48 or mask.any(axis=1).sum() < 12 for mask in masks):
        return None
    selected = masks[0] | masks[1]
    split = masks[0][selected]
    u, v = x0[selected], x1[selected]
    t, p = np.nonzero(selected)
    index = centers[t]
    costs = []
    absolute = []
    for shift in LAGS:
        lo = _sampson(u, y[index + shift - BASE, p], E, fa, fb)
        hi = _sampson(v, y[index + shift + BASE, p], E, fa, fb)
        residual = np.minimum(np.abs(hi - lo), 20)
        costs.append([residual[split].mean(), residual[~split].mean()])
        absolute.append(np.minimum(np.abs(hi[~split]), 30).mean())
    return np.array(costs).T, np.array(absolute), [int(mask.sum()) for mask in masks]


def _estimate(cost):
    best = int(cost.argmin())
    if best < 2 or best >= len(LAGS) - 2:
        return None
    # A nearly flat curve or comparable peak far away provides no timing evidence.
    other = cost[np.abs(LAGS - LAGS[best]) >= 9].min()
    if other - cost[best] < max(0.12, 0.035 * cost[best]):
        return None
    left, mid, right = cost[best - 1 : best + 2]
    denom = max(left + right - 2 * mid, 1e-9)
    return (LAGS[best] + np.clip((left - right) / (2 * denom), -0.5, 0.5)) / HZ


def refine_motion_clocks(tracks, clocks, check=None):
    """Return new clocks and evidence. Never overwrite the measured host timestamps."""
    original = np.array(clocks, dtype=float, copy=True)
    names = [tr.camera.name for tr in tracks]
    report = {
        "method": "motion_epipolar",
        "applied": False,
        "reference": names[0],
        "search_ms": 1000 * RADIUS / HZ,
        "pairs": [],
    }

    def reject(reason):
        report.update(reason=reason, offsets_ms=dict.fromkeys(names, 0))
        return original.copy(), report

    if len(tracks) < 3 or any(tr.points.shape[1] < 17 for tr in tracks):
        return reject("可用机位或人体关键点不足")
    timeline = _timeline(tracks, original)
    if timeline is None:
        return reject("共同片段过短，无法独立复核")
    seconds, indices, fit, verify = timeline
    rays = [_rays(tr, clock, seconds) for tr, clock in zip(tracks, original)]
    edges = []
    for i, j in combinations(range(len(tracks)), 2):
        if check:
            check()
        curve = _curve(tracks[i].camera, tracks[j].camera, rays[i], rays[j], indices, fit, verify)
        pair = {"cameras": [names[i], names[j]], "accepted": False}
        report["pairs"].append(pair)
        if curve is None:
            pair["reason"] = "两段清晰动作不足"
            continue
        costs, absolute, samples = curve
        train, test = map(_estimate, costs)
        pair.update(
            samples=samples,
            fit_ms=None if train is None else round(float(train * 1000), 2),
            check_ms=None if test is None else round(float(test * 1000), 2),
        )
        if train is None or test is None or abs(train - test) > 0.033:
            pair["reason"] = "偏移峰值不明确或前后片段不一致"
            continue
        # Evaluate spatial disagreement at the proposed alignment. A large lag alone
        # can create a large error on the original host clock even with a good rig.
        if np.interp(train * HZ, LAGS, absolute) > 18:
            pair["reason"] = "跨机位几何误差过大，请复核标定"
            continue
        pair["accepted"] = True
        edges.append((i, j, train, costs[1], absolute))

    # Require redundant paths to every camera, not a chain of unverified lags.
    rows = np.zeros((len(edges), len(tracks)))
    for row, (i, j, *_) in zip(rows, edges):
        row[i], row[j] = -1, 1
    if np.abs(rows).sum(axis=0).min() < 2 or np.linalg.matrix_rank(rows[:, 1:]) < len(tracks) - 1:
        return reject("动作、可见率或机位间一致性不足，请保留电脑时间或手动对时")
    delays = np.array([edge[2] for edge in edges])
    offsets = np.r_[0.0, np.linalg.lstsq(rows[:, 1:], delays, rcond=None)[0]]
    if np.max(np.abs(rows @ offsets - delays)) > 0.020 or np.max(np.abs(offsets)) >= 0.23:
        return reject("不同机位推算的偏移不一致，或偏移接近搜索边界")
    offsets[np.abs(offsets) < 0.0125] = 0
    if not np.any(offsets):
        return reject("未发现需要修正的稳定时差")
    before, after = [], []
    for i, j, _, cost, absolute in edges:
        shift = (offsets[j] - offsets[i]) * HZ
        if abs(shift) > RADIUS:
            return reject("推算偏移超出可复核范围")
        ref, candidate = cost[RADIUS], np.interp(shift, LAGS, cost)
        if (
            candidate > ref + max(0.25, ref * 0.05)
            or np.interp(shift, LAGS, absolute) > min(18, absolute[RADIUS] + 0.5)
        ):
            return reject("保留片段中有机位误差增大")
        before.append(ref)
        after.append(candidate)
    ref, candidate = float(np.mean(before)), float(np.mean(after))
    report["check_motion_px"] = [round(ref, 4), round(candidate, 4)]
    if ref - candidate < max(0.12, 0.05 * ref):
        return reject("保留片段未显示足够的动作对齐改善")
    corrected = original.copy()
    corrected[:, 1] += offsets * original[:, 0]
    report.update(
        applied=True,
        reason="前后片段与多机位复核通过",
        offsets_ms=dict(zip(names, (1000 * offsets).round(3).tolist())),
    )
    return corrected, report
