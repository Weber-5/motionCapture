"""ChArUco calibration for fixed phone cameras with one shared floor board."""

import json
from dataclasses import asdict
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np

from .geometry import Camera
from .video import frames

SQUARE = 0.045
MARKER = 0.032
COLS, ROWS = 8, 6
DICTIONARY = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
BOARD = cv2.aruco.CharucoBoard((COLS, ROWS), SQUARE, MARKER, DICTIONARY)


def board_svg(*, floor=False):
    """A3 for close-ups, double linear dimensions for the more distant floor target."""
    width, height = (840, 594) if floor else (420, 297)
    image = BOARD.generateImage((3600, 2700), marginSize=0)
    # Compress runs of equal rows into rectangles. No external files or raster scaling.
    cuts = np.flatnonzero((image[1:] != image[:-1]).any(axis=1)) + 1
    edges = np.r_[0, cuts, image.shape[0]]
    rects = []
    for top, bottom in pairwise(edges):
        xs = np.flatnonzero(np.diff(np.r_[False, image[top] == 0, False]))
        for left, right in xs.reshape(-1, 2):
            rects.append(f"M{left} {top}H{right}V{bottom}H{left}Z")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" '
        'viewBox="0 0 4200 2970"><rect width="4200" height="2970" fill="white"/>'
        '<path transform="translate(300 135)" fill="black" shape-rendering="crispEdges" d="'
        + "".join(rects)
        + '"/></svg>'
    )


def _board_views(path, *, stride, limit):
    detector = cv2.aruco.CharucoDetector(BOARD)
    views = []
    size = None
    for index, (_, image) in enumerate(frames(path)):
        if index % stride:
            continue
        if size and size != image.shape[1::-1]:
            raise ValueError(f"Resolution changed in {path}")
        size = image.shape[1::-1]
        corners, ids, _, _ = detector.detectBoard(image)
        if ids is None or len(ids) < 10 or BOARD.checkCharucoCornersCollinear(ids):
            continue
        points = BOARD.getChessboardCorners()[ids.ravel()]
        views.append((points, corners.reshape(-1, 2)))
        if len(views) >= limit:
            break
    if not views:
        raise ValueError(f"No usable ChArUco views in {path}")
    return size, views


def floor_pose(name, size, K, distortion, board_points, pixels, square_mm):
    # Origin at board center, +X to its right, +Y towards its top edge, +Z above floor.
    world = np.array(board_points, dtype=float)
    world[:, 0] -= COLS * SQUARE / 2
    world[:, 1] = ROWS * SQUARE / 2 - world[:, 1]
    if not 0 < square_mm < np.inf:
        raise ValueError("Use the measured length of a floor square in millimetres")
    world *= square_mm / (1000 * SQUARE)
    pixels = np.asarray(pixels, dtype=float)
    _, rvecs, tvecs, _ = cv2.solvePnPGeneric(world, pixels, K, distortion, flags=cv2.SOLVEPNP_IPPE)
    solutions = []
    for rv, tv in zip(rvecs, tvecs):
        rv, tv = cv2.solvePnPRefineLM(world, pixels, K, distortion, rv, tv)
        camera = Camera(name, size, K, distortion, cv2.Rodrigues(rv)[0], tv)
        if camera.center[2] <= 0 or np.min(world @ camera.R[2] + camera.t[2]) <= 0:
            continue
        residual = camera.project(world) - pixels
        rms = float(np.sqrt(np.mean(np.sum(residual**2, axis=1))))
        solutions.append((rms, camera))
    if not solutions:
        raise ValueError(f"Cannot locate {name} above the floor board")
    return min(solutions, key=lambda item: item[0])


def recording(folder, stem):
    files = [
        p
        for p in folder.iterdir()
        if p.is_file() and p.stem == stem and p.suffix.lower() in (".mp4", ".mov", ".mkv")
    ]
    if len(files) != 1:
        raise ValueError(f"Expected one {stem}.mp4, .mov or .mkv in {folder}")
    return files[0]


def calibrate(folder: Path, floor_square_mm):
    """Use a varied board sweep for intrinsics and a stationary floor board for extrinsics."""
    size, views = _board_views(recording(folder, "intrinsics"), stride=12, limit=60)
    if len(views) < 12:
        raise ValueError(f"{folder.name}: fewer than 12 usable board views, record another sweep")
    objects, pixels = zip(*views)
    rms, K, d, rotations, _ = cv2.calibrateCamera(
        objects, pixels, size, None, None, flags=cv2.CALIB_FIX_K3
    )
    normals = np.array([cv2.Rodrigues(v)[0][:, 2] for v in rotations])
    if np.min(normals @ normals.T) > np.cos(np.radians(15)):
        raise ValueError(f"{folder.name}: vary the board tilt more during the sweep")
    floor_size, floor = _board_views(recording(folder, "floor"), stride=3, limit=20)
    if floor_size != size:
        raise ValueError(f"{folder.name}: calibration video sizes differ")
    # Average repeated observations of corresponding corners without mixing their IDs.
    groups = {}
    for obj, image in floor:
        for point, uv in zip(obj, image):
            groups.setdefault(tuple(point), []).append(uv)
    if any(
        np.max(np.linalg.norm(uv - np.median(uv, axis=0), axis=1)) > 3 for uv in groups.values()
    ):
        raise ValueError(f"{folder.name}: unstable floor corners. Keep the camera and board still")
    points = np.array(list(groups))
    pixels = np.array([np.median(uv, axis=0) for uv in groups.values()])
    floor_rms, camera = floor_pose(folder.name, size, K, d, points, pixels, floor_square_mm)
    return camera, {"intrinsics_rms_px": rms, "floor_rms_px": floor_rms, "views": len(views)}


def save_rig(path, cameras):
    if len(cameras) < 2:
        raise ValueError("At least two cameras required")
    records = [asdict(cam) for cam in cameras]
    payload = {"schema": 1, "units": "m", "axes": "Z-up", "cameras": records}
    with path.open("x", encoding="utf-8") as f:
        json.dump(payload, f, default=lambda value: value.tolist(), indent=2, allow_nan=False)


def load_rig(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != 1 or data.get("units") != "m" or data.get("axes") != "Z-up":
        raise ValueError("Expected a Z-up metric calibration, version 1")
    cameras = [Camera(**item) for item in data["cameras"]]
    if len(cameras) < 2 or len({c.name for c in cameras}) != len(cameras):
        raise ValueError("Provide at least two distinct cameras")
    for cam in cameras:
        if cam.name in (".", "..") or any(c in cam.name for c in "/\\:"):
            raise ValueError("Camera names must be folder names")
    return cameras
