"""Align unslaved cameras by a local light. Preserve automatic evidence and manual choices."""

from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

import cv2
import numpy as np

from .analysis import event_clocks
from .layout import NAMES, SIZE
from .motion_sync import refine_motion_clocks
from .recording import NS, precise_times, timestamps
from .video import frames


def led_signal(image, center):
    """Contrast of a compact LED against its surroundings, insensitive to room flicker."""
    x, y = map(int, center)
    h, w = image.shape[:2]
    if not (0 <= x < w and 0 <= y < h):
        raise ValueError("LED centre must lie in the image")
    tile = image[max(0, y - 36) : y + 37, max(0, x - 36) : x + 37]
    gray = cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY) if tile.ndim == 3 else tile
    u, v = min(x, 36), min(y, 36)
    core = gray[max(0, v - 12) : v + 13, max(0, u - 12) : u + 13].ravel()
    return float(np.partition(core, -25)[-25:].mean() - np.median(gray))


def flash_edges(times, signal):
    times = np.asarray(times, dtype=float)
    signal = np.asarray(signal, dtype=float)
    if (
        times.ndim != 1
        or len(times) < 12
        or times.shape != signal.shape
        or not np.isfinite(signal).all()
        or not np.isfinite(times).all()
        or np.any(np.diff(times) <= 0)
    ):
        raise ValueError("Need an increasing timestamp for each LED observation")
    interval = float(np.median(np.diff(times)))
    base = np.median(signal)
    high = np.median(np.partition(signal, -6)[-6:])
    noise = np.median(np.abs(signal - base))
    if high - base < max(30, 6 * noise):
        raise ValueError("Weak LED signal. 请检查遮挡，选择相对背景清晰的灯点。")
    lit = signal >= (base + high) / 2
    transitions = np.flatnonzero(np.diff(lit, prepend=False, append=False))
    edges = []
    for first, end in transitions.reshape(-1, 2):
        if first == 0 or end == len(times):
            raise ValueError("Incomplete LED pulse. 首尾均需留出熄灯画面。")
        if end - first < 3:
            continue
        if (np.diff(times[first - 1 : end + 1]) > 1.6 * interval).any():
            raise ValueError("Dropped frames at an LED pulse. 边界缺帧，请重录或手工指定事件。")
        duration = times[end] - times[first]
        if not 0.12 <= duration <= 0.85:
            raise ValueError("Expected a short LED pulse of about 0.3 s")
        before, after = map(float, times[first - 1 : first + 1])
        edges.append(
            {
                "before_frame": int(first - 1),
                "after_frame": int(first),
                "before_s": before,
                "after_s": after,
                "midpoint_s": (before + after) / 2,
            }
        )
    return edges


def _events(edges):
    if len(edges) not in (2, 3):
        raise ValueError(f"Expected two LED flashes and an optional check flash, got {len(edges)}")
    return [e["midpoint_s"] for e in edges]


def detect_flashes(times, signal):
    return _events(flash_edges(times, signal))


class CheckFailed(ValueError):
    def __init__(self, report):
        super().__init__("Middle LED check failed. 中间闪灯残差超过两帧，请复核或重录。")
        self.report = report


def synchronize(events, *, fps=30):
    """Only endpoints fit the clock. An optional middle pulse independently checks drift."""
    if len(events) < 2 or {len(v) for v in events.values()} not in ({2}, {3}):
        raise ValueError("All cameras need the same two or three LED flashes")
    names = sorted(events, key=lambda n: (n != "cam01", n))
    values = np.asarray([events[n] for n in names], dtype=float)
    if not np.isfinite(values).all() or (values < 0).any() or (np.diff(values, axis=1) <= 0).any():
        raise ValueError("Flash times must be finite and increase")
    spans = values[:, -1] - values[:, 0]
    if np.min(np.diff(values, axis=1)) < 2.0 - 1e-8:
        raise ValueError("Separate LED flashes by at least two seconds")
    clocks = event_clocks(values[:, [0, -1]])
    if np.any(np.abs(spans - spans[0]) > 2 / fps + spans[0] * 0.005):
        raise ValueError("LED intervals disagree across cameras. 请核对漏闪和首尾选择。")
    residual = None
    if values.shape[1] == 3:
        check = (values[:, 1] - clocks[:, 1]) / clocks[:, 0] - values[0, 1]
        residual = (1000 * check).round(3).tolist()
    report = {
        "reference": names[0],
        "camera_order": names,
        "events_s": dict(zip(names, values.tolist())),
        "clocks": clocks.tolist(),
        "mapping": {
            n: {"a": float(a), "b_s": float(b), "drift_ppm": round(float((a - 1) * 1e6), 3)}
            for n, (a, b) in zip(names, clocks)
        },
        "check_residual_ms": residual,
        "frame_ms": round(1000 / fps, 4),
    }
    if residual is not None and np.max(np.abs(check)) > 2 / fps + 1e-8:
        raise CheckFailed(report)
    return report


