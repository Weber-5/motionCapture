"""Download the fixed Windows x64 NVIDIA wheels for later offline import (Python 3.11+)."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

SPEC = Path(__file__).resolve().parents[1] / "motioncapture/cuda-windows.json"


def verified(file, package):
    if file.stat().st_size != package["size"]:
        return False
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == package["sha256"]


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for package in json.loads(SPEC.read_text("utf-8")):
        url = package["url"]
        name = package["filename"]
        if not (
            url.startswith("https://files.pythonhosted.org/packages/")
            and name == Path(name).name == url.rsplit("/", 1)[-1]
            and name.endswith("win_amd64.whl")
        ):
            raise ValueError("Invalid Windows download entry")
        output = folder / name
        if output.exists():
            if not verified(output, package):
                raise ValueError(f"{name} 已存在但摘要不符，保留原文件。请换用空目录。")
            print(f"{name} 已校验")
            continue
        print(f"{name} · {package['size'] / 1024**2:.1f} MiB", flush=True)
        with TemporaryDirectory(dir=folder, prefix=".download-") as tmp:
            download = Path(tmp) / "wheel.part"
            with urlopen(url, timeout=120) as src, download.open("xb") as dest:
                while chunk := src.read(1024**2):
                    if dest.tell() + len(chunk) > package["size"]:
                        raise ValueError(f"{name} 超过预期大小")
                    dest.write(chunk)
            if not verified(download, package):
                raise ValueError(f"{name} 下载摘要不符，请稍后重试")
            download.rename(output)
    print("已完成。请在 NVIDIA 版的环境与模型中选择 GPU 离线导入，选取此文件夹。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Destination for five unmodified wheel files")
    prepare(parser.parse_args().folder.resolve())
