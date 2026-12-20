"""Operator-selected local data roots and checked, non-destructive recording archives."""

import json
import os
import shutil
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .layout import NAMES
from .recording import MANIFEST, RESERVE, STAGES, load_clip

SUBDIRS = ("captures", "calibration", "results")
BLOCK = 2 * 1024**2


def _absolute(value):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("请填写数据盘上的绝对目录")
    folder = Path(value.strip())
    if not folder.is_absolute() or ".." in folder.parts or folder.drive.startswith("\\\\"):
        raise ValueError("请选择本机磁盘上的绝对目录")
    return folder.resolve()


def _inside(path, root):
    """Avoid crossing directory junctions or copying an unrelated file outside this library."""
    if path.resolve() != root.resolve() / path.relative_to(root):
        raise ValueError("数据目录含外部链接，请检查后再操作")
    return path


def _writable(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=folder, prefix=".motion-test-") as probe:
        probe.write(b"ok")
        probe.flush()
        os.fsync(probe.fileno())


class DataRoots:
    def __init__(self, home, simulated):
        self.default = Path(home).resolve()
        self.default.mkdir(parents=True, exist_ok=True)
        self.config = self.default / "storage.json"
        self.mode = "studio-simulated" if simulated else "studio"
        self.requested = self.default
        self.error = ""
        self.recent = []
        if self.config.is_file():
            try:
                settings = json.loads(self.config.read_text("utf-8"))
                self.requested = _absolute(settings["root"])
                if self.requested != self.default and self.requested.name != self.mode:
                    raise ValueError
                self.recent = [str(_absolute(item)) for item in settings.get("recent", [])[:6]]
                if not self.available():
                    raise ValueError
            except (ValueError, OSError, TypeError, KeyError, AttributeError):
                self.error = "配置的数据目录不可用，已暂停写入。请接回原盘或在设置中重新选择。"

    def available(self):
        try:
            path = self.requested
            return (
                not self.error
                and path.is_dir()
                and path.resolve() == path
                and all(_inside(path / name, path).is_dir() for name in SUBDIRS)
            )
        except (OSError, RuntimeError, ValueError):
            return False

    def target(self, directory):
        if directory is None:
            return self.default
        parent = _absolute(directory)
        if parent == self.default:
            return parent
        if parent.name in ("studio", "studio-simulated") and parent.name != self.mode:
            raise ValueError("请分别选择真实和模拟数据目录")
        target = parent if parent.name == self.mode else parent / self.mode
        if target.resolve() != target:
            raise ValueError("请直接选择本机数据目录，不能使用重定向链接")
        return target

    def prepare(self, directory):
        path = self.target(directory)
        for name in SUBDIRS:
            child = _inside(path / name, path)
            if child.exists() and not child.is_dir():
                raise ValueError(f"目标目录中的 {name} 不是文件夹")
        _writable(path)
        for name in SUBDIRS:
            _writable(path / name)
        return path

    def select(self, path):
        recent = list(dict.fromkeys([str(path), *self.recent]))[:6]
        content = json.dumps({"root": str(path), "recent": recent}, ensure_ascii=False)
        with NamedTemporaryFile("w", dir=self.default, delete=False, encoding="utf-8") as handle:
            temp = Path(handle.name)
            handle.write(content)
        try:
            temp.replace(self.config)
        finally:
            temp.unlink(missing_ok=True)
        self.requested, self.error, self.recent = path, "", recent

    def describe(self):
        return {
            "root": str(self.requested),
            "default": str(self.default),
            "mode": self.mode,
            "recent": self.recent,
            "error": self.error
            or ("" if self.available() else "当前数据盘已断开，已暂停写入，请重新选择或接回原盘。"),
        }


