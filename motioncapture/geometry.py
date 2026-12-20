"""Calibrated pinhole cameras. All transforms take world metres to camera metres."""

from dataclasses import dataclass
from itertools import combinations

import cv2
import numpy as np

MIN_SCORE = 0.30
MAX_ERROR_PX = 12.0
MIN_ANGLE_DEG = 12.0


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

    def linearize(self, xyz):
        """Image coordinates and their 2 x 3 derivative w.r.t. a world point."""
        pixels, jac = cv2.projectPoints(
            np.ascontiguousarray(xyz, dtype=float).reshape(-1, 3),
            self.R,
            self.t,
            self.K,
            self.distortion,
        )
        # Translation columns differentiate camera-space coordinates. The
        # world-space derivative also contains the camera rotation.
        return pixels.reshape(-1, 2), jac[:, 3:6].reshape(-1, 2, 3) @ self.R

    def normalized(self, pixels):
        return cv2.undistortPoints(
            np.ascontiguousarray(pixels, dtype=float).reshape(-1, 1, 2), self.K, self.distortion
        ).reshape(-1, 2)

    def usable(self, observations, min_score=MIN_SCORE):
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


class ViewSet:
    """Undistort once per batch. Always test residuals on the original sensor."""

    def __init__(
        self,
        cameras,
        obs,
        min_score=MIN_SCORE,
        max_error_px=MAX_ERROR_PX,
        min_angle_deg=MIN_ANGLE_DEG,
    ):
        self.cameras = cameras
        self.limit = max_error_px
        self.min_angle = min_angle_deg
        self.valid = np.stack([c.usable(v, min_score) for c, v in zip(cameras, obs)])
        self.pixels = np.where(self.valid[..., None], obs[..., :2], 0.0)
        self.weights = np.where(self.valid, np.minimum(obs[..., 2], 1.0), 0.0)
        rows, rays = [], []
        for cam, pixels in zip(cameras, self.pixels):
            uv = cam.normalized(pixels)
            p = np.column_stack((cam.R, cam.t))
            rows.append((uv[..., None] * p[2] - p[:2]) * cam.K.diagonal()[:2, None])
            ray = np.column_stack((uv, np.ones(len(uv)))) @ cam.R
            rays.append(ray / np.linalg.norm(ray, axis=1, keepdims=True))
        self.rows = np.asarray(rows)
        self.angles = {}
        for i, j in combinations(range(len(cameras)), 2):
            dot = np.abs(np.sum(rays[i] * rays[j], axis=1))
            self.angles[i, j] = np.degrees(np.arccos(np.clip(dot, 0, 1)))

    def residuals(self, xyz):
        errors = _errors(self.cameras, xyz, self.pixels)
        return errors, self.valid & (errors <= self.limit)

    def angle(self, support):
        return np.maximum.reduce(
            [np.where(support[i] & support[j], a, 0) for (i, j), a in self.angles.items()]
        )

    def pairs(self):
        for (i, j), angle in self.angles.items():
            use = self.valid[i] & self.valid[j] & (angle >= self.min_angle)
            if use.any():
                yield i, j, use, _dlt(self.rows[[i, j]], self.weights[[i, j]])

    def measure(self, xyz, support=None):
        err, ok = self.residuals(xyz)
        if support is not None:
            ok &= support
        angle = self.angle(ok)
        good = angle >= self.min_angle
        ok[:, ~good] = False
        rms = np.sqrt((np.where(ok, err, 0) ** 2).sum(axis=0) / np.maximum(1, ok.sum(axis=0)))
        return Reconstruction(
            np.where(good[:, None], xyz, np.nan),
            ok,
            np.where(good, rms, np.nan),
            np.where(good, angle, np.nan),
        )

    def refine(self, xyz):
        """Refine DLT in distorted pixels. Reject updates that lose geometrical support."""
        err, support = self.residuals(xyz)
        for _ in range(3):
            h = np.zeros((len(xyz), 3, 3))
            g = np.zeros_like(xyz)
            for i, c in enumerate(self.cameras):
                keep = support[i]
                if not keep.any():
                    continue
                uv, jac = c.linearize(xyz[keep])
                r = uv - self.pixels[i, keep]
                w = self.weights[i, keep] / (1 + (err[i, keep] / self.limit) ** 2)
                jt = jac.swapaxes(1, 2) * w[:, None, None]
                h[keep] += jt @ jac
                g[keep] += (jt @ r[..., None])[..., 0]
            step = np.linalg.solve(h + np.eye(3) * 1e-6, g[..., None])[..., 0]
            if np.max(np.abs(step)) < 1e-8:
                break
            trial = xyz - step
            new_err, new_ok = self.residuals(trial)
            # Compare the same sensors when support counts tie. Truncated errors
            # stop one far-away detection dominating the inlier set.
            gain = np.sum(
                self.weights
                * (np.minimum(err, self.limit) ** 2 - np.minimum(new_err, self.limit) ** 2),
                axis=0,
            )
            extra = new_ok.sum(0) - support.sum(0)
            take = ((extra > 0) | ((extra == 0) & (gain > 1e-9))) & (
                self.angle(new_ok) >= self.min_angle
            )
            if not take.any():
                break
            xyz[take] = trial[take]
            err[:, take], support[:, take] = new_err[:, take], new_ok[:, take]
        return self.measure(xyz)


def triangulate(
    cameras,
    observations,
    *,
    min_score=MIN_SCORE,
    max_error_px=MAX_ERROR_PX,
    min_angle_deg=MIN_ANGLE_DEG,
    robust=True,
    view_weights=None,
):
    """Triangulate synchronized (view, point, [u, v, score]) detections.

    Exhaustive two-view hypotheses, then a consensus refit. Scores are ranking
    weights, not calibrated probabilities. robust=False reproduces the original
    framewise DLT estimator for comparison with existing exports.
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
    views = ViewSet(cameras, obs, min_score, max_error_px, min_angle_deg)
    if robust and view_weights is not None:
        w = np.asarray(view_weights, dtype=float)
        if w.shape != (len(cameras),) or not np.all((0 < w) & (w <= 1)):
            raise ValueError("Expected one view weight in (0, 1] per camera")
        views.weights *= w[:, None]
    support = np.zeros_like(views.valid)
    best = np.full(obs.shape[1], -np.inf)
    seeds = np.full((obs.shape[1], 3), np.nan)
    for i, j, use, xyz in views.pairs():
        err, ok = views.residuals(xyz)
        votes = views.weights / (1 + (err / max_error_px) ** 2)
        if robust:
            # Two nearly opposing rays may have a tiny residual but poor depth.
            # Reward wider consensus and let near misses break close ties.
            quality = votes.sum(0) * (0.35 + 0.65 * np.sin(np.radians(views.angle(ok))))
        else:
            quality = np.where(ok, votes, 0).sum(0)
        rank = ok.sum(0) + quality / (len(cameras) + 1)
        take = use & ok[i] & ok[j] & (rank > best)
        support[:, take] = ok[:, take]
        seeds[take] = xyz[take]
        best[take] = rank[take]

    for _ in cameras:
        xyz = _dlt(views.rows, views.weights * support)
        _, ok = views.residuals(xyz)
        remove = support & ~ok
        if not remove.any():
            break
        support[remove] = False
    if not robust:
        return views.measure(xyz, support)
    # A refit may violate the residual bound for a previously accepted view.
    # Keep the better supported seed in this case, never an unsupported refit.
    lost = ~np.isfinite(best) | (ok.sum(0) < np.floor(best)) | (views.angle(ok) < min_angle_deg)
    xyz[lost] = seeds[lost]
    return views.refine(xyz)
