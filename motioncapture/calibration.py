"""Per-lens ChArUco calibration with one shared, measured floor board."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np

from .geometry import Camera
from .layout import FPS, MODEL, NAMES, SIZE, plan
from .placement import build_references
from .recording import INCOMPLETE, MANIFEST, load_clip
from .video import frames

SQUARE = 0.045
MARKER = 0.032
COLS, ROWS = 8, 6
DICTIONARY = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
BOARD = cv2.aruco.CharucoBoard((COLS, ROWS), SQUARE, MARKER, DICTIONARY)


def inspect_usb_camera(camera):
    """Compare the measured view with the plan without moving the calibrated camera."""
    if camera.size != SIZE or camera.name not in NAMES:
        raise ValueError("Expected a landscape 1920x1080 camera in cam01 to cam04")
    slot = plan()["cameras"][NAMES.index(camera.name)]
    expected = np.asarray(slot["center_m"])
    center = camera.center
    if np.any(center * expected <= 0):
        raise ValueError(
            f"{camera.name}: wrong camera slot or floor orientation. Verify +Y and ports."
        )
    w, h = SIZE
    pixels = [[0, h / 2], [w, h / 2], [w / 2, 0], [w / 2, h]]
    rays = np.column_stack((camera.normalized(pixels), np.ones(4)))
    rays /= np.linalg.norm(rays, axis=1, keepdims=True)
    angles = np.degrees(np.arccos(np.clip((rays[::2] * rays[1::2]).sum(axis=1), -1, 1)))
    # A central standing volume plus hands raised at the centre. No volume is assumed off-centre.
    a = np.arange(32) * np.pi / 16
    ring = np.column_stack((0.35 * np.sin(a), 0.35 * np.cos(a), np.zeros(len(a))))
    probes = np.vstack([ring, ring + [0, 0, 2.0], [0, 0, 2.25]])
    if np.any(probes @ camera.R[2] + camera.t[2] <= 0):
        raise ValueError(f"{camera.name}: camera faces away from the capture area")
    uv = camera.project(probes)
    margin = float(np.minimum(uv, np.array(SIZE) - 1 - uv).min())
    warnings = []
    if margin < 20:
        warnings.append("画面边缘余量不足，请检查头脚、抬手和活动范围")
    if np.linalg.norm(center - expected) > 0.35:
        warnings.append("实测机位与布置相差超过 35 cm，请检查镜头、外参板方向和打印比例")
    return {
        "horizontal_deg": round(float(angles[0]), 2),
        "vertical_deg": round(float(angles[1]), 2),
        "center_m": center.round(4).tolist(),
        "margin_px": round(margin, 1),
        "warnings": warnings,
    }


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


def _detectors(lens):
    def make_detector(scale):
        options = cv2.aruco.CharucoParameters()
        if lens is not None:
            K, distortion = lens
            options.cameraMatrix = np.diag([scale, scale, 1]) @ K
            options.cameraMatrix[:2, 2] += (scale - 1) * 0.5
            options.distCoeffs = distortion
            options.minMarkers = 1
        return cv2.aruco.CharucoDetector(BOARD, options)

    return make_detector(1), make_detector(2) if lens is not None else None


class TileLayoutError(ValueError):
    """The two diagonals encode different orientations of the same printed board."""


def _check_floor_tiles(markers, ids):
    # On this even 8 x 6 board a half turn exchanges tag i with 23-i.
    # Diagnose an assembly error only when one diagonal turned by 180 degrees
    # explains the decoded tag corners across both halves. Never infer world axes.
    if ids is None or len(ids) < 6:
        return
    ideal = np.asarray(BOARD.getObjPoints())[:, :, :2]
    indices = ids.ravel()
    valid = (indices >= 0) & (indices < len(ideal))
    indices = indices[valid]
    if len(indices) < 6 or len(np.unique(indices)) != len(indices):
        return
    measured = np.asarray(markers).reshape(-1, 4, 2)[valid]
    x, y = ideal[indices].mean(axis=1).T
    diagonal = (x < COLS * SQUARE / 2) == (y < ROWS * SQUARE / 2)
    if min(diagonal.sum(), (~diagonal).sum()) < 2:
        return
    target = ideal[indices].copy()
    target[diagonal] = np.roll(ideal[len(ideal) - 1 - indices[diagonal]], 2, axis=1)
    target = target.reshape(-1, 2)
    observed = measured.reshape(-1, 2)
    transform, _ = cv2.findHomography(target, observed)
    if transform is None or not np.isfinite(transform).all():
        return
    predicted = cv2.perspectiveTransform(target[None], transform)[0]
    side = np.median(np.linalg.norm(measured - np.roll(measured, 1, axis=1), axis=2))
    residual = np.linalg.norm(predicted - observed, axis=1).reshape(-1, 4)
    matched = np.median(residual, axis=1) <= max(2.5, side * 0.18)
    if matched.mean() >= 0.85 and matched[diagonal].sum() >= 2 and matched[~diagonal].sum() >= 2:
        raise TileLayoutError(
            "地面板拼接方向不一致。请按上排 1、2，下排 3、4 拼接，文字同向，+Y 朝前。"
        )


def _coherent_view(view):
    """Reject a remote corner from a second board, allowing ordinary lens distortion."""
    objects, pixels = view
    if len(objects) < 10:
        return False
    plane = np.ascontiguousarray(objects[:, :2], dtype=np.float32)
    h, inliers = cv2.findHomography(plane, pixels, cv2.RANSAC, 4.0)
    if h is None or inliers is None or inliers.sum() < 8:
        return False
    projected = cv2.perspectiveTransform(plane[None], h)[0]
    extent = np.ptp(pixels[inliers.ravel() != 0], axis=0).max()
    return bool(np.max(np.linalg.norm(projected - pixels, axis=1)) <= max(24, extent * 0.1))


def _detect(gray, detectors):
    detector, fallback = detectors
    corners, ids, markers, marker_ids = detector.detectBoard(gray)
    if fallback is not None:
        _check_floor_tiles(markers, marker_ids)
    if fallback is not None and (ids is None or len(ids) < 10):
        # Distant tags can fall below the native detector's pixel threshold.
        large = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        corners, ids, markers, marker_ids = fallback.detectBoard(large)
        _check_floor_tiles(markers, marker_ids)
        if corners is not None:
            corners = (corners + 0.5) * 0.5 - 0.5
    if ids is None or len(ids) < 10 or BOARD.checkCharucoCornersCollinear(ids):
        return None
    view = BOARD.getChessboardCorners()[ids.ravel()], corners.reshape(-1, 2)
    return view if _coherent_view(view) else None


def board_outline(jpeg, lens=None, *, floor_slot=None):
    """Preview-only overlay, returned separately in full-resolution sensor coordinates."""
    gray = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None:
        return None
    try:
        detected = _detect(gray, _detectors(lens))
    except TileLayoutError:
        return {"corners": 0, "outline": [], "warning": "拼板方向有误，请检查四页顺序"}
    result = outline(detected)
    if result and floor_slot and lens is not None:
        obj, pixels = detected
        # Scale does not affect the signs used for this orientation check.
        try:
            _, camera = floor_pose(floor_slot, SIZE, *lens, obj, pixels, 90)
            inspect_usb_camera(camera)
        except (cv2.error, ValueError):
            result["warning"] = "请核对板面方向和机位，+Y 朝 01、02"
        else:
            result["points"] = {
                f"{x},{y}": pair
                for (x, y), pair in zip(
                    np.rint(obj[:, :2] / SQUARE).astype(int), pixels.round(2).tolist()
                )
            }
    return result


def outline(detected):
    if detected is None:
        return None
    obj, uv = detected
    h, _ = cv2.findHomography(obj[:, :2], uv)
    if h is None:
        return None
    bounds = np.float32([[[0, 0], [COLS, 0], [COLS, ROWS], [0, ROWS]]]) * SQUARE
    points = cv2.perspectiveTransform(bounds, h)[0]
    if not np.isfinite(points).all():
        return None
    return {"corners": len(obj), "outline": np.round(points, 1).tolist()}


def _board_views(path, *, stride, limit, lens=None, varied=False, progress=None):
    detectors = _detectors(lens)
    views = []
    size = None
    for i, (_, image) in enumerate(frames(path, stride=stride)):
        if progress and i % 10 == 0:
            progress(i * stride + 1, len(views))
        if size and size != image.shape[1::-1]:
            raise ValueError(f"Resolution changed in {path}")
        size = image.shape[1::-1]
        try:
            found = _detect(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), detectors)
        except TileLayoutError as exc:
            raise TileLayoutError(f"{path.parent.name}: {exc}") from exc
        if found is None:
            continue
        if varied and views:
            # Repeated frames from holding a board still must not inflate pose count
            # or dominate the fit. Compare only corresponding board corner IDs.
            previous = dict(zip(map(tuple, views[-1][0]), views[-1][1]))
            changes = [
                np.linalg.norm(uv - previous[tuple(obj)])
                for obj, uv in zip(*found)
                if tuple(obj) in previous
            ]
            if len(changes) >= 8 and np.median(changes) < 3:
                continue
        views.append(found)
    if not views:
        raise ValueError(
            f"{path.parent.name}: No usable ChArUco views in {path.name}. 未识别到可用标定板，请检查是否有实时画面、板面清晰度及遮挡。"
        )
    if limit and len(views) > limit:
        views = [views[i] for i in np.linspace(0, len(views) - 1, limit, dtype=int)]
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


@dataclass
class Lens:
    size: tuple
    K: np.ndarray
    distortion: np.ndarray
    report: dict

    @property
    def parameters(self):
        return self.K, self.distortion


def fit_lens(folder, *, usb=False, square_mm=45, progress=None):
    """Use the measured A3 pattern scale and limit the fit to a spread of sample times."""
    if not 0 < square_mm < np.inf:
        raise ValueError("请填入实测 A3 格长（mm）")
    source = folder / "intrinsics.mkv" if usb else recording(folder, "intrinsics")
    size, views = _board_views(
        source, stride=6 if usb else 12, limit=40 if usb else 60, varied=usb, progress=progress
    )
    if usb and size != SIZE:
        raise ValueError(f"{folder.name}: USB intrinsics require 1920x1080")
    return fit_views(folder.name, size, views, square_mm)


def estimate_lens(size, views, square_mm):
    """Use the same model for provisional angles and the final, independently gated fit."""
    objects, pixels = zip(*views)
    scaled = [np.float32(item * (square_mm / (1000 * SQUARE))) for item in objects]
    rms, K, d, rotations, _ = cv2.calibrateCamera(
        scaled, pixels, size, None, None, flags=cv2.CALIB_FIX_K3 | cv2.CALIB_USE_LU
    )
    normals = np.array([cv2.Rodrigues(v)[0][:, 2] for v in rotations])
    tilt = float(np.degrees(np.arccos(np.clip(np.min(normals @ normals.T), -1, 1))))
    return rms, K, d, tilt


def fit_views(name, size, views, square_mm):
    # Also validate previously recorded samples before solving old captures.
    views = [view for view in views if _coherent_view(view)]
    if len(views) < 12:
        raise ValueError(
            f"{name}: 仅 {len(views)} 个有效视图，至少需要 12 个，请换位置和倾角再补拍"
        )
    rms, K, d, tilt = estimate_lens(size, views, square_mm)
    if not np.isfinite(tilt) or tilt < 15:
        raise ValueError(f"{name}: 目前倾角跨度 {tilt:.1f}°，请向不同方向倾斜补拍，跨度至少 15°")
    if not np.isfinite(rms) or not np.isfinite(K).all() or not np.isfinite(d).all():
        raise ValueError(f"{name}: 内参拟合失败，请重拍中心、四周和不同倾角")
    return Lens(
        size,
        K,
        d.ravel(),
        {"intrinsics_rms_px": rms, "views": len(views), "tilt_span_deg": round(tilt, 2)},
    )


def fit_floor(folder, lens, floor_square_mm, *, usb=False):
    source = folder / "floor.mkv" if usb else recording(folder, "floor")
    size, floor = _board_views(source, stride=3, limit=None, lens=lens.parameters)
    if size != lens.size:
        raise ValueError(f"{folder.name}: calibration video sizes differ")
    if usb and len(floor) < 4:
        raise ValueError(f"{folder.name}: 地面板有效视图不足 4 个，请静置拍摄约 3 秒")
    # Each board coordinate is a unique lookup of the detected ChArUco corner ID.
    groups = {}
    for obj, image in floor:
        for point, uv in zip(obj, image):
            groups.setdefault(tuple(point), []).append(uv)
    # Keep the v1 displacement diagnostic, but allow exploratory calibration
    # with jittery corners. The pose still uses per-ID median observations.
    offsets = np.concatenate(
        [np.linalg.norm(uv - np.median(uv, axis=0), axis=1) for uv in groups.values()]
    )
    max_offset = float(offsets.max())
    above_limit = int(np.count_nonzero(offsets > 3))
    if above_limit and not usb:
        raise ValueError(f"{folder.name}: 地面角点偏移超过 3 px，请固定相机和地面板后重拍")
    if usb:
        groups = {k: v for k, v in groups.items() if len(v) >= 3}
        if len(groups) < 10:
            raise ValueError(f"{folder.name}: 至少 10 个地面角点须各出现 3 次，请重拍")
    points = np.array(list(groups))
    if np.linalg.matrix_rank(points[:, :2] - points[0, :2]) < 2:
        raise ValueError(f"{folder.name}: 地面角点共线，请重拍")
    pixels = np.array([np.median(uv, axis=0) for uv in groups.values()])
    rms, camera = floor_pose(folder.name, size, *lens.parameters, points, pixels, floor_square_mm)
    report = {
        **lens.report,
        "floor_rms_px": rms,
        "floor_views": len(floor),
        "floor_corners": len(groups),
    }
    if usb:
        report.update(inspect_usb_camera(camera))
        report.update(
            floor_max_offset_px=max_offset,
            floor_observations=len(offsets),
            floor_offsets_over_3px=above_limit,
        )
        if above_limit:
            report["warnings"].append(
                f"地面角点偏移超过 3 px（最大 {max_offset:.2f} px，"
                f"{above_limit}/{len(offsets)} 次）。允许试跑，测量前请复核标定。"
            )
    return camera, report


def calibrate(folder: Path, floor_square_mm, *, floor_folder=None, usb=False):
    lens = fit_lens(folder, usb=usb)
    return fit_floor(floor_folder or folder, lens, floor_square_mm, usb=usb)


def save_rig(path, cameras, *, usb=None):
    if len(cameras) < 2:
        raise ValueError("At least two cameras required")
    records = [asdict(cam) for cam in cameras]
    payload = {"schema": 1, "units": "m", "axes": "Z-up", "cameras": records}
    if usb is not None:
        payload["usb"] = usb
    text = json.dumps(payload, default=lambda value: value.tolist(), indent=2, allow_nan=False)
    with path.open("x", encoding="utf-8") as f:
        f.write(text)


def load_rig(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    return _cameras(data)


def _cameras(data):
    if data.get("schema") != 1 or data.get("units") != "m" or data.get("axes") != "Z-up":
        raise ValueError("Expected a Z-up metric calibration, version 1")
    cameras = [Camera(**item) for item in data["cameras"]]
    if len(cameras) < 2 or len({c.name for c in cameras}) != len(cameras):
        raise ValueError("Provide at least two distinct cameras")
    for cam in cameras:
        if cam.name in (".", "..") or any(c in cam.name for c in "/\\:"):
            raise ValueError("Camera names must be folder names")
    return cameras


def require_same_rig(usb, info):
    """Only the actual negotiated modes and port identities define a compatible recording."""
    if (
        not usb
        or info["devices"] != usb.get("devices")
        or info["simulated"] is not usb.get("simulated")
        or usb.get("fps") != FPS
        or usb.get("modes") != info["modes"]
    ):
        raise ValueError(
            "Camera bindings or modes changed. 请检查端口、模拟模式和工作格式并重新标定。"
        )


def load_usb_rig(path, info=None):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    usb = data.get("usb")
    if not usb:
        raise ValueError("Use a measured USB calibration for this recording")
    if info is not None:
        require_same_rig(usb, info)
    cameras = _cameras(data)
    if tuple(c.name for c in cameras) != NAMES or any(c.size != SIZE for c in cameras):
        raise ValueError("USB rig requires ordered cam01 to cam04 at 1920x1080")
    reports = usb.get("reports", {})
    if set(reports) != set(NAMES):
        raise ValueError("USB calibration lacks per-camera quality reports")
    for cam in cameras:
        report = reports[cam.name]
        if not (
            report.get("views", 0) >= 12
            and report.get("tilt_span_deg", 0) >= 15
            and report.get("floor_views", 0) >= 4
            and report.get("floor_corners", 0) >= 10
            and all(0 <= report.get(k, -1) < np.inf for k in ("intrinsics_rms_px", "floor_rms_px"))
        ):
            raise ValueError(f"{cam.name}: incomplete calibration quality checks")
        measured = inspect_usb_camera(cam)
        if not np.allclose(measured["center_m"], report["center_m"], atol=0.0002):
            raise ValueError(f"{cam.name}: rig and measured camera centre disagree")
    return cameras, usb


def load_motion_rig(path, root):
    path, root = Path(path), Path(root)
    if not (root / MANIFEST).is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if (
            "usb" in data
            or (root / INCOMPLETE).exists()
            or any(root.glob("*/motion.timestamps.csv"))
        ):
            raise ValueError("USB recording incomplete or missing its capture manifest")
        return _cameras(data), None
    info = load_clip(root, "motion")
    if info.get("placement", {}).get("state") == "moved":
        raise ValueError("录像中机位发生偏移，不能使用原标定解析。请复核支架并重新标定后录制。")
    if info.get("rig_sha256") and sha256(path.read_bytes()).hexdigest() != info["rig_sha256"]:
        raise ValueError("录像与标定文件不对应，请选择该次录制使用的原标定。")
    cameras, _ = load_usb_rig(path, info)
    return cameras, info


@dataclass
class LensSet:
    lenses: dict
    metadata: dict


def fit_usb_lenses(root, square_mm=45, *, progress=None, legacy=False):
    from .sweep import fit_sweep

    if not 0 < square_mm < np.inf:
        raise ValueError("请填入实测 A3 格长（mm）")
    root = Path(root)
    info = load_clip(root, "intrinsics")
    lenses = fit_sweep(root, info, square_mm, progress, legacy=legacy)
    metadata = {k: info[k] for k in ("devices", "modes", "fps", "simulated")}
    metadata.update(model=MODEL, lens_square_mm=square_mm)
    return LensSet(lenses, metadata)


def reuse_lenses(cameras, usb):
    lenses = {
        c.name: Lens(
            c.size,
            c.K,
            c.distortion,
            {k: usb["reports"][c.name][k] for k in ("views", "tilt_span_deg", "intrinsics_rms_px")},
        )
        for c in cameras
    }
    return LensSet(
        lenses,
        {k: usb[k] for k in ("devices", "modes", "fps", "simulated", "model", "lens_square_mm")},
    )


def fit_usb_floor(lenses, floor, square_mm):
    info = load_clip(floor, "floor")
    require_same_rig(lenses.metadata, info)
    cameras, scores = [], {}
    for name in NAMES:
        try:
            camera, scores[name] = fit_floor(floor / name, lenses.lenses[name], square_mm, usb=True)
        except cv2.error as exc:
            raise ValueError(f"{name}: 地面标定失败，请重新拍摄静止标定板") from exc
        cameras.append(camera)
    return cameras, {
        **lenses.metadata,
        "floor_square_mm": square_mm,
        "background": build_references(floor, info),
        "reports": scores,
        "coordinates": "X_camera = R X_world + t; origin = board centre; +X right, +Y top, +Z up",
    }


def calibrate_usb(lens, floor, path, square_mm, *, lens_square_mm=45, legacy=False):
    """Bind each measured camera to the same Windows video endpoint throughout a session."""
    if path.exists():
        raise FileExistsError(path)
    lenses = fit_usb_lenses(lens, lens_square_mm, legacy=legacy)
    cameras, usb = fit_usb_floor(lenses, floor, square_mm)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_rig(path, cameras, usb=usb)
    return usb["reports"]
