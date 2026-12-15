"""Calibrated pinhole cameras. All transforms take world metres to camera metres."""

from dataclasses import dataclass
from itertools import combinations

import cv2
import numpy as np


@dataclass
class Camera:
    name: str
    size: tuple[int, int]
    K: np.ndarray
    distortion: np.ndarray
    R: np.ndarray
    t: np.ndarray

    def __post_init__(self):
        self.size = tuple(self.size)
        for field, shape in (("K", (3, 3)), ("distortion", (-1,)), ("R", (3, 3)), ("t", (3,))):
            value = np.asarray(getattr(self, field), dtype=np.float64).reshape(shape)
            if not np.isfinite(value).all():
                raise ValueError(f"Non-finite {field} in {self.name}")
            setattr(self, field, value)
        if len(self.size) != 2 or min(self.size) <= 0 or not self.name:
            raise ValueError("Invalid camera name or size")
        if len(self.distortion) not in (4, 5, 8, 12, 14):
            raise ValueError("Expected OpenCV pinhole distortion coefficients")
        if not np.allclose(self.R.T @ self.R, np.eye(3), atol=1e-5) or np.linalg.det(self.R) < 0:
            raise ValueError("R must be a proper rotation")
        if (
            min(self.K[0, 0], self.K[1, 1]) <= 0
            or not np.allclose(self.K[2], [0, 0, 1])
            or not np.allclose(self.K[[0, 1], [1, 0]], 0)
        ):
            raise ValueError("Expected a positive focal length and zero skew")

    @property
    def center(self):
        return -self.R.T @ self.t

    def project(self, xyz):
        pixels, _ = cv2.projectPoints(
            np.ascontiguousarray(xyz, dtype=float).reshape(-1, 3),
            self.R,
            self.t,
            self.K,
            self.distortion,
        )
        return pixels.reshape(-1, 2)

    def normalized(self, pixels):
        return cv2.undistortPoints(
            np.ascontiguousarray(pixels, dtype=float).reshape(-1, 1, 2), self.K, self.distortion
        ).reshape(-1, 2)

    def usable(self, observations, min_score=0.3):
        """A pose prior may predict points beyond the actual image boundary."""
        xy = observations[..., :2]
        return (
            np.isfinite(observations).all(axis=-1)
            & (observations[..., 2] >= min_score)
            & ((xy >= 0) & (xy < self.size)).all(axis=-1)
        )


@dataclass
class Reconstruction:
    xyz: np.ndarray  # (points, 3), NaN where no valid geometry exists
    inliers: np.ndarray  # (cameras, points)
    rms_px: np.ndarray  # per-point inlier reprojection RMS, in original pixels
    angle_deg: np.ndarray  # largest acute angle between inlier rays


def _dlt(rows, weights):
    # Two homogeneous equations per camera. The last right singular vector gives X.
    a = rows * np.sqrt(weights)[..., None, None]
    a = a.transpose(1, 0, 2, 3).reshape(a.shape[1], -1, 4)
    last = np.linalg.svd(a, full_matrices=False)[2][:, -1]
    return np.divide(
        last[:, :3],
        last[:, 3:4],
        out=np.full_like(last[:, :3], np.nan),
        where=np.abs(last[:, 3:4]) > 1e-10,
    )


def _errors(cameras, xyz, pixels):
    errors = np.full(pixels.shape[:2], np.inf)
    for i, cam in enumerate(cameras):
        valid = np.isfinite(xyz).all(axis=1) & (xyz @ cam.R[2] + cam.t[2] > 1e-6)
        if valid.any():
            residual = cam.project(xyz[valid]) - pixels[i, valid]
            errors[i, valid] = np.linalg.norm(residual, axis=1)
    return errors


def triangulate(cameras, observations, *, min_score=0.3, max_error_px=12.0, min_angle_deg=12.0):
    """Triangulate synchronized (view, point, [u, v, score]) observations in camera order.

    Pair consensus rejects inconsistent views. Invalid points remain missing. Scores
    are ranking weights from the detector, not calibrated probabilities.
    """
    obs = np.asarray(observations, dtype=float)
    if (
        len(cameras) < 2
        or obs.ndim != 3
        or obs.shape[0] != len(cameras)
        or obs.shape[1] == 0
        or obs.shape[2] != 3
    ):
        raise ValueError("Provide [u, v, score] for each point in at least two views")
    if not (0 < min_score <= 1 and 0 < min_angle_deg <= 90 and 0 < max_error_px < np.inf):
        raise ValueError("Invalid triangulation thresholds")
    n = obs.shape[1]
    valid = np.stack([cam.usable(view, min_score) for cam, view in zip(cameras, obs)])
    pixels = np.where(valid[..., None], obs[..., :2], 0.0)
    weights = np.where(valid, np.minimum(obs[..., 2], 1.0), 0.0)
    rows, rays = [], []
    for i, cam in enumerate(cameras):
        uv = cam.normalized(pixels[i])
        p = np.column_stack((cam.R, cam.t))
        rows.append((uv[..., None] * p[2] - p[:2]) * cam.K.diagonal()[:2, None])
        ray = np.column_stack((uv, np.ones(n))) @ cam.R
        rays.append(ray / np.linalg.norm(ray, axis=1, keepdims=True))
    rows = np.asarray(rows)
    pairs = {}
    support = np.zeros_like(valid)
    best = np.full(n, -np.inf)
    for i, j in combinations(range(len(cameras)), 2):
        dot = np.abs(np.sum(rays[i] * rays[j], axis=1))
        angle = np.degrees(np.arccos(np.clip(dot, 0, 1)))
        pairs[i, j] = angle
        use = valid[i] & valid[j] & (angle >= min_angle_deg)
        if not use.any():
            continue
        xyz = _dlt(rows[[i, j]], weights[[i, j]])
        err = _errors(cameras, xyz, pixels)
        ok = valid & (err <= max_error_px)
        # Prefer more independent observations, then well-supported low-residual fits.
        quality = np.sum(np.where(ok, weights / (1 + (err / max_error_px) ** 2), 0), axis=0)
        rank = ok.sum(axis=0) + quality / (len(cameras) + 1)
        take = use & ok[i] & ok[j] & (rank > best)
        support[:, take] = ok[:, take]
        best[take] = rank[take]

    # Refit on all agreeing views. Never restore a view pruned for a large residual.
    for _ in cameras:
        xyz = _dlt(rows, weights * support)
        err = _errors(cameras, xyz, pixels)
        remove = support & ~(err <= max_error_px)
        if not remove.any():
            break
        support[remove] = False
    angle = np.maximum.reduce(
        [np.where(support[i] & support[j], a, 0) for (i, j), a in pairs.items()]
    )
    good = angle >= min_angle_deg
    xyz[~good] = np.nan
    support[:, ~good] = False
    rms = np.sqrt((np.where(support, err, 0) ** 2).sum(axis=0) / np.maximum(1, support.sum(axis=0)))
    rms[~good] = np.nan
    angle[~good] = np.nan
    return Reconstruction(xyz, support, rms, angle)
