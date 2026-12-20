import json
import shutil
from hashlib import sha256
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from motioncapture import storage
from motioncapture.layout import NAMES
from motioncapture.recording import MANIFEST, Clip
from motioncapture.studio import Station


def _record(station, name, digest=None):
    root = station.takes / name
    frame = cv2.imencode(".jpg", np.zeros((1080, 1920), np.uint8))[1].tobytes()
    with Clip(root, "motion", dict(zip(NAMES, "abcd")), simulated=True, rig_sha256=digest) as clip:
        for camera in NAMES:
            for n in range(4):
                stamp = n * 33_333_333
                clip.push(camera, stamp, stamp, frame)
    return clip.info


def _result(station, name, linked):
    folder = station.library.results / name
    folder.mkdir()
    (folder / "metrics.json").write_text(json.dumps({"source": "simulated", "capture_id": linked}))
    for path in (
        "review.html",
        "timing.json",
        "points.json",
        "derived.csv",
        "angles.csv",
        "landmarks.csv",
        "capture.npz",
        "private.txt",
    ):
        (folder / path).write_text("data")
    return folder


@pytest.fixture()
def station(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    app = Station(scratch / "home", True)
    try:
        yield app
    finally:
        app.close()


def test_custom_root_survives_restart_disconnect_and_restore_without_moving(station, scratch):
    home = station.root
    _record(station, "original")
    original = (station.takes / "original" / MANIFEST).read_bytes()
    target = scratch / "实验 数据"
    changed = station.action({"op": "set-storage", "directory": str(target)})
    assert not changed["history"] and not changed["storage"]["error"]
    assert station.root.samefile(target / "studio-simulated")
    assert changed["capacity"]["free_bytes"] > 0
    _record(station, "new")
    other = Station(home, True)
    try:
        assert other.root == station.root and set(other.snapshot()["history"]) == {"new"}
        assert other.storage.default == home
        unplugged = target.with_name("unavailable")
        target.rename(unplugged)
        assert not other.snapshot()["capacity"]["enough"]
        with pytest.raises(ValueError, match="数据盘"):
            other.action({"op": "start", "stage": "motion"})
        restarted = Station(home, True)
        try:
            assert restarted.snapshot()["storage"]["error"]
            assert not restarted.snapshot()["capacity"]["enough"]
            with pytest.raises(ValueError, match="数据盘"):
                restarted.action({"op": "solve", "demo": True})
        finally:
            restarted.close()
        unplugged.rename(target)
        restored = other.action({"op": "set-storage", "directory": None})
        assert set(restored["history"]) == {"original"} and other.root == home
        assert (other.takes / "original" / MANIFEST).read_bytes() == original
        assert (station.takes / "new" / MANIFEST).is_file()
    finally:
        other.close()


def test_root_change_rejects_relative_files_wrong_mode_and_busy_station(station, scratch):
    home = station.root
    file = scratch / "taken"
    file.write_bytes(b"do not overwrite")
    for directory in ("", ".", "..", "relative", str(file), str(scratch / "studio")):
        with pytest.raises((OSError, ValueError)):
            station.action({"op": "set-storage", "directory": directory})
        assert station.root == home
    assert file.read_bytes() == b"do not overwrite"
    station.action({"op": "connect", "bindings": {"cam01": station.rig.enumerate()[0].id}})
    with pytest.raises(ValueError, match="关闭预览"):
        station.action({"op": "set-storage", "directory": str(scratch / "other")})
    station.action({"op": "disconnect"})
    station.job = {"kind": "solve"}
    with pytest.raises(ValueError, match="等待"):
        station.action({"op": "set-storage", "directory": None})


def test_verified_archive_reopens_in_a_fresh_station_and_filters_unrelated_data(station, scratch):
    rig = station.calibration.root / "source.rig.json"
    rig.write_bytes(b"raw rig")
    meta = _record(station, "one", sha256(rig.read_bytes()).hexdigest())
    _record(station, "two")
    (station.takes / "one" / "unrelated.mkv").write_bytes(b"private")
    (station.takes / "broken").mkdir()
    _result(station, "result", storage.capture_id(meta))
    _result(station, "old", None)
    station.library.refresh()
    destination = scratch / "离线备份"
    station.action({"op": "archive", "directory": str(destination), "name": "one"})
    station.thread.join(timeout=20)
    assert station.job is None and station.last_archive, station.notice
    archive = next(destination.iterdir())
    refs = json.loads((archive / "archive.json").read_text("utf-8"))
    assert len(refs["files"]) == station.last_archive["files"]
    assert all(
        sha256((archive / f["path"]).read_bytes()).hexdigest() == f["sha256"] for f in refs["files"]
    )
    assert "unrelated" not in str(refs) and "private" not in str(refs) and "broken" not in str(refs)
    assert not (archive / "studio-simulated" / "results" / "old").exists()
    fresh = Station(scratch / "different", True)
    try:
        status = fresh.action({"op": "set-storage", "directory": str(archive)})
        assert list(status["history"]) == ["one"]
        assert list(status["exports"]) == ["result"]
        assert status["calibration"]["saved"] == [rig.name]
        fresh.action({"op": "open-take", "name": "one"})
        fresh.thread.join(timeout=15)
        assert fresh.motion_rig == rig.name and fresh.motion == meta
    finally:
        fresh.close()
    all_data = storage.archive(station.library, station.calibration, str(destination))
    assert all_data["files"] > station.last_archive["files"]
    assert len(list(destination.iterdir())) == 2 and (station.takes / "two").exists()


def test_archive_space_failure_cancellation_and_missing_rig_leave_source_intact(
    station, scratch, monkeypatch
):
    meta = _record(station, "one")
    station.library.refresh()
    archive = scratch / "backup"
    with pytest.raises(ValueError, match="以外"):
        storage.archive(station.library, station.calibration, str(station.root / "copy"))
    with monkeypatch.context() as m:
        m.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=4))
        with pytest.raises(ValueError, match="空间不足"):
            storage.archive(station.library, station.calibration, str(archive))

    def cancel(status):
        if "正在归档" in status:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        storage.archive(station.library, station.calibration, str(archive), progress=cancel)
    assert not list(archive.iterdir())
    assert json.loads((station.takes / "one" / MANIFEST).read_bytes()) == meta
    _record(station, "missing-rig", "0" * 64)
    station.library.refresh()
    with pytest.raises(ValueError, match="标定"):
        storage.archive(station.library, station.calibration, str(archive))
    assert not list(archive.iterdir())
