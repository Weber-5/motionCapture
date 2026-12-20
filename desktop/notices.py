"""Collect redistributable notices from the actual build environments and locked crates."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

APP = Path(__file__).resolve().parents[1]
EXTERNAL = {
    "OpenSSL": (
        "https://raw.githubusercontent.com/openssl/openssl/openssl-3.5.10/LICENSE.txt",
        "7d5450cb2d142651b8afa315b5f238efc805dad827d91ba367d8516bc9d49e7a",
    ),
    "libffi": (
        "https://raw.githubusercontent.com/libffi/libffi/v3.5.2/LICENSE",
        "d5699fa516968e3a1550e6c902b7441c78856f2603d61bedd0b0662a26655366",
    ),
    "alloc-stdlib": (
        "https://raw.githubusercontent.com/dropbox/rust-alloc-no-stdlib/0a81fd6928ea3b33c8cd484aa4575d50ffb98012/LICENSE",
        "c0c56f26d9c051cac4d200c34c84e7ae9aaa853e01a982a1df08b09931e518ae",
    ),
    "webview2-com": (
        "https://raw.githubusercontent.com/wravery/webview2-rs/edc2caf886175ccaebe86078c9cfe1ae2a187328/LICENSE",
        "0dcf41516e608bbcb6cdc5229feb7b86fe4a643b85e7df251133c93408fdac73",
    ),
    "selectors": (
        "https://www.mozilla.org/media/MPL/2.0/index.txt",
        "3f3d9e0024b1921b067d6f7f88deb4a60cbe7a78e76c64e3f1d7fc3b779b9d04",
    ),
}


def external(name, cache):
    url, expected = EXTERNAL[name]
    path = cache / (name + ".txt")
    if not path.is_file():
        with urlopen(url, timeout=60) as stream:
            text = stream.read()
    else:
        text = path.read_bytes()
    if hashlib.sha256(text).hexdigest() != expected:
        raise ValueError(f"Unexpected license bytes for {name}")
    if not path.exists():
        path.write_bytes(text)
    return text.decode("utf-8")


def license_files(directory):
    return sorted(
        p
        for p in directory.iterdir()
        if p.is_file()
        and p.name.lower().startswith(
            ("license", "licence", "notice", "copying", "copyright", "thirdpartynotice")
        )
    )


def rust_notices(target, cache):
    metadata = json.loads(
        subprocess.check_output(
            [
                "cargo",
                "metadata",
                "--locked",
                "--filter-platform",
                "x86_64-pc-windows-msvc",
                "--format-version",
                "1",
            ],
            cwd=APP / "src-tauri",
        )
    )
    # Include build-time packages as well so the inventory can be reproduced with Cargo.
    with (target / "Rust.txt").open("w", encoding="utf-8") as f:
        for pkg in sorted(metadata["packages"], key=lambda p: (p["name"], p["version"])):
            if not pkg.get("source"):
                continue
            name, version = pkg["name"], pkg["version"]
            directory = Path(pkg["manifest_path"]).parent
            print("=" * 70, name, version, pkg["license"], sep="\n", file=f)
            print(f"Source: https://crates.io/api/v1/crates/{name}/{version}/download\n", file=f)
            notices = license_files(directory)
            if not notices:
                key = "webview2-com" if name.startswith("webview2-com") else name
                print(external(key, cache), file=f)
            for path in notices:
                print(path.read_text("utf-8"), file=f)


def notices(target, video, cache):
    target.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    for name in ("LICENSE", "THIRD_PARTY.md"):
        shutil.copyfile(APP / name, target / name)
    shutil.copyfile(APP / "motioncapture/viewer/MyoSim-LICENSE.txt", target / "MyoSim-LICENSE.txt")
    shutil.copyfile(video / "ffmpeg-final/COPYING.LGPLv2.1", target / "FFmpeg-LGPL-2.1.txt")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", target / "CPython.txt")
    for name in ("OpenSSL", "libffi"):
        (target / (name + ".txt")).write_text(external(name, cache), encoding="utf-8")
    packages = Path(sys.prefix) / "Lib/site-packages"
    with (target / "Python-packages.txt").open("w", encoding="utf-8") as f:
        for directory in sorted(packages.glob("*.dist-info")):
            name = directory.name.split("-")[0].lower()
            if name in {
                "pip",
                "wheel",
                "setuptools",
                "altgraph",
                "pyinstaller",
                "cython",
                "zstandard",
                "pyinstaller_hooks_contrib",
                "pywin32_ctypes",
                "pefile",
                "sympy",
                "mpmath",
            }:
                continue
            files = license_files(directory)
            if (directory / "licenses").is_dir():
                files.extend(license_files(directory / "licenses"))
            if name.startswith("onnxruntime"):
                files.extend(license_files(packages / "onnxruntime"))
            if not files:
                raise ValueError(f"Review missing license for {name}")
            print("=" * 70, directory.name.removesuffix(".dist-info"), sep="\n", file=f)
            for path in files:
                print(path.read_text(encoding="utf-8", errors="replace"), file=f)
    rust_notices(target, cache)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("video", type=Path)
    parser.add_argument("cache", type=Path)
    args = parser.parse_args()
    notices(args.target, args.video, args.cache)
