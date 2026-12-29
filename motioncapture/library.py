"""Index only completed local recordings and exports belonging to the selected mode."""

import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from .recording import MANIFEST, load_clip
from .review import read_payload
from .sync import correct_frames, review_host, review_take
from .workflow import METRICS


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def _entries(parent, filename):
    base = parent.resolve()
    for path in sorted(parent.glob("*/" + filename), reverse=True):
        if path.parent.name.startswith(".") or path.resolve().parent.parent != base:
            continue
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(entry, dict):
                yield path.parent, entry
        except (ValueError, OSError):
            continue


class Library:
    def __init__(self, root, simulated):
        self.simulated = simulated
        self.takes = Path(root) / "captures"
        self.results = Path(root) / "results"
        self.takes.mkdir(exist_ok=True)
        self.results.mkdir(exist_ok=True)
        self.refresh()

    def refresh(self):
        self.lens_takes = []
        self.recordings = {}
        for folder, data in _entries(self.takes, MANIFEST):
            if data.get("simulated") is not self.simulated:
                continue
            if data.get("stage") == "intrinsics":
                self.lens_takes.append(folder.name)
            elif data.get("stage") == "motion":
                self.recordings[folder.name] = {
                    "trial": str(data.get("trial") or "动作"),
                    "calibration": data.get("rig_sha256"),
                }
        self.exports = {
            folder.name: {
                "trial": str(data.get("trial") or "动作"),
                "source": data.get("source"),
                "anatomy": data.get("anatomy") is True,
                "reconstruction": data["reconstruction"].get("method")
                if isinstance(data.get("reconstruction"), dict)
                else None,
            }
            for folder, data in _entries(self.results, METRICS)
            if data.get("source") in ("Pose2Sim", "simulated" if self.simulated else "usb")
            and all(
                (folder / file).is_file()
                for file in ("capture.npz", "review.html", "angles.csv", "landmarks.csv")
            )
        }

    def lens_take(self, name):
        if not isinstance(name, str) or name not in self.lens_takes:
            raise ValueError("请选择本机镜头标定录像")
        folder = self.takes / name
        if folder.resolve() != self.takes.resolve() / name:
            raise ValueError("镜头标定目录已变更")
        return folder

    def take(self, name):
        if not isinstance(name, str) or name not in self.recordings:
            raise ValueError("未找到已完成的试次")
        folder = self.takes / name
        if folder.resolve().parent != self.takes.resolve():
            raise ValueError("请选择本机录制目录下的试次")
        info = load_clip(folder, "motion")
        if info["simulated"] is not self.simulated:
            raise ValueError("不可混用真实与模拟片段")
        review = review_take(folder, info)
        latest = max(folder.glob("*.sync.json"), default=None)
        if latest:
            data = json.loads(latest.read_text(encoding="utf-8"))
            review = (
                review_host(folder, info, review)
                if data.get("method") == "host"
                else correct_frames(folder, info, review, data["manual"]["frames"])
            )
        return info, review

    def output(self, name):
        if not isinstance(name, str) or name not in self.exports:
            raise ValueError("请先选择已完成的解析结果")
        folder = (self.results / name).resolve()
        if folder.parent != self.results.resolve() or not folder.is_dir():
            raise ValueError("结果目录已移动，请重新打开应用")
        return folder

    def payload(self, name):
        folder = self.output(name)
        path = folder / "review.html"
        if path.resolve().parent != folder:
            raise ValueError("无效回放文件")
        return read_payload(path)

    def deliverables(self, name):
        folder = self.output(name)
        files = [
            "angles.csv",
            "landmarks.csv",
            "derived.csv",
            "capture.npz",
            "points.json",
            METRICS,
            "review.html",
        ]
        meta = json.loads((folder / METRICS).read_text(encoding="utf-8"))
        if meta.get("anatomy"):
            files.append("markers.csv")
        if meta["source"] != "Pose2Sim":
            files.append("timing.json")
        for filename in files:
            source = folder / filename
            if not source.is_file() or source.resolve() != source:
                raise ValueError(f"结果文件 {filename} 不可用，请重新解析。")
            yield source

    def archive(self, name, destination):
        """Export only defined deliverables. A stray image or original take stays private."""
        with ZipFile(destination, "w", compression=ZIP_DEFLATED, compresslevel=2) as bundle:
            for source in self.deliverables(name):
                bundle.write(
                    source,
                    source.name,
                    compress_type=ZIP_STORED if source.suffix == ".npz" else ZIP_DEFLATED,
                )
