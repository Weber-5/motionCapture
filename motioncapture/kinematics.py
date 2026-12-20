"""Robust reprojection, subject-specific lengths and continuity on camera time.

All updates operate on already triangulated points. No poses, angles, synthetic
markers or other recordings are used as ground truth.
"""

import numpy as np

from .continuity import constrain_to_views
from .geometry import Reconstruction
from .markers import NAMES

# Disjoint groups also keep the base pose identical with and without SynthPose.
BODY = (
    (5, 7),
    (7, 9),
    (6, 8),
    (8, 10),
    (11, 13),
    (13, 15),
    (12, 14),
    (14, 16),
    (5, 6),
    (11, 12),
    (5, 11),
    (6, 12),
    (15, 19),
    (17, 19),
    (18, 19),
    (16, 22),
    (20, 22),
    (21, 22),
)
HAND = tuple(
    edge
    for base in (1, 5, 9, 13, 17)
    for edge in ((0, base), (base, base + 1), (base + 1, base + 2), (base + 2, base + 3))
)
MARKERS = tuple(
    (NAMES.index(side + a), NAMES.index(side + b))
    for side in ("l", "r")
    for a, b in (
        ("shoulder", "_lelbow"),
        ("_lelbow", "_melbow"),
        ("_lelbow", "_lwrist"),
        ("_lwrist", "_mwrist"),
        ("_ASIS", "_PSIS"),
        ("_knee", "_mknee"),
        ("_knee", "_ankle"),
        ("_mknee", "_mankle"),
        ("_ankle", "_mankle"),
        ("_5meta", "_big_toe"),
    )
)
WINDOW = 128
CONTEXT = 12


def _references(xyz, angle, counts, edges):
    """Estimate each length from this take, favoring well-conditioned views."""
    lengths = []
    for a, b in edges:
        length = np.linalg.norm(xyz[:, a] - xyz[:, b], axis=1)
        usable = np.isfinite(length) & (length > 0.005)
        wide = usable & (np.minimum(angle[:, a], angle[:, b]) >= 25)
        multi = wide & (np.minimum(counts[:, a], counts[:, b]) >= 3)
        for keep in (multi, wide, usable):
            if keep.sum() >= 8:
                value = float(np.median(length[keep]))
                # A very broad distribution gives no reliable subject prior.
                if np.median(np.abs(length[keep] - value)) < 0.20 * value:
                    lengths.append((a, b, value))
                break
    return lengths


def _temporal(times, good, acceleration):
    """Second divided differences, scaled in metres/second². Break at any hole."""
    h = np.diff(times)
    contiguous = h <= 1.6 * np.median(h)
    active = good[:-2] & good[1:-1] & good[2:] & (contiguous[1:] & contiguous[:-1])[:, None]
    scale = (2.0 / (h[1:] + h[:-1]))[:, None] * active / acceleration
    left = scale / h[:-1, None]
    right = scale / h[1:, None]
    return left, -(left + right), right


def _add_temporal(out, value, coeff):
    # D.T @ (D @ value) without building the global sparse matrix.
    a, b, c = coeff
    v = a[..., None] * value[:-2] + b[..., None] * value[1:-1] + c[..., None] * value[2:]
    out[:-2] += a[..., None] * v
    out[1:-1] += b[..., None] * v
    out[2:] += c[..., None] * v


def _add_lengths(out, residual, directions, left, right):
    v = residual[..., None] * directions
    np.add.at(out, (slice(None), left), v)
    np.add.at(out, (slice(None), right), -v)


def _mv(matrix, vec):
    return (matrix @ vec[..., None])[..., 0]


def _step(hessian, gradient, coeff, left, right, directions):
    """Block Jacobi preconditioned CG for a damped Gauss-Newton step.

    A variable is a single XYZ triple. Only adjacent times and the ends of
    each link interact. Memory is linear in the number of joints and frames.
    """
    diag = hessian.copy()
    for start, v in enumerate(coeff):
        diag[start : start + len(v)] += (v**2)[..., None, None] * np.eye(3)
    blocks = directions[..., :, None] * directions[..., None, :]
    for ids in (left, right):
        np.add.at(diag, (slice(None), ids), blocks)
    inv = np.linalg.inv(diag)
    step = np.zeros_like(gradient)
    residual = -gradient
    search = _mv(inv, residual)
    rho = initial = np.sum(search * residual)
    for _ in range(18):
        if rho <= 1e-8 * initial:
            break
        q = _mv(hessian, search)
        _add_temporal(q, search, coeff)
        lengths = np.sum((search[:, left] - search[:, right]) * directions, axis=-1)
        _add_lengths(q, lengths, directions, left, right)
        scale = rho / np.sum(search * q)
        step += scale * search
        residual -= scale * q
        z = _mv(inv, residual)
        new_rho = np.sum(residual * z)
        search = z + (new_rho / rho) * search
        rho = new_rho
    return step


