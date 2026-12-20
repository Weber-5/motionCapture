"""Local fixed-background comparison for a saved rig. No preview images are persisted."""

from base64 import b64decode, b64encode

import cv2
import numpy as np

from .layout import NAMES, SIZE

WIDTH, HEIGHT = SIZE[0] // 2, SIZE[1] // 2
MAX_POINTS = 1200


def _features(jpeg):
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_REDUCED_GRAYSCALE_2)
    if image is None or image.shape != (HEIGHT, WIDTH):
        raise ValueError("无法读取背景参考帧")
    # Leave the usual participant and floor-board area out of the reference.
    mask = np.full_like(image, 255)
    mask[HEIGHT // 5 :, WIDTH * 7 // 20 : WIDTH * 13 // 20] = 0
    detector = cv2.ORB_create(nfeatures=3500, fastThreshold=10, edgeThreshold=19, nlevels=6)
    keypoints, descriptors = detector.detectAndCompute(image, mask)
    if descriptors is None:
        return np.empty((0, 2), np.float32), np.empty((0, 32), np.uint8)
    # Bound the concentration of features on a single moving object.
    cells = np.zeros((5, 8), int)
    keep = []
    for i in sorted(range(len(keypoints)), key=lambda k: -keypoints[k].response):
        x, y = keypoints[i].pt
        cell = int(y * 5 / HEIGHT), int(x * 8 / WIDTH)
        if cells[cell] < 40:
            cells[cell] += 1
            keep.append(i)
        if len(keep) >= MAX_POINTS:
            break
    return np.float32([keypoints[i].pt for i in keep]), descriptors[keep]


def _matches(first, second):
    x, a = first
    y, b = second
    if min(len(a), len(b)) < 20:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(a, b, k=2)
    matches = {}
    for best, other in pairs:
        if best.distance <= 56 and best.distance < 0.75 * other.distance:
            previous = matches.get(best.trainIdx)
            if previous is None or best.distance < previous.distance:
                matches[best.trainIdx] = best
    if len(matches) < 20:
        return None
    indices = np.array([m.queryIdx for m in matches.values()])
    current = y[list(matches)]
    previous = x[indices]
    H, mask = cv2.findHomography(previous, current, cv2.RANSAC, 2.5)
    if H is None or mask is None:
        return None
    ok = mask.ravel().astype(bool)
    if ok.sum() < max(20, len(matches) * 0.5):
        return None
    old = previous[ok]
    area = cv2.contourArea(cv2.convexHull(old)) / (WIDTH * HEIGHT)
    if area < 0.12:
        return None
    change = 2 * np.linalg.norm(cv2.perspectiveTransform(old[:, None], H)[:, 0] - old, axis=1)
    if not np.isfinite(change).all():
        return None
    median, p90 = np.percentile(change, [50, 90])
    return indices[ok], {
        "matches": int(ok.sum()),
        "coverage": round(area, 3),
        "median_px": round(float(median), 2),
        "p90_px": round(float(p90), 2),
    }


def reference(first, last):
    initial = _features(first)
    matched = _matches(initial, _features(last))
    if not matched:
        return None
    indices, summary = matched
    if summary["median_px"] > 3 or summary["p90_px"] > 6:
        return None
    # Only retain descriptors of landmarks seen at the start AND end of the floor take.
    points, descriptors = initial
    return {
        "version": 1,
        "size": list(SIZE),
        "xy": points[indices].round(2).tolist(),
        "orb": b64encode(descriptors[indices].tobytes()).decode("ascii"),
    }


def compare(saved, jpeg):
    if not saved:
        return {"state": "unknown", "reason": "缺少稳定背景参考，请核对支架或重拍地面"}
    try:
        if saved["version"] != 1 or saved["size"] != list(SIZE):
            raise ValueError
        if not 20 <= len(saved["xy"]) <= MAX_POINTS or len(saved["orb"]) > MAX_POINTS * 44:
            raise ValueError
        points = np.asarray(saved["xy"], dtype=np.float32)
        if (
            points.shape != (len(saved["xy"]), 2)
            or not ((points >= 0) & (points < (WIDTH, HEIGHT))).all()
        ):
            raise ValueError
        features = np.frombuffer(b64decode(saved["orb"], validate=True), np.uint8).reshape(
            len(points), 32
        )
        result = _matches((points, features), _features(jpeg))
    except (KeyError, ValueError, TypeError, OverflowError, cv2.error):
        return {"state": "unknown", "reason": "背景参考或当前图像不可用，请重新核对"}
    if result is None:
        return {"state": "unknown", "reason": "匹配不足，请移开遮挡，核对光照、机位与焦距"}
    _, summary = result
    if summary["median_px"] >= 5 or summary["p90_px"] >= 10:
        return {**summary, "state": "moved", "reason": "固定背景明显偏移，请重新标定地面并核对镜头"}
    if summary["median_px"] > 3 or summary["p90_px"] > 6:
        return {**summary, "state": "unknown", "reason": "背景可能偏移，请复查机位"}
    return {**summary, "state": "stable"}


def _frame(root, name, stage, index):
    from .video import recorded_frame

    return recorded_frame(root / name / f"{stage}.mkv", index)[1]


def build_references(root, info):
    if info["simulated"]:
        return {}
    saved = {}
    for name in NAMES:
        try:
            end = info["streams"][name]["frames"] - 1
            sample = reference(_frame(root, name, "floor", 0), _frame(root, name, "floor", end))
            if sample:
                saved[name] = sample
        except (OSError, ValueError, cv2.error):
            # The metric floor solution is still valid. Require manual scene confirmation.
            continue
    return saved


def summarize(views):
    moved = [name for name, result in views.items() if result["state"] == "moved"]
    unknown = [name for name, result in views.items() if result["state"] == "unknown"]
    if moved:
        state = "moved"
        message = (
            "、".join(moved)
            + " 固定背景明显偏移，原外参可能失效。请重拍地面，焦距或裁切改变时也需重拍内参。"
        )
    elif unknown:
        state = "unknown"
        message = "、".join(unknown) + " 无法确认机位，请检查遮挡和支架位置，必要时重拍地面。"
    else:
        state = "stable"
        message = "背景未见明显位移"
    return {"state": state, "message": message, "views": views}


def check_recording(root, info, references):
    """Probe the recorded take, preserving the original even when calibration is suspect."""
    views = {}
    rank = {"stable": 0, "unknown": 1, "moved": 2}
    for name in NAMES:
        end = info["streams"][name]["frames"] - 1
        checks = []
        for index in sorted({0, end // 2, end}):
            try:
                result = compare(references.get(name), _frame(root, name, "motion", index))
            except (OSError, ValueError, cv2.error):
                result = {"state": "unknown", "reason": "无法读取背景检查帧"}
            checks.append({**result, "frame": index})
        views[name] = max(checks, key=lambda item: rank[item["state"]])
    return summarize(views)