def capture_id(info):
    """A result can be linked to a take without storing a path or guessing from its title."""
    return sha256(json.dumps(info, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _archive_files(library, calibration, selected):
    from .library import fingerprint

    base = library.takes.parent
    files, profiles, ids = set(), set(), set()
    if selected is not None and (
        not isinstance(selected, str) or selected not in library.recordings
    ):
        raise ValueError("请选择已完成的试次")
    for path in library.takes.glob("*/" + MANIFEST):
        folder = path.parent
        if folder.name.startswith(".") or (selected is not None and folder.name != selected):
            continue
        _inside(path, base)
        raw = json.loads(path.read_text("utf-8"))
        if not isinstance(raw, dict) or raw.get("stage") not in STAGES:
            raise ValueError("录像清单无效，请先核对原始数据")
        if raw.get("simulated") is not library.simulated:
            continue
        stage = raw["stage"]
        for slot in NAMES:
            for suffix in ("mkv", "timestamps.csv"):
                _inside(folder / slot / f"{stage}.{suffix}", base)
        info = load_clip(folder, stage)
        ids.add(capture_id(info))
        files.add(path)
        if info.get("rig_sha256"):
            profiles.add(info["rig_sha256"])
        for slot in NAMES:
            files.update(folder / slot / f"{stage}.{ext}" for ext in ("mkv", "timestamps.csv"))
        if stage == "motion":
            files.update(folder.glob("*.sync.json"))
        if stage == "intrinsics" and info.get("views_sha256"):
            cache = _inside(folder / "intrinsics.views.json", base)
            if cache.is_file() and fingerprint(cache) == info["views_sha256"]:
                files.add(cache)
    if selected and not ids:
        raise ValueError("试次不存在或与当前模式不匹配")
    for profile in calibration.saved:
        path = _inside(calibration.root / profile, base)
        digest = fingerprint(path)
        if selected is None or digest in profiles:
            files.add(path)
            profiles.discard(digest)
    if profiles:
        raise ValueError("有录像缺少对应的原始标定文件，请恢复标定文件后再归档")
    for name in library.exports:
        folder = library.output(name)
        path = _inside(folder / "metrics.json", base)
        if selected and json.loads(path.read_text("utf-8")).get("capture_id") not in ids:
            continue
        files.update(library.deliverables(name))
    if not files:
        raise ValueError("当前目录没有可归档的已完成数据")
    for file in files:
        if not _inside(file, base).is_file():
            raise ValueError("归档输入缺失，请先检查原数据")
    return sorted(files)


def archive(library, calibration, directory, selected=None, progress=None):
    """Stream into a new sibling on the destination volume, verify, then rename once."""
    base = library.takes.parent
    target = _absolute(directory)
    if target.is_relative_to(base.resolve()):
        raise ValueError("请选择当前数据目录以外的归档位置")
    _writable(target)
    if progress:
        progress("正在核对录像、时间戳和标定")
    files = _archive_files(library, calibration, selected)
    required = sum(file.stat().st_size for file in files)
    if shutil.disk_usage(target).free < required + RESERVE:
        raise ValueError(f"归档盘可用空间不足，请至少预留 {(required + RESERVE) / 1e9:.2f} GB")
    name = "MotionCapture-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    destination = target / name
    if destination.exists():
        raise FileExistsError("目标已存在，请重试")
    mode = "studio-simulated" if library.simulated else "studio"
    entries = []
    done = 0
    with TemporaryDirectory(prefix=".motion-archive-", dir=target) as tmp:
        pending = Path(tmp) / name
        for d in SUBDIRS:
            (pending / mode / d).mkdir(parents=True)
        for file in files:
            relative = Path(mode) / file.relative_to(base)
            out = pending / relative
            out.parent.mkdir(exist_ok=True, parents=True)
            before = file.stat()
            digest = sha256()
            with file.open("rb") as src, out.open("xb") as dst:
                while data := src.read(BLOCK):
                    digest.update(data)
                    dst.write(data)
                    done += len(data)
                    if progress:
                        progress(f"正在归档 · {done / max(required, 1):.0%}")
                dst.flush()
                os.fsync(dst.fileno())
            after = file.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("归档期间原文件发生变化，请重试")
            entries.append(
                {"path": relative.as_posix(), "bytes": before.st_size, "sha256": digest.hexdigest()}
            )
        done = 0
        for entry in entries:
            digest = sha256()
            with (pending / entry["path"]).open("rb") as file:
                while data := file.read(BLOCK):
                    digest.update(data)
                    done += len(data)
                    if progress:
                        progress(f"正在回读归档 · {done / max(required, 1):.0%}")
            if digest.hexdigest() != entry["sha256"]:
                raise ValueError("归档回读与原文件不一致，请检查目标磁盘")
        (pending / "archive.json").write_text(
            json.dumps({"schema": 1, "mode": mode, "files": entries}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        pending.rename(destination)
    return {"path": str(destination), "files": len(files), "bytes": required}


def pick_directory():
    """Run the Windows common folder dialog on the request's own STA thread."""
    if os.name != "nt":
        raise ValueError("请直接填写本机目录")
    import ctypes as ct
    from uuid import UUID

    ptr = ct.c_void_p
    ole = ct.WinDLL("ole32")

    def check(hr):
        if hr < 0:
            raise OSError(f"Windows 目录选择失败 (0x{hr & 0xFFFFFFFF:08x})，请手动填写目录")

    def method(obj, index, *types):
        table = ct.cast(obj, ct.POINTER(ct.POINTER(ptr))).contents
        function = ct.WINFUNCTYPE(ct.c_long, ptr, *types)(table[index])
        return lambda *args: function(obj, *args)

    check(ole.CoInitializeEx(None, 2))
    dialog, item, name = ptr(), ptr(), ptr()
    try:
        clsid = UUID("dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7").bytes_le
        iid = UUID("d57c7288-d4ad-4768-be02-9d969532d960").bytes_le
        check(ole.CoCreateInstance(clsid, None, 1, iid, ct.byref(dialog)))
        # IFileOpenDialog inherits IFileDialog. Pick folders on the file system,
        # require an existing path and leave private selections out of Recent.
        check(method(dialog, 9, ct.c_uint)(0x20 | 0x40 | 0x800 | 0x2000000))
        check(method(dialog, 17, ct.c_wchar_p)("MotionCapture · 选择本地文件夹"))
        shown = method(dialog, 3, ptr)(None)
        if shown & 0xFFFFFFFF == 0x800704C7:  # ERROR_CANCELLED
            return None
        check(shown)
        check(method(dialog, 20, ct.POINTER(ptr))(ct.byref(item)))
        # IShellItem::GetDisplayName(SIGDN_FILESYSPATH)
        check(method(item, 5, ct.c_uint, ct.POINTER(ptr))(0x80058000, ct.byref(name)))
        return ct.wstring_at(name)
    finally:
        if name:
            ole.CoTaskMemFree(name)
        for obj in (item, dialog):
            if obj:
                method(obj, 2)()
        ole.CoUninitialize()