def _fit(cameras, times, obs, source, references, acceleration, check, view_weights):
    good = np.isfinite(source).all(-1)
    xyz = np.where(good[..., None], source, 0.0)
    coeff = _temporal(times, good, acceleration)
    # Suppress one-frame swaps in the starting point, never across a gap.
    active = coeff[0] > 0
    mid = np.median(np.stack((xyz[:-2], xyz[1:-1], xyz[2:])), axis=0)
    xyz[1:-1][active] = mid[active]
    left = np.array([a for a, _, _ in references], dtype=int)
    right = np.array([b for _, b, _ in references], dtype=int)
    target = np.array([length for _, _, length in references])
    # Shoulder, pelvis and trunk locations move relative to the surface.
    loose = [(a, b) in BODY[8:12] for a, b, _ in references] if 17 <= source.shape[1] <= 23 else []
    sigma = np.clip(0.07 * target, 0.009, 0.035)
    if loose:
        sigma[loose] *= 1.7
    linked = good[:, left] & good[:, right]
    valid = np.stack([c.usable(o) for c, o in zip(cameras, obs)]) & good
    for iteration in range(8):
        if check:
            check()
        h = np.broadcast_to(50.0 * np.eye(3), (*good.shape, 3, 3)).copy()
        g = np.zeros_like(xyz)
        for c, view, keep, reliability in zip(cameras, obs, valid, view_weights):
            ok = keep & (xyz @ c.R[2] + c.t[2] > 1e-6)
            if not ok.any():
                continue
            uv, jac = c.linearize(xyz[ok])
            residual = uv - view[ok, :2]
            # Bounded per-view confidence and Cauchy IRLS on the 2-D residual.
            # Broader first iterations permit changes to the original inliers.
            radius = 17.0 if iteration < 2 else 10.0
            w = reliability * (np.minimum(view[ok, 2], 1.0) / 4.2) ** 2
            w /= 1 + np.sum(residual**2, axis=1) / radius**2
            jt = jac.swapaxes(1, 2) * w[:, None, None]
            h[ok] += jt @ jac
            g[ok] += _mv(jt, residual)
        delta = xyz[:, left] - xyz[:, right]
        dist = np.linalg.norm(delta, axis=-1)
        directions = delta * (linked / (sigma * np.maximum(dist, 1e-7)))[..., None]
        _add_lengths(g, (dist - target) / sigma, directions, left, right)
        _add_temporal(g, xyz, coeff)
        dx = _step(h, g, coeff, left, right, directions)
        if not np.isfinite(dx).all():
            raise ValueError("骨架优化数值异常，请检查标定和对时，或改用逐帧重建。")
        size = np.linalg.norm(dx, axis=-1, keepdims=True)
        xyz += dx * np.minimum(1.0, 0.15 / np.maximum(size, 1e-9))
        if iteration >= 3 and np.max(size) < 0.00015:
            break
    return xyz


def optimize(cameras, times, obs, frame, view_weights, check=None):
    """Fit overlapping windows, then verify the emitted XYZ against current images."""
    total, count = frame.xyz.shape[:2]
    groups = [(0, 23, BODY, 16.0)]
    if count >= 133:
        # Facial landmarks have no fixed bone length. Allow faster motion.
        groups.extend([(23, 91, (), 32.0), (91, 112, HAND, 28.0), (112, 133, HAND, 28.0)])
    if count >= 168:
        groups.append((133, 168, MARKERS, 18.0))
    report = {"bones": [], "window_frames": WINDOW, "context_frames": CONTEXT, "updated_points": 0}
    if total < 3 or count < 17 or not np.any(frame.rms_px > 1e-4):
        return frame, report
    out = Reconstruction(
        frame.xyz.copy(), frame.inliers.copy(), frame.rms_px.copy(), frame.angle_deg.copy()
    )
    for start, stop, edges, accel in groups:
        stop = min(stop, count)
        sl = slice(start, stop)
        source = frame.xyz[:, sl]
        if not np.isfinite(source).any():
            continue
        lengths = _references(
            source,
            frame.angle_deg[:, sl],
            frame.inliers[:, :, sl].sum(0),
            [(i, j) for i, j in edges if i < stop - start and j < stop - start],
        )
        report["bones"].extend(
            {"indices": [start + i, start + j], "length_m": length} for i, j, length in lengths
        )
        for begin in range(0, total, WINDOW):
            end = min(total, begin + WINDOW)
            lo = max(0, begin - CONTEXT)
            hi = min(total, end + CONTEXT)
            proposal = _fit(
                cameras,
                times[lo:hi],
                obs[:, lo:hi, sl],
                source[lo:hi],
                lengths,
                accel,
                check,
                view_weights,
            )
            adjusted = constrain_to_views(
                cameras,
                times[lo:hi],
                obs[:, lo:hi, sl],
                source[lo:hi],
                proposal,
            )
            take = slice(begin - lo, end - lo)
            shape = (hi - lo, stop - start)
            out.xyz[begin:end, sl] = adjusted.xyz.reshape(*shape, 3)[take]
            out.inliers[:, begin:end, sl] = adjusted.inliers.reshape(len(cameras), *shape)[:, take]
            out.rms_px[begin:end, sl] = adjusted.rms_px.reshape(shape)[take]
            out.angle_deg[begin:end, sl] = adjusted.angle_deg.reshape(shape)[take]
            report["updated_points"] += int(
                np.sum(np.linalg.norm(out.xyz[begin:end, sl] - source[begin:end], axis=2) > 1e-6)
            )
    return out, report
