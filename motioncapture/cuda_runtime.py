"""Optional, versioned Windows CUDA components obtained directly from NVIDIA's wheels."""

import ctypes
import json
import os
import re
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


def hardware():
    """Report a working CUDA driver and its first adapter, independent of the app edition."""
    if os.name != "nt":
        return None, None
    try:
        cuda = ctypes.WinDLL("nvcuda.dll", winmode=0x800)  # system32, never the current directory
        version, count = ctypes.c_int(), ctypes.c_int()
        if (
            cuda.cuDriverGetVersion(ctypes.byref(version))
            or cuda.cuInit(0)
            or cuda.cuDeviceGetCount(ctypes.byref(count))
            or count.value < 1
        ):
            return None, None
    except (OSError, AttributeError):
        return None, None
    name = ctypes.create_string_buffer(256)
    device = ctypes.c_int()
    try:
        if not cuda.cuDeviceGet(ctypes.byref(device), 0) and not cuda.cuDeviceGetName(
            name, len(name), device
        ):
            return version.value, name.value.decode("utf-8", errors="replace")
    except (OSError, AttributeError):
        pass
    return version.value, None


def _install_roots(variable, pattern):
    """Only inspect local, explicitly configured or standard NVIDIA install locations."""
    configured = os.environ.get(variable)
    if configured:
        path = Path(configured)
        if path.is_absolute() and not path.drive.startswith("\\"):
            yield path
    if os.name == "nt":
        base = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        yield from sorted(base.glob(pattern), reverse=True)


def toolkits():
    found = {}
    for path in _install_roots("CUDA_PATH", "NVIDIA GPU Computing Toolkit/CUDA/v*"):
        if not (path / "bin/nvcc.exe").is_file():
            continue
        try:
            raw = json.loads((path / "version.json").read_text("utf-8"))["cuda"]["version"]
        except (OSError, ValueError, KeyError, TypeError):
            raw = path.name.lstrip("v")
        match = re.fullmatch(r"([0-9]+\.[0-9]+)(?:\.[0-9]+)*", str(raw))
        if match:
            found[path / "bin"] = match[1]
    return found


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


def system_runtime(bins, *, hashes=True):
    """Allow a complete matching Toolkit/cuDNN install without relying on PATH."""
    cuda, cudnn = {}, {}
    for _, _, meta, name in _files():
        if name.endswith(".dll"):
            (cudnn if name.startswith("cudnn") else cuda)[name] = meta

    def matches(folder, manifest):
        try:
            return bool(manifest) and all(
                (folder / name).is_file()
                and (folder / name).stat().st_size == meta["bytes"]
                and (not hashes or _verified(folder / name, meta["sha256"]))
                for name, meta in manifest.items()
            )
        except OSError:
            return False

    for cuda_bin in bins:
        candidates = [cuda_bin]
        for base in _install_roots("CUDNN_PATH", "NVIDIA/CUDNN/v9*"):
            candidates.extend([base / "bin", *sorted(base.glob("bin/12*"))])
        for dnn_bin in candidates:
            if matches(dnn_bin, cudnn) and matches(cuda_bin, cuda):
                return list(dict.fromkeys([cuda_bin.resolve(), dnn_bin.resolve()]))
    return []


def checked_directories():
    try:
        return [checked_directory()]
    except ValueError:
        if dirs := system_runtime(toolkits()):
            return dirs
        raise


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