def _scan(path, roi):
    times, light = [], []
    for t, frame in frames(path):
        times.append(t)
        light.append(led_signal(frame, roi))
    return flash_edges(times, light)


def _all_edges(paths, rois):
    errors, edges = {}, {}
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="led") as pool:
        jobs = {
            name: pool.submit(_scan, path, rois[name])
            for name, path in paths.items()
            if name in rois
        }
        for name in paths:
            if name not in jobs:
                errors[name] = "请标记 LED 或逐帧指定同一事件"
                continue
            try:
                edges[name] = jobs[name].result()
                _events(edges[name])
            except ValueError as exc:
                errors[name] = str(exc)
    return edges, errors


def scan_led(paths, rois):
    if set(paths) != set(rois):
        raise ValueError("Mark the same LED in each view or provide --events")
    edges, errors = _all_edges(paths, rois)
    if errors:
        raise ValueError(" / ".join(f"{n}: {e}" for n, e in errors.items()))
    timing = synchronize({n: _events(v) for n, v in edges.items()})
    return {**timing, "edges": edges}


def usb_timing(info, events):
    if not isinstance(events, dict) or set(events) != set(NAMES):
        raise ValueError("四个机位都需要指定同一组事件")
    for name, times in events.items():
        if len(times) not in (2, 3) or any(
            type(t) not in (int, float) or not 0 <= t <= info["streams"][name]["duration_s"] + 1e-8
            for t in times
        ):
            raise ValueError(f"{name}: event outside the recording or wrong count")
    fps = float(Fraction(*info["modes"]["cam01"]["rate"]))
    timing = synchronize(events, fps=fps)
    return _with_overlap(info, timing, fps)


def _with_overlap(info, timing, fps):
    lower = max(-v["b_s"] / v["a"] for v in timing["mapping"].values())
    upper = min(
        (info["streams"][n]["duration_s"] - v["b_s"]) / v["a"] for n, v in timing["mapping"].items()
    )
    if upper - lower < 1 / fps:
        raise ValueError("No usable clock overlap")
    return {**timing, "overlap_s": [lower, upper]}


