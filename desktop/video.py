"""Build the release FFmpeg shared libraries, PyAV wheel and corresponding source kit."""

import argparse
import difflib
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

import zstandard

HERE = Path(__file__).resolve().parent
UPSTREAM = {
    "https://ffmpeg.org/releases/ffmpeg-8.0.4.tar.xz": "4ac09a40b68b0d5328c195b264ed92021d821bfc26dfba80c3be25c47aec2e3a",
    "https://ffmpeg.org/releases/ffmpeg-8.0.4.tar.xz.asc": "b938fc0e8ca426bc567d0534b31436671d963a0fa2edba3c23d3fe9f08193d76",
    "https://files.pythonhosted.org/packages/78/cd/3a83ffbc3cc25b39721d174487fb0d51a76582f4a1703f98e46170ce83d4/av-16.1.0.tar.gz": "a094b4fd87a3721dacf02794d3d2c82b8d712c85b9534437e82a8a978c175ffd",
}
TOOLS = {
    "https://www.nasm.us/pub/nasm/releasebuilds/2.16.03/win64/nasm-2.16.03-win64.zip": "3ee4782247bcb874378d02f7eab4e294a84d3d15f3f6ee2de2f47a46aa7226e6",
    "https://repo.msys2.org/msys/x86_64/make-4.4.1-3-x86_64.pkg.tar.zst": "af0bdba17f06fe037f0194069adaa31a8fe45f1a11381501896aea1fae37bd5d",
}


def retrieve(url, sha, dest):
    if not dest.is_file():
        with urllib.request.urlopen(url, timeout=120) as src, dest.open("xb") as f:
            shutil.copyfileobj(src, f)
    with dest.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != sha:
            raise ValueError(f"Checksum mismatch: {dest.name}")


def patch_configure(work):
    # Localized Build Tools can print a non-English prefix even with VSLANG=1033.
    path = work / "ffmpeg-final/configure"
    original = path.read_text("utf-8")
    updated = original.replace("grep -q ^Microsoft", "grep -a -q 'Microsoft (R)'")
    updated = updated.replace(
        "grep ^Microsoft | head -n1", "grep -a 'Microsoft (R)' | head -n1 | LC_ALL=C tr -cd ' -~'"
    )
    updated = updated.replace(
        "if $_cc -nologo- 2>&1 | grep -q Linker; then",
        'if test "${_cc##*/}" = mslink || $_cc -nologo- 2>&1 | grep -q Linker; then',
    )
    if updated == original:
        raise ValueError("Unexpected FFmpeg configuration script")
    path.write_text(updated, encoding="utf-8", newline="\n")
    diff = difflib.unified_diff(
        original.splitlines(True), updated.splitlines(True), "a/configure", "b/configure"
    )
    (work / "msvc-lang.patch").write_text("".join(diff), encoding="utf8", newline="\n")


def prepare(work):
    work.mkdir(exist_ok=True, parents=True)
    for url, sha in {**UPSTREAM, **TOOLS}.items():
        name = url.rsplit("/", 1)[-1]
        if (HERE / name).is_file() and not (work / name).exists():
            shutil.copyfile(HERE / name, work / name)
        retrieve(url, sha, work / name)
    with zipfile.ZipFile(work / "nasm-2.16.03-win64.zip") as z:
        (work / "nasm.exe").write_bytes(z.read("nasm-2.16.03/nasm.exe"))
    with (
        (work / "make-4.4.1-3-x86_64.pkg.tar.zst").open("rb") as f,
        zstandard.ZstdDecompressor().stream_reader(f) as d,
        tarfile.open(fileobj=d, mode="r|") as files,
    ):
        for item in files:
            if item.name == "usr/bin/make.exe":
                (work / "make.exe").write_bytes(files.extractfile(item).read())
                break
        else:
            raise ValueError("GNU Make binary not found")
    for filename in ("ffmpeg-8.0.4.tar.xz", "av-16.1.0.tar.gz"):
        with tarfile.open(work / filename) as files:
            files.extractall(work, filter="data")
    (work / "ffmpeg-8.0.4").rename(work / "ffmpeg-final")
    patch_configure(work)
    subprocess.run(
        ["pwsh", "-NoProfile", "-File", str(HERE / "video.ps1"), "-Work", str(work)], check=True
    )
    sdk = work / "ffmpeg-sdk"
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            "setup.py",
            f"--ffmpeg-dir={sdk}",
            "build_ext",
            "-j4",
            "bdist_wheel",
        ],
        cwd=work / "av-16.1.0",
        env={**os.environ, "CL": "/utf-8", "PYTHONUTF8": "1"},
        check=True,
    )


def source_archive(work, dest):
    with zipfile.ZipFile(dest, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as bundle:
        for url, sha in UPSTREAM.items():
            src = work / url.rsplit("/", 1)[-1]
            retrieve(url, sha, src)
            bundle.write(src, src.name)
        for name in ("video.py", "video.ps1", "ffmpeg.flags", "VIDEO-SOURCES.md"):
            bundle.write(HERE / name, name)
        bundle.write(work / "msvc-lang.patch", "msvc-lang.patch")
        bundle.write(work / "ffmpeg-final/COPYING.LGPLv2.1", "COPYING.LGPLv2.1")
        bundle.write(work / "av-16.1.0/LICENSE.txt", "PyAV-LICENSE.txt")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument(
        "--sources", type=Path, help="Assemble source bundle from an existing build"
    )
    args = parser.parse_args()
    if args.sources:
        source_archive(args.work.resolve(), args.sources)
    else:
        prepare(args.work.resolve())
