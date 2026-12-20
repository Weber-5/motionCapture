"""Validated, offline solve shared by the operator and command line."""

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np

from .analysis import METHODS, event_clocks, initialize, motion_quality, reconstruct
from .assets import DEMO, POSE2SIM_REV, checked_demo, checked_models, demo_cameras
from .calibration import load_motion_rig, recording
from .geometry import MAX_ERROR_PX, MIN_ANGLE_DEG, MIN_SCORE
from .layout import NAMES
from .review import write_review
from .storage import capture_id
from .sync import (
    correct_events,
    host_timing,
    motion_timing,
    parse_events,
    review_host,
    review_led,
    usb_timing,
)
from .video import infer_track

METRICS = "metrics.json"


class Cancelled(RuntimeError):
    pass


@dataclass
class Inputs:
    cameras: list
    paths: list
    clocks: np.ndarray
    source: str
    calibration: str
    trial: str
    review: dict | None = None
    info: dict | None = None


def public_inputs():
    checked_demo()
    cameras = demo_cameras()
    paths = [DEMO / "videos" / (camera.name + ".mp4") for camera in cameras]
    return Inputs(
        cameras, paths, np.array([(1, 0)] * len(cameras)), "Pose2Sim", POSE2SIM_REV, "Pose2Sim"
    )


def legacy_clocks(cameras, events):
    if events is None:
        return np.array([(1.0, 0.0)] * len(cameras))
    parsed = parse_events(events)
    if set(parsed) != {c.name for c in cameras} or any(len(pair) != 2 for pair in parsed.values()):
        raise ValueError("Supply both events for each camera in the rig")
    return event_clocks([parsed[c.name] for c in cameras])


def local_inputs(
    folder,
    rig,
    *,
    events=None,
    synced=False,
    led=False,
    host_time=False,
    review=None,
    expected=None,
):
    """Verify recordings, timing and calibration before allocating CUDA resources."""
    folder, rig = Path(folder), Path(rig)
    cameras, info = load_motion_rig(rig, folder)
    digest = sha256(rig.read_bytes()).hexdigest()
    if info is None:
        if led or host_time or review or (not events and not synced):
            raise ValueError("Use --events or --synced for a non-USB import")
        paths = [recording(folder / c.name, "motion") for c in cameras]
        clocks = legacy_clocks(cameras, events)
        record = {
            "method": "synced" if synced else "manual",
            "events_s": parse_events(events) if events else None,
        }
        return Inputs(cameras, paths, clocks, "import", digest, "本地导入", record)
    if synced or not (events or led or review or host_time):
        raise ValueError("USB recordings require --host-time, --led or --events, never --synced")
    if expected is not None and info != expected:
        raise ValueError("片段已更改，请重新载入并复核时间轴。")
    if review is None:
        review = (
            review_host(folder, info)
            if host_time or (events and not info.get("led_rois"))
            else review_led(folder, info)
        )
    if events:
        review = correct_events(review, info, parse_events(events))
    if not review.get("timing"):
        method = "Host" if review.get("method") == "host" else "LED"
        raise ValueError(
            f"{method} sync failed: {review['automatic']['errors']}. 请检查时间戳或逐帧指定事件。"
        )
    timing = (
        host_timing(folder, info)
        if review.get("method") == "host"
        else usb_timing(info, review["timing"]["events_s"])
    )
    if timing != review["timing"]:
        raise ValueError("对时参数与录像时间戳或所选事件不一致，请重新复核。")
    paths = [folder / n / "motion.mkv" for n in NAMES]
    return Inputs(
        cameras,
        paths,
        np.asarray(timing["clocks"]),
        "simulated" if info["simulated"] else "usb",
        digest,
        info.get("trial") or "动作",
        review,
        info,
    )


def _network(device, flip, anatomy):
    from .pose import WholeBody

    if device not in ("cpu", "cuda"):
        raise ValueError("请选择 CUDA 或 CPU 推理")
    try:
        return WholeBody(device=device, flip=flip, anatomy=anatomy)
    except Exception as exc:
        if device == "cuda":
            raise RuntimeError(
                f"CUDA 初始化失败。请检查驱动、显存与 cuDNN，或明确改选 CPU 后重试。 {exc}"
            ) from exc
        raise RuntimeError(f"CPU 推理初始化失败，请检查 ONNX Runtime。{exc}") from exc


