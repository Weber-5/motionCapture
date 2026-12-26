"""Explicit, hash-verified downloads. No data are sent to the model providers."""

from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from uuid import uuid4
from zipfile import ZipFile

import numpy as np

from .geometry import Camera
from .pose import MODEL_DIR

DEMO = Path(".local/demo")
POSE2SIM_REV = "87f252c81e4e97dd5a5433615bbc01cc3a52f74a"
SAMPLE = f"https://raw.githubusercontent.com/perfanalytics/pose2sim/{POSE2SIM_REV}/Pose2Sim/Demo_SinglePerson"
SAMPLE_SHA = {
    "calibration/Calib.qca.txt": "fd90e4bbae3278ef1dc0cdd42a34ee06bf88286f628a02c00a29407aa39e34c5",
    "videos/cam01.mp4": "cf4f2816c86bea4bfbea255333d8626ff32a3ecabdab8b0fb147cea9167fde3a",
    "videos/cam02.mp4": "94ff87cf978b8406e8aa36ab3c5362e72848994e87652f0dc7a33c315e8e0442",
    "videos/cam03.mp4": "b8b329f832f178f27ecb78d024d5026b96c6adb36c387bfe2c0af85eab8a11ca",
    "videos/cam04.mp4": "b5c0e7863fd70d008e7178d3c556b045b0ea5f78fcd61ca548a0b2e807e641f7",
}
MODELS = {
    "det.onnx": (
        "rtmposev1/onnx_sdk/yolox_tiny_8xb8-300e_humanart-6f3252f9.zip",
        "36e09ca555916253fa1b5d51bec01e48e98e1f0af966c51ce3e844d8c8fc4cfc",
        "ceb11c07298f95c50d7c5abeb906d03340c85f23aa79e3e66966e7fb6c307250",
    ),
    "pose.onnx": (
        "rtmw/onnx_sdk/rtmw-dw-x-l_simcc-cocktail14_270e-384x288_20231122.zip",
        "a87e1af41a0a067776dba7d46e1c21c8f6e9f18e247e0e606718dd1f31e96ffd",
        "bd033156e5104c4f5d2edfe0453e02661e30a2f3da453ec93c8764d561b83054",
    ),
}
ANATOMY_SHA = "2fba1d2175ab9fb5d8bfd679b65f52f7e8d1a314f5c69c78661b075ab1b2a238"
ANATOMY_URL = (
    "https://huggingface.co/qtpose/synthpose-base-52-onnx/resolve/"
    "0f2f66f49c32dc01df40e41d1e0374a5039a4dd5/synthpose_base_52.onnx"
)


class MissingAsset(ValueError):
    """Preserve CLI recovery commands for scripts while giving Studio a short message."""

    def __init__(self, label, command):
        self.hint = f"{label}缺失或校验失败，请在「环境与模型」中重新准备。"
        super().__init__(f"{self.hint}也可运行 python -m motioncapture fetch{command}")


def _verify(path, expected):
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Hash mismatch for {path}")


def checked_models(anatomy=False):
    """Fail before creating any inference session if a pinned model is absent or changed."""
    labels = {"det.onnx": "YOLOX-tiny", "pose.onnx": "RTMW-L", "synthpose.onnx": "SynthPose-B"}
    expected = {k: v[2] for k, v in MODELS.items()}
    if anatomy:
        expected["synthpose.onnx"] = ANATOMY_SHA
    for file, sha in expected.items():
        try:
            _verify(MODEL_DIR / file, sha)
        except (OSError, ValueError) as exc:
            extra = " --anatomy" if anatomy else ""
            label = "解剖模型" if file == "synthpose.onnx" else "基础模型"
            raise MissingAsset(label, extra) from exc
    return {labels[k]: {"filename": k, "sha256": v} for k, v in expected.items()}


def checked_demo():
    for file, digest in SAMPLE_SHA.items():
        try:
            _verify(DEMO / file, digest)
        except (OSError, ValueError) as exc:
            raise MissingAsset("公开样例", " --demo") from exc


def transfer(source, stream, progress=None, *, limit=1024**3):
    copied = 0
    while block := source.read(1024**2):
        copied += len(block)
        if copied > limit:
            raise ValueError("下载内容超过预期大小")
        stream.write(block)
        if progress:
            progress(copied)


def install_verified(source, dest):
    """Publish only after validation, preserving any invalid prior copy for inspection."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if dest.exists():
        backup = dest.with_name(dest.name + ".invalid-" + uuid4().hex[:12])
        dest.rename(backup)
    try:
        source.rename(dest)
    except OSError:
        if backup is not None and not dest.exists():
            backup.rename(dest)
        raise


def _fetch(url, dest, digest, *, model_hash=None, progress=None, repair=False):
    if dest.exists():
        try:
            _verify(dest, model_hash or digest)
            return
        except ValueError:
            if not repair:
                raise
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"Fetching {dest} ...", flush=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        file = Path(tmp) / "download"
        with urlopen(url, timeout=120) as response, file.open("wb") as stream:
            transfer(response, stream, progress)
        _verify(file, digest)
        if model_hash is not None:
            with ZipFile(file) as archive:
                (member,) = [name for name in archive.namelist() if name.endswith(".onnx")]
                file = Path(tmp) / "verified.onnx"
                with archive.open(member) as source, file.open("wb") as target:
                    transfer(source, target, progress)
            _verify(file, model_hash)
        install_verified(file, dest)


def fetch(include_demo=False, anatomy=False):
    for filename, (path, digest, model_hash) in MODELS.items():
        _fetch(
            f"https://download.openmmlab.com/mmpose/v1/projects/{path}",
            MODEL_DIR / filename,
            digest,
            model_hash=model_hash,
        )
    if anatomy:
        # Independently published ONNX conversion of Stanford MIMI's ViTPose-Base.
        _fetch(
            ANATOMY_URL,
            MODEL_DIR / "synthpose.onnx",
            ANATOMY_SHA,
        )
    if include_demo:
        for file, digest in SAMPLE_SHA.items():
            _fetch(f"{SAMPLE}/{file}", DEMO / file, digest)


def demo_cameras():
    """Only for the pinned Pose2Sim sample. It uses the Qualisys QCA coordinate convention."""
    from xml.etree import ElementTree

    path = DEMO / "calibration/Calib.qca.txt"
    _verify(path, SAMPLE_SHA["calibration/Calib.qca.txt"])
    cams = []
    for element in ElementTree.parse(path).findall("cameras/camera"):
        name = element.attrib["serial"]
        tr = element.find("transform").attrib
        center = np.array([float(tr[k]) for k in "xyz"]) / 1000
        axes = np.array([[float(tr[f"r{i}{j}"]) for j in (1, 2, 3)] for i in (1, 2, 3)])
        rotation = np.diag([1, -1, -1]) @ axes
        intr = element.find("intrinsic").attrib
        fx, fy, cx, cy = [
            float(intr[k]) / 64
            for k in ("focalLengthU", "focalLengthV", "centerPointU", "centerPointV")
        ]
        dist = [
            float(intr[k]) / 64
            for k in (
                "radialDistortion1",
                "radialDistortion2",
                "tangentalDistortion1",
                "tangentalDistortion2",
            )
        ]
        # The first two files decode at 1080 px despite 1088 px QCA bounds.
        # Keep the native pixel intrinsics as the reference importer does.
        width = 1080 if name in ("cam01", "cam02") else 1088
        cams.append(
            Camera(
                name,
                (width, 1920),
                [[fx, 0, cx], [0, fy, cy], [0, 0, 1]],
                dist,
                rotation,
                -rotation @ center,
            )
        )
    return cams
