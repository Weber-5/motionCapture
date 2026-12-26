"""Shared component inventory, explicit downloads, verified offline import and inference probes."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import av
import cv2
import numpy as np

from . import __version__, assets, cuda_runtime, devices
from .pose import WholeBody
from .storage import _absolute
from .workflow import Cancelled


def _assets(group):
    if group == "basic":
        for filename, (path, archive, digest) in assets.MODELS.items():
            url = f"https://download.openmmlab.com/mmpose/v1/projects/{path}"
            yield assets.MODEL_DIR / filename, url, archive, digest
    elif group == "anatomy":
        yield assets.MODEL_DIR / "synthpose.onnx", assets.ANATOMY_URL, assets.ANATOMY_SHA, None
    elif group == "demo":
        for name, digest in assets.SAMPLE_SHA.items():
            yield assets.DEMO / name, f"{assets.SAMPLE}/{name}", digest, None
    else:
        raise ValueError("未知组件")


def _inspect(group, verify):
    missing = False
    for file, _, digest, unpacked in _assets(group):
        if not file.is_file():
            missing = True
        elif verify:
            try:
                assets._verify(file, unpacked or digest)
            except (OSError, ValueError):
                return "invalid"
    if missing:
        return "missing"
    return "verified" if verify else "present"


def inventory(*, verify=False):
    try:
        import onnxruntime as ort

        providers = ort.get_available_providers()
        ort_version = ort.__version__
    except (OSError, ImportError, RuntimeError):
        providers, ort_version = [], None
    desktop = bool(getattr(sys, "frozen", False))
    gpu = "CUDAExecutionProvider" in providers
    driver, adapter = cuda_runtime.hardware()
    toolkits = cuda_runtime.toolkits()
    managed = gpu and desktop
    source = "python" if gpu and not desktop else None
    modules = {group: _inspect(group, verify) for group in ("basic", "anatomy", "demo")}
    if managed:
        if cuda_runtime.valid_runtime(hashes=verify):
            source = "managed"
        elif cuda_runtime.system_runtime(toolkits):
            source = "system"
        modules["gpu"] = (
            ("verified" if verify else "present")
            if source
            else ("invalid" if cuda_runtime.RUNTIME.exists() else "missing")
        )
    codecs = all(name in av.codecs_available for name in ("mjpeg", "h264", "hevc"))
    return {
        "version": __version__,
        "desktop": desktop,
        "python": sys.version.split()[0],
        "opencv": cv2.__version__,
        "pyav": av.__version__,
        "ffmpeg": av._core.ffmpeg_version_info,
        "onnxruntime": ort_version,
        "native": devices.EXE.is_file(),
        "codecs": codecs,
        "cpu": "CPUExecutionProvider" in providers,
        "cuda_build": gpu,
        "adapter": adapter,
        "toolkit": next(iter(toolkits.values()), None),
        "gpu_source": source,
        "driver": driver,
        "cuda": bool(driver and driver >= 12000 and source),
        "modules": modules,
        "cache": str(assets.MODEL_DIR.parent.resolve()),
        "probe": None,
    }


def probe(device, anatomy, progress):
    """Execute each selected graph once on generated input. No video or download needed."""
    progress("正在校验模型")
    assets.checked_models(anatomy)
    progress(f"正在创建 {device.upper()} 推理会话")
    engine = WholeBody(device, anatomy=anatomy)
    sessions = [
        ("YOLOX-tiny", engine.detector, (1, 3, 416, 416)),
        ("RTMW-L", engine.pose, (1, 3, 384, 288)),
    ]
    if anatomy:
        sessions.append(("SynthPose-B", engine.anatomy, (1, 3, 256, 192)))
    for name, session, shape in sessions:
        progress(f"运行 {name} 测试输入")
        output = session.run(
            None, {session.get_inputs()[0].name: np.zeros(shape, dtype=np.float32)}
        )
        if not output or not all(item.size and np.isfinite(item).all() for item in output):
            raise ValueError(f"{name} 测试输出无效")
    return {"provider": engine.provider, "models": [s[0] for s in sessions]}


def _import(directory, dest, expected, progress):
    relative = dest.relative_to(assets.MODEL_DIR.parent)
    candidates = (directory / relative, directory / Path(*relative.parts[1:]))
    source = next((p for p in candidates if p.is_file()), None)
    if source is None:
        raise ValueError(f"在选择的目录中找不到 {relative}")
    if source.resolve() == dest.resolve():
        assets._verify(dest, expected)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        candidate = Path(tmp) / "copy"
        with source.open("rb") as src, candidate.open("xb") as stream:
            assets.transfer(src, stream, progress)
        assets._verify(candidate, expected)
        assets.install_verified(candidate, dest)


def prepare(group, directory, progress):
    folder = _absolute(directory) if directory is not None else None
    if folder is not None and not folder.is_dir():
        raise ValueError("请选择存放离线组件的文件夹")
    if group == "gpu":
        cuda_runtime.prepare_gpu(folder, progress)
        return
    for dest, url, digest, model in _assets(group):
        progress(f"核对 {dest.name}")

        def update(size, name=dest.name):
            progress(f"正在准备 {name} · {size / 1024**2:.1f} MiB")

        if folder is not None:
            _import(folder, dest, model or digest, update)
        else:
            assets._fetch(url, dest, digest, model_hash=model, progress=update, repair=True)
        progress(f"已校验 {dest.name}")


def import_bundle(directory, modules, progress):
    """Import complete groups from one selected offline kit without any online fallback."""
    folder = _absolute(directory)
    if not folder.is_dir():
        raise ValueError("请选择离线包文件夹。")
    matched = []
    for group in modules:
        if group == "gpu":
            files = [folder / pkg["filename"] for pkg in cuda_runtime.PACKAGES]
            found = all(file.is_file() for file in files)
        else:
            paths = [dest.relative_to(assets.MODEL_DIR.parent) for dest, *_ in _assets(group)]
            found = all(
                (folder / path).is_file() or (folder / Path(*path.parts[1:])).is_file()
                for path in paths
            )
        if found:
            matched.append(group)
    if not matched:
        raise ValueError("未找到完整组件，请选择包含模型、样例或运行库的目录。")
    for group in matched:
        if modules[group] != "verified":
            prepare(group, str(folder), progress)
    return matched


def manage(operation, group, directory, device, anatomy, progress):
    imported = []
    if operation == "prepare" and group == "bundle":
        imported = import_bundle(directory, inventory(verify=True)["modules"], progress)
    elif operation == "prepare":
        prepare(group, directory, progress)
    elif operation != "verify":
        raise ValueError("请选择下载、导入或自检")
    progress("正在检查本地文件")
    report = inventory(verify=True)
    if imported:
        report["imported"] = imported
    if operation == "verify":
        if report["modules"]["basic"] != "verified":
            report["probe"] = {"error": "请先安装基础模型。"}
        elif anatomy and report["modules"]["anatomy"] != "verified":
            report["probe"] = {"error": "请安装解剖模型，或选用 133 点。"}
        elif device == "cuda" and not report["cuda"]:
            if not report["cuda_build"]:
                reason = "启用 CUDA 需要 NVIDIA 版。"
            elif (report["driver"] or 0) < 12000:
                reason = "请检查显卡和 NVIDIA 驱动，需支持 CUDA 12。"
            else:
                reason = "请安装或修复 NVIDIA 运行库。"
            report["probe"] = {"error": reason}
        else:
            try:
                report["probe"] = probe(device, anatomy, progress)
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - ORT providers raise custom exception types
                reason = (
                    "CUDA 自检失败，检查驱动和运行库，或改用 CPU。"
                    if device == "cuda"
                    else "CPU 自检失败，请检查模型和运行环境。"
                )
                report["probe"] = {"error": reason, "detail": str(exc)[:600]}
        report["probe"].update(device=device, anatomy=anatomy)
    return report