def process(
    inputs,
    destination,
    *,
    device="cuda",
    flip=False,
    anatomy=False,
    reconstruction="joint",
    motion_sync=False,
    refine_frames=0,
    compare_views=False,
    progress=None,
    cancelled=None,
    started=None,
):
    """Publish all deliverables together. Never mutate inputs or a prior result."""
    start_processing = perf_counter()
    if started is None:
        started = start_processing
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(f"Choose a new output folder. {destination} already exists.")
    cameras = inputs.cameras
    demo = inputs.source == "Pose2Sim"
    if refine_frames < 0 or (refine_frames and len(cameras) < 3):
        raise ValueError("Use a nonnegative prefix length, and 3+ cameras for refinement")
    if reconstruction not in METHODS:
        raise ValueError("请选择有效的三维重建方式")

    def check():
        if cancelled and cancelled():
            raise Cancelled("已取消解析，原片和旧结果保持不变。")

    def notify(message):
        check()
        if progress:
            progress(message)

    notify("正在校验本地模型")
    models = checked_models(anatomy)
    notify(f"正在初始化 {device.upper()} 推理")
    net = _network(device, flip, anatomy)
    notify(f"{net.provider} | {' + '.join(models)} | flip={flip}")
    start = perf_counter()
    tracks = []
    for camera, path in zip(cameras, inputs.paths):

        def update(count, name=camera.name):
            check()
            if count <= 4 or count % 24 == 0:
                notify(f"{net.provider} · {name} · {count} 帧")

        try:
            track = infer_track(camera, path, net, progress=update)
        except Cancelled:
            raise
        except Exception as exc:
            extra = " 检查显存或改用 CPU 重试。" if device == "cuda" else ""
            raise RuntimeError(f"{camera.name} 解码或推理失败。{exc}{extra}") from exc
        if (
            inputs.source == "import"
            and inputs.review.get("events_s")
            and inputs.review["events_s"][camera.name][-1] > track.time[-1] + 1e-8
        ):
            raise ValueError(f"Second event outside {camera.name}")
        tracks.append(track)
        notify(f"{camera.name}  {len(track.time)} frames")
    t1 = perf_counter()
    review = inputs.review
    clocks = inputs.clocks
    if motion_sync and inputs.info and review and review["method"] == "host":
        notify("正在按人体动作复核机位时差")
        review = motion_timing(tracks, review, inputs.info, check)
        clocks = np.asarray(review["timing"]["clocks"])
    aligned_at = perf_counter()
    notify(
        "正在进行多视角重建、骨长与时间连续性优化"
        if reconstruction == "joint"
        else "正在按相机时钟对齐并逐帧重建三维点"
    )
    capture = reconstruct(
        tracks, clocks, refine_frames=refine_frames, check=check, method=reconstruction
    )
    t2 = perf_counter()
    coverage = capture.coverage()
    main = coverage["main_12"]
    if not main["count_ge_2"]:
        raise ValueError("主要关节均缺测。请检查单人全身是否入镜、相机顺序、标定与对时。")
    quality = {"final": motion_quality(capture.time, capture.geometry)}
    if capture.frame_geometry is not None:
        quality["before_motion_fit"] = motion_quality(capture.time, capture.frame_geometry)
    setup = None
    if inputs.info:
        # The no-light guide starts at record time, even after a manual correction.
        timing = inputs.review["timing"]
        guide_start = 0.0
        if inputs.info.get("led_rois"):
            if inputs.review["method"] == "host":
                edges = inputs.review["automatic"]["edges"].get("cam01")
                if edges:
                    guide_start = edges[0]["midpoint_s"]
            else:
                guide_start = timing["events_s"]["cam01"][0]
        setup = initialize(capture, guide_start)
    import onnxruntime as ort

    metrics = {
        "schema": 2,
        "source": inputs.source,
        "trial": inputs.trial,
        "capture_id": capture_id(inputs.info) if inputs.info else None,
        "provider": net.provider,
        "onnxruntime": ort.__version__,
        "models": models,
        "flip": flip,
        "anatomy": anatomy,
        "calibration": inputs.calibration,
        "placement": inputs.info.get("placement") if inputs.info else None,
        "input_frames": {tr.camera.name: len(tr.time) for tr in tracks},
        "input_check_s": round(start_processing - started, 3),
        "model_setup_s": round(start - start_processing, 3),
        "clocks": {c.name: row.tolist() for c, row in zip(cameras, clocks)},
        "timing_method": review["method"] if review else "public",
        "timing_warning": review["timing"].get("warning") if inputs.info else None,
        "motion_sync": review.get("motion_sync") if review else None,
        "motion_sync_s": round(aligned_at - t1, 3),
        "readout_ms": {tr.camera.name: tr.readout_ms for tr in tracks},
        "frames": len(capture.time),
        "duration_s": float(np.ptp(capture.time)),
        "time_origin_s": float(capture.time[0]),
        "decode_and_inference_s": round(t1 - start, 3),
        "geometry_s": round(t2 - aligned_at, 3),
        "reconstruction": {**capture.optimization, "quality": quality},
        "coverage": coverage,
        "rotation_refinement": capture.validation,
        "initialization": setup,
        "thresholds": {
            "score": MIN_SCORE,
            "max_residual_px": MAX_ERROR_PX,
            "min_ray_angle_deg": MIN_ANGLE_DEG,
        },
    }
    if compare_views:
        metrics["comparison"] = capture.compare_views()
    notify("正在写入 NPZ、CSV 和离线回放")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix=".working-") as staging:
        folder = Path(staging) / "export"
        capture.save(folder, check=check)
        if review:
            (folder / "timing.json").write_text(
                json.dumps(review, ensure_ascii=False, allow_nan=False, indent=2),
                encoding="utf-8",
            )
        write_review(
            capture,
            folder / "review.html",
            demo=demo,
            simulated=inputs.source == "simulated",
            trial=inputs.trial,
            timing_warning=metrics["timing_warning"],
            check=check,
        )
        metrics["total_s"] = round(perf_counter() - started, 3)
        (folder / METRICS).write_text(
            json.dumps(metrics, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8"
        )
        check()
        if destination.exists():
            raise FileExistsError(destination)
        folder.rename(destination)
    return metrics
