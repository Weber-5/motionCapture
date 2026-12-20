# -*- mode: python ; coding: utf-8 -*-
"""Freeze the engine only from an isolated build environment and an audited source tree."""

import os
import sys
from pathlib import Path

import av
from PyInstaller.utils.hooks import collect_submodules

base = Path(SPECPATH).resolve().parent
app = base / "motioncapture"
sdk = Path(os.environ["MOTION_FFMPEG_SDK"])
crt = Path(os.environ["MOTION_CRT"])
version = av._core.library_meta["libavcodec"]
if (av._core.ffmpeg_version_info != "8.0.4" or version["license"] != "LGPL version 2.1 or later"
        or "--disable-gpl" not in version["configuration"]
        or "--disable-nonfree" not in version["configuration"]):
    raise RuntimeError("Use the release FFmpeg build described in desktop/README.md")
ffmpeg_dlls = sorted((sdk / "bin").glob("*.dll"))
if len(ffmpeg_dlls) != 7:
    raise RuntimeError("Missing release video libraries")

files = [(str(app / name), "motioncapture/" + name) for name in ("studio", "viewer")]
files.append((str(app / "cuda-windows.json"), "motioncapture"))
dlls = [(str(dll), ".") for dll in ffmpeg_dlls]
dlls.extend((str(crt / name), ".") for name in (
    "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll",
    "vcruntime140.dll", "vcruntime140_1.dll",
))
dlls.append((str(base / ".local/native/uvc.exe"), "native"))
ort = Path(sys.prefix) / "Lib/site-packages/onnxruntime/capi"
for name in ("onnxruntime_providers_shared.dll", "onnxruntime_providers_cuda.dll"):
    if (ort / name).is_file():
        dlls.append((str(ort / name), "onnxruntime/capi"))

a = Analysis(
    [str(base / "desktop/sidecar.py")],
    pathex=[str(base)],
    binaries=dlls,
    datas=files,
    hiddenimports=collect_submodules("av") + ["onnxruntime.capi.onnxruntime_pybind11_state"],
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=["PIL", "matplotlib", "tkinter", "torch", "tensorflow", "nvidia", "onnx",
              "onnxruntime.tools", "pandas", "scipy", "sympy", "pytest", "IPython", "Cython"],
    noarchive=False,
)
# The app uses PyAV exclusively for video. Do not ship OpenCV's separate codec
# plug-in, TensorRT or vendor DLLs picked up from a developer's search path.
def wanted(record):
    name = Path(record[0]).name.lower()
    return not name.startswith(("opencv_videoio_ffmpeg", "onnxruntime_providers_tensorrt",
                                "cudnn", "cudart", "cublas", "cufft", "nvrtc",
                                "nvcuda", "nvblas")) and name != "direct_url.json"

a.binaries = [entry for entry in a.binaries if wanted(entry)]
a.datas = [entry for entry in a.datas if wanted(entry)]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="motion-engine",
    debug=False, strip=False, upx=False, console=True,
    contents_directory="runtime", icon=str(base / "src-tauri/icons/motion.ico"),
)
out = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="motion-engine")
