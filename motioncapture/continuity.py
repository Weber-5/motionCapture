"""Enforce the calibrated per-frame observation limits after a motion fit."""

import numpy as np

from .geometry import ViewSet


def _approach(views, start, end, required):
    """Retain a certified endpoint, even with distortion or near an image edge."""
    left, right = start.copy(), end.copy()
    for _ in range(7):
        mid = 0.5 * (left + right)
        _, mask = views.residuals(mid)
        legal = (views.angle(mask) >= views.min_angle) & (mask.sum(0) >= required)
        right[legal] = mid[legal]
        left[~legal] = mid[~legal]
    return views.measure(right)


def _paths(times, weak, valid, candidates, target):
    """Select a consistent correction to the motion fit, not a minimum-speed pose.

    Independent selection between separated, individually valid camera pairs
    can alternate between two depths. Dynamic programming penalizes changes
    in the *correction* without penalizing the subject's predicted velocity.
    """
    gap = np.stack([c.xyz for c in candidates], axis=1) - target[:, None]
    count = np.stack([c.inliers.sum(0) for c in candidates], axis=1)
    angles = np.stack([c.angle_deg for c in candidates], axis=1)
    # Costs in squared metres. One extra inlier earns up to a 2 cm adjustment.
    cost = (gap**2).sum(2) - 0.020**2 * count
    cost += (0.012 * (1 - np.sin(np.deg2rad(angles)))) ** 2
    cost[~np.isfinite(cost)] = np.inf
    gap = np.nan_to_num(gap)
    index = np.full(weak.shape, -1)
    index[weak] = np.arange(len(target))
    choice = np.zeros(len(target), dtype=int)
    dt = np.diff(times)
    link = np.where(dt <= 1.6 * np.median(dt), (1.8 / np.maximum(1.0, 30 * dt)) ** 2, 0.0)
    for j, column in enumerate(weak.T):
        runs = np.flatnonzero(np.diff(column, prepend=False, append=False))
        for begin, end in runs.reshape(-1, 2):
            ids = index[begin:end, j]
            score = cost[ids[0]]
            # Neighboring strong samples carry the motion fit directly.
            if begin and valid[begin - 1, j]:
                score = score + link[begin - 1] * np.sum(gap[ids[0]] ** 2, axis=1)
            previous = []
            for k in range(1, len(ids)):
                delta = gap[ids[k - 1], :, None] - gap[ids[k], None, :]
                transitions = score[:, None] + link[begin + k - 1] * np.sum(delta**2, axis=2)
                previous.append(np.argmin(transitions, axis=0))
                score = cost[ids[k]] + np.min(transitions, axis=0)
            if end < len(times) and valid[end, j]:
                score = score + link[end - 1] * np.sum(gap[ids[-1]] ** 2, axis=1)
            choice[ids[-1]] = np.argmin(score)
            for k in reversed(range(len(previous))):
                choice[ids[k]] = previous[k][choice[ids[k + 1]]]
    # Use the exact candidate, avoiding round-off on the residual boundary.
    return np.stack([c.xyz for c in candidates], axis=1)[np.arange(len(choice)), choice]


def _inside(views, point, support):
    """Project small changes back inside active reprojection bounds.

    Use the gradient of the Euclidean pixel distance. Summing over the cameras
    avoids favoring the last view. The caller still checks the actual pixels,
    since this uses a local linearization and the constraints may conflict.
    """
    for _ in range(4):
        h = np.broadcast_to(np.eye(3) * 30.0, (len(point), 3, 3)).copy()
        g = np.zeros_like(point)
        for camera, pixels, ok in zip(views.cameras, views.pixels, support):
            if not ok.any():
                continue
            uv, jac = camera.linearize(point[ok])
            r = uv - pixels[ok]
            distance = np.linalg.norm(r, axis=1)
            excess = np.maximum(0.0, distance - views.limit * 0.993)
            normal = np.sum(r[..., None] * jac, axis=1) / np.maximum(distance, 1e-9)[:, None]
            normal[excess == 0] = 0.0
            h[ok] += normal[:, :, None] * normal[:, None, :]
            g[ok] += normal * excess[:, None]
        if not g.any():
            break
        point -= np.linalg.solve(h, g[..., None])[..., 0]
    return point


def _relax(cameras, times, obs, xyz, target):
    """Spread abrupt pair changes over nearby supported samples where feasible."""
    valid = np.isfinite(xyz).all(axis=2)
    changed = np.linalg.norm(xyz - target, axis=2) > 0.008
    active = changed.copy()
    active[1:] |= changed[:-1]
    active[:-1] |= changed[1:]
    active &= valid
    if not active.any():
        return
    views = ViewSet(cameras, obs[:, active])
    dt = np.diff(times)
    connected = valid[1:] & valid[:-1] & (dt <= 1.6 * np.median(dt))[:, None]
    weight = connected * (1.4 / np.maximum(1.0, 30 * dt[:, None])) ** 2
    denom = np.ones_like(valid, dtype=float)
    denom[1:] += weight
    denom[:-1] += weight
    for _ in range(3):
        offset = np.where(valid[..., None], xyz - target, 0.0)
        smooth = np.zeros_like(offset)
        smooth[1:] += weight[..., None] * offset[:-1]
        smooth[:-1] += weight[..., None] * offset[1:]
        goal = target[active] + smooth[active] / denom[active, None]
        previous = xyz[active]
        support = views.measure(previous).inliers
        trial = _inside(views, previous + 0.75 * (goal - previous), support)
        after = views.measure(trial)
        take = (after.inliers.sum(0) >= support.sum(0)) & (
            np.linalg.norm(trial - goal, axis=1) < np.linalg.norm(previous - goal, axis=1)
        )
        xyz[active] = np.where(take[:, None], trial, previous)


def constrain_to_views(cameras, times, observations, measured, proposed):
    """Confirm every emitted XYZ against the current cameras, never impute gaps."""
    obs = observations.reshape(len(cameras), -1, 3)
    views = ViewSet(cameras, obs)
    valid = np.isfinite(measured).all(axis=2)
    xyz = np.where(valid[..., None], proposed, np.nan)
    ref = views.measure(measured.reshape(-1, 3))
    fit = views.measure(xyz.reshape(-1, 3))
    weak = (fit.inliers.sum(0) < ref.inliers.sum(0)).reshape(valid.shape)
    if not weak.any():
        return fit
    subset = ViewSet(cameras, obs[:, weak.ravel()])
    start, origin = xyz[weak], measured[weak]
    counts = ref.inliers[:, weak.ravel()].sum(0)
    candidates = [
        subset.measure(start),
        subset.measure(origin),
        _approach(subset, start, origin, counts),
    ]
    for _, _, eligible, end in subset.pairs():
        end[~eligible] = np.nan
        candidates.append(_approach(subset, start, end, 2))
    xyz[weak] = _paths(times, weak, valid, candidates, start)
    _relax(cameras, times, observations, xyz, proposed)
    return views.measure(xyz.reshape(-1, 3))
