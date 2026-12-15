"""Optional rotation-only correction. Never overwrites the input calibration."""

from dataclasses import replace
from itertools import combinations

import cv2
import numpy as np

from .geometry import triangulate


def _skew(v):
    x, y, z = v
    return np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])


def _pairs(cameras, observations):
    rays = []
    for cam, obs in zip(cameras, observations):
        xy = cam.normalized(obs[:, :2])
        rays.append(np.column_stack((xy, np.ones(len(obs)))))
    valid = (observations[..., 2] >= 0.3) & np.isfinite(observations).all(axis=-1)
    for i, j in combinations(range(len(cameras)), 2):
        common = valid[i] & valid[j]
        base = cameras[j].center - cameras[i].center
        if common.sum() < 12 or np.linalg.norm(base) < 1e-6:
            continue
        yield i, j, rays[i][common], rays[j][common], _skew(base / np.linalg.norm(base))


def refine_rotations(cameras, observations):
    """Fit small rotations to synchronized correspondences via robust Sampson residuals.

    Camera centers and scale are fixed. Only use with a calibrated, stationary rig.
    Pass a separate movement clip or calibration prefix, never the evaluation frames.
    """
    if len(cameras) < 3:
        raise ValueError("Rotation refinement needs at least three views")
    pairs = list(_pairs(cameras, observations))
    if {k for pair in pairs for k in pair[:2]} != set(range(len(cameras))):
        raise ValueError("Insufficient common landmarks to refine each camera")
    focal = [c.K.diagonal()[:2] for c in cameras]

    def rotations(delta):
        return [cv2.Rodrigues(v)[0] @ c.R for v, c in zip(delta.reshape(-1, 3), cameras)]

    def residual(delta):
        rot = rotations(delta)
        errors = []
        for i, j, x, y, baseline in pairs:
            essential = rot[j] @ baseline @ rot[i].T
            line_y, line_x = x @ essential.T, y @ essential
            denom = np.sqrt(
                np.sum((line_x[:, :2] / focal[i]) ** 2 + (line_y[:, :2] / focal[j]) ** 2, axis=1)
            )
            errors.append((line_y * y).sum(axis=1) / np.maximum(denom, 1e-8))
        return np.concatenate(errors)

    delta = np.zeros(len(cameras) * 3)
    # 6 px robust scale, one-degree prior. Exceeding two degrees suggests recalibration.
    prior = np.eye(len(delta)) * (6.0 / np.deg2rad(1.0)) ** 2
    for _ in range(10):
        err = residual(delta)
        weights = 1.0 / np.sqrt(1.0 + (err / 6.0) ** 2)
        jac = np.stack(
            [(residual(delta + step) - err) / 1e-6 for step in np.eye(len(delta)) * 1e-6], axis=1
        )
        jt = jac.T * weights
        change = np.linalg.solve(jt @ jac + prior, -(jt @ err + prior @ delta))
        delta += change
        if np.linalg.norm(change) < 1e-6:
            break
    angles = np.degrees(np.linalg.norm(delta.reshape(-1, 3), axis=1))
    if not np.all(angles <= 2):
        raise ValueError("Correction exceeds 2 degrees. Check synchronization and recalibrate.")
    return [replace(c, R=r, t=-r @ c.center) for c, r in zip(cameras, rotations(delta))], angles


def leave_one_out(cameras, observations):
    """Withhold one view at a time. Returns image disagreement in pixels, not 3D accuracy."""
    if len(cameras) < 3:
        raise ValueError("Leave-one-view-out validation needs at least three cameras")
    errors = np.full(observations.shape[:2], np.nan)
    for i, cam in enumerate(cameras):
        train = [j for j in range(len(cameras)) if j != i]
        xyz = triangulate([cameras[j] for j in train], observations[train]).xyz
        target = observations[i]
        ok = (
            (target[:, 2] >= 0.3)
            & np.isfinite(target).all(axis=1)
            & np.isfinite(xyz).all(axis=1)
            & (xyz @ cam.R[2] + cam.t[2] > 1e-6)
        )
        if ok.any():
            diff = cam.project(xyz[ok]) - target[ok, :2]
            errors[i, ok] = np.linalg.norm(diff, axis=1)
    return errors