def host_timing(root, info):
    """Approximate a shared timeline using measured arrival times, never frame indices."""
    origins = []
    rates = []
    epoch = info["streams"][NAMES[0]]["host_start_ns"]
    for name in NAMES:
        ns = timestamps(root / name / "motion.mkv")
        src = (ns[:, 0] - ns[0, 0]) / NS
        host = (ns[:, 1] - epoch) / NS
        # A robust offset absorbs typical scheduling jitter. Only estimate
        # relative clock rate on long takes with enough temporal separation.
        rate = 1.0
        if src[-1] >= 30:
            k = max(1, len(src) // 4)
            rate = float(np.median((host[-k:] - host[:k]) / (src[-k:] - src[:k])))
            if not 0.98 <= rate <= 1.02:
                raise ValueError(f"{name} 收帧时间异常，请手动对时。")
        rates.append(rate)
        origins.append(float(np.median(host - rate * src)))
    clocks = [[rates[0] / rate, (origins[0] - start) / rate] for start, rate in zip(origins, rates)]
    fps = float(Fraction(*info["modes"][NAMES[0]]["rate"]))
    timing = {
        "reference": NAMES[0],
        "camera_order": list(NAMES),
        "clocks": clocks,
        "mapping": {
            n: {"a": a, "b_s": b, "drift_ppm": round((a - 1) * 1e6, 3)}
            for n, (a, b) in zip(NAMES, clocks)
        },
        "events_s": {},
        "check_residual_ms": None,
        "frame_ms": round(1000 / fps, 4),
        "warning": "电脑收帧时间粗对齐，未经闪光验证。手机传输延迟可能导致动作错位。",
    }
    return _with_overlap(info, timing, fps)


def review_host(root, info, previous=None):
    review = {
        "units": "s since first source frame",
        "method": "host",
        "timing": None,
        "automatic": {"edges": {}, "errors": {}, "timing": None},
        "manual": None,
    }
    if previous:
        review["automatic"] = previous["automatic"]
    try:
        review["timing"] = host_timing(root, info)
    except ValueError as exc:
        review["automatic"] = {**review["automatic"], "errors": {"sync": str(exc)}}
    return review


def review_take(root, info):
    return review_led(root, info) if info.get("led_rois") else review_host(root, info)


def motion_timing(tracks, review, info, check=None):
    """Add solve-specific evidence without changing the reviewed host clocks."""
    if review["method"] != "host" or not review.get("timing"):
        raise ValueError("动作校正仅适用于已核验的电脑时间")
    host = review["timing"]
    if [t.camera.name for t in tracks] != host["camera_order"]:
        raise ValueError("动作校正的机位次序与时间戳不一致")
    clocks, evidence = refine_motion_clocks(tracks, host["clocks"], check)
    report = {**review, "motion_sync": evidence}
    if evidence["applied"]:
        updated = {
            **host,
            "warning": "按人体动作修正电脑时间，未经独立闪光验证。无线延迟变化仍可能导致错位。",
            "clocks": clocks.tolist(),
            "mapping": {
                n: {**host["mapping"][n], "b_s": float(row[1])}
                for n, row in zip(host["camera_order"], clocks)
            },
        }
        report.update(
            method="motion",
            host_timing=host,
            timing=_with_overlap(info, updated, 1000 / host["frame_ms"]),
        )
    return report


def review_led(root, info):
    """A failed scan still leaves diagnostic edges. A missing timing never implies identity."""
    paths = {n: root / n / "motion.mkv" for n in NAMES}
    rois = info.get("led_rois") or {}
    edges, errors = _all_edges(paths, rois)
    automatic = {"edges": edges, "errors": errors, "timing": None}
    if not errors:
        try:
            automatic["timing"] = usb_timing(info, {n: _events(v) for n, v in edges.items()})
        except ValueError as exc:
            errors["sync"] = str(exc)
            if isinstance(exc, CheckFailed):
                automatic["rejected"] = exc.report
    return {
        "units": "s since first source frame",
        "automatic": automatic,
        "manual": None,
        "timing": automatic["timing"],
        "method": "led",
    }


def correct_events(review, info, events, *, indices=None):
    timing = usb_timing(info, events)
    manual = {"events_s": timing["events_s"], "frames": indices}
    return {**review, "method": "manual", "manual": manual, "timing": timing}


def correct_frames(root, info, review, indices):
    if not isinstance(indices, dict) or set(indices) != set(NAMES):
        raise ValueError("请逐路标出首尾事件，可选中间复核事件。")
    events = {}
    for n, choices in indices.items():
        times = precise_times(root / n / "motion.mkv")
        if (
            not isinstance(choices, list)
            or len(choices) not in (2, 3)
            or any(type(i) is not int or not 0 <= i < len(times) for i in choices)
        ):
            raise ValueError(f"{n}: 请在有效帧上标记同一事件。")
        events[n] = [float(times[i]) for i in choices]
    return correct_events(review, info, events, indices=indices)


def parse_events(entries):
    parsed = {}
    for pair in entries:
        key, stamps = pair.split("=", 1)
        if key in parsed:
            raise ValueError(f"Duplicate events for {key}")
        parsed[key] = list(map(float, stamps.split(",")))
    return parsed


def valid_pixel(point):
    return (
        isinstance(point, (list, tuple))
        and len(point) == 2
        and all(type(i) is int and 0 <= i < d for i, d in zip(point, SIZE))
    )
