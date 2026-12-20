"""Optional, versioned Windows CUDA components obtained directly from NVIDIA's wheels."""

import ctypes
import json
import os
import shutil
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from .assets import install_verified, transfer
from .recording import RESERVE

PACKAGES = json.loads(Path(__file__).with_name("cuda-windows.json").read_text("utf-8"))
RUNTIME = Path(".local/runtimes/cuda-12.6-cudnn-9.5.1")


def driver():
    if os.name != "nt":
        return None
    try:
        cuda = ctypes.WinDLL("nvcuda.dll", winmode=0x800)  # system32, never the current directory
        version, count = ctypes.c_int(), ctypes.c_int()
        if (
            cuda.cuDriverGetVersion(ctypes.byref(version))
            or cuda.cuInit(0)
            or cuda.cuDeviceGetCount(ctypes.byref(count))
            or count.value < 1
        ):
            return None
        return version.value
    except (OSError, AttributeError):
        return None


def _files():
    for pkg in PACKAGES:
        for member, record in pkg["files"].items():
            filename = Path(member).name
            if filename.lower().endswith(".txt"):
                filename = pkg["name"] + "-LICENSE.txt"
            yield pkg, member, record, filename


def _verified(path, expected):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest() == expected


def valid_runtime(root=None, *, hashes=True):
    root = RUNTIME if root is None else Path(root)
    try:
        actual = {p.name for p in root.iterdir()}
        if actual != {name for *_, name in _files()}:
            return False
        for _, _, item, name in _files():
            path = root / name
            if path.resolve() != root.resolve() / name or path.stat().st_size != item["bytes"]:
                return False
            if hashes and not _verified(path, item["sha256"]):
                return False
        return True
    except (OSError, ValueError):
        return False


def checked_directory():
    if not valid_runtime():
        raise ValueError("CUDA 组件不完整或校验失败。请在设置中下载或离线导入 GPU 组件。")
    return RUNTIME.resolve()


def prepare_gpu(folder, progress):
    if valid_runtime():
        return
    RUNTIME.parent.mkdir(parents=True, exist_ok=True)
    needed = sum(info["bytes"] for _, _, info, _ in _files())
    if folder is None:
        needed += max(p["size"] for p in PACKAGES)
    if shutil.disk_usage(RUNTIME.parent).free < needed + RESERVE:
        raise ValueError("GPU 组件空间不足，请在应用数据盘预留至少 3 GB")
    with TemporaryDirectory(dir=RUNTIME.parent, prefix=".pending-gpu-") as tmp:
        pending = Path(tmp) / "runtime"
        pending.mkdir()
        for i, pkg in enumerate(PACKAGES, 1):
            label = f"{i}/{len(PACKAGES)} · {pkg['name']}"
            progress(f"核对 {label}")
            if folder is None:
                wheel = Path(tmp) / pkg["filename"]
                with urlopen(pkg["url"], timeout=120) as response, wheel.open("xb") as dest:
                    transfer(
                        response,
                        dest,
                        lambda n, title=label, size=pkg["size"]: progress(
                            f"{title} · {n / size:.0%}"
                        ),
                        limit=pkg["size"],
                    )
            else:
                wheel = folder / pkg["filename"]
            if (
                not wheel.is_file()
                or wheel.stat().st_size != pkg["size"]
                or not _verified(wheel, pkg["sha256"])
            ):
                raise ValueError(f"缺少或校验失败，请检查 {pkg['filename']}")
            with ZipFile(wheel) as package:
                for current, member, meta, name in _files():
                    if current is not pkg:
                        continue
                    with package.open(member) as source, (pending / name).open("xb") as output:
                        transfer(
                            source,
                            output,
                            lambda _, title=label: progress(f"解包 {title}"),
                            limit=meta["bytes"],
                        )
            if folder is None:
                wheel.unlink()
        progress("正在复核 CUDA 组件，请稍候")
        if not valid_runtime(pending):
            raise ValueError("解包后的 CUDA 组件与清单不符，请重新准备")
        progress("正在保存 CUDA 组件")
        install_verified(pending, RUNTIME)
