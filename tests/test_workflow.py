"""Rejection, cancellation and preservation at the CLI/station solve boundary."""

import json
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from motioncapture import workflow
from motioncapture.assets import checked_models
from motioncapture.devices import STANDARD_MODE
from motioncapture.layout import NAMES
from motioncapture.library import Library
from motioncapture.simulation import virtual_camera
from motioncapture.studio import Station
from motioncapture.video import Track
from motioncapture.workflow import Cancelled, Inputs, local_inputs, process


def sample():
    cameras = [virtual_camera(i) for i in range(4)]
    times = np.arange(6) / 30
    rng = np.random.default_rng(17)
    xyz = rng.uniform([-0.25, -0.25, 0.2], [0.25, 0.25, 1.7], (6, 133, 3))
    tracks = {}
    for c in cameras:
        points = np.ones_like(xyz)
        points[:, :, :2] = c.project(xyz).reshape(6, 133, 2)
        tracks[c.name] = Track(c, times, points)
    return Inputs(
        cameras, list(NAMES), np.array([(1, 0)] * 4), "simulated", "sha256", "测试"
    ), tracks


def test_usb_never_defaults_to_frame_order_and_rechecks_review(scratch, monkeypatch):
    rig = scratch / "session.rig.json"
    rig.write_text("{}", encoding="utf-8")
    info = {
        "streams": {n: {"duration_s": 6.0} for n in NAMES},
        "modes": dict.fromkeys(NAMES, STANDARD_MODE),
        "simulated": True,
    }
    monkeypatch.setattr(
        workflow, "load_motion_rig", lambda *_: ([virtual_camera(i) for i in range(4)], info)
    )
    for options in ({}, {"synced": True}):
        with pytest.raises(ValueError, match="never --synced"):
            local_inputs(scratch, rig, **options)
    with pytest.raises(ValueError, match="LED"):
        local_inputs(
            scratch, rig, review={"timing": None, "automatic": {"errors": {"cam01": "weak"}}}
        )
    with pytest.raises(ValueError, match="不一致"):
        local_inputs(
            scratch, rig, review={"timing": {"events_s": dict.fromkeys(NAMES, (1.0, 4.0))}}
        )
    with pytest.raises(ValueError, match="已更改"):
        local_inputs(scratch, rig, review={"timing": {}}, expected={"other": True})


def test_model_missing_and_cuda_failure_give_recovery_before_export(scratch, monkeypatch):
    from motioncapture import assets, pose

    monkeypatch.setattr(assets, "MODEL_DIR", scratch)
    with pytest.raises(ValueError, match="fetch"):
        checked_models()

    def broken(**kwargs):
        raise RuntimeError("provider")

    monkeypatch.setattr(pose, "WholeBody", broken)
    with pytest.raises(RuntimeError, match="CPU"):
        workflow._network("cuda", False, False)
    with pytest.raises(ValueError, match="CPU"):
        workflow._network("auto", False, False)


def test_export_failure_and_cancel_never_publish_partial_results(scratch, monkeypatch):
    inputs, tracks = sample()
    monkeypatch.setattr(workflow, "checked_models", lambda _: {})
    monkeypatch.setattr(workflow, "_network", lambda *_: SimpleNamespace(provider="test"))
    monkeypatch.setattr(workflow, "infer_track", lambda cam, path, net, progress: tracks[cam.name])
    abort = threading.Event()

    def write_cancel(*args, **kwargs):
        abort.set()

    monkeypatch.setattr(workflow, "write_review", write_cancel)
    with pytest.raises(Cancelled):
        process(inputs, scratch / "cancelled", cancelled=abort.is_set)
    assert not list(scratch.iterdir())

    def full(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(workflow, "write_review", full)
    with pytest.raises(OSError, match="full"):
        process(inputs, scratch / "failed")
    assert not list(scratch.iterdir())
    previous = scratch / "previous"
    previous.mkdir()
    original = previous / "angles.csv"
    original.write_bytes(b"protected")
    with pytest.raises(FileExistsError):
        process(inputs, previous)
    assert original.read_bytes() == b"protected"


def test_prior_results_are_scoped_by_mode_and_id(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    station = Station(scratch, True)
    try:
        with pytest.raises(ValueError, match="录制"):
            station.action({"op": "solve"})
        with pytest.raises(ValueError, match="已完成"):
            station.library.output("..")
        for i, source in enumerate(["usb", "simulated", "Pose2Sim"]):
            folder = station.library.results / str(i)
            folder.mkdir()
            (folder / "metrics.json").write_text(json.dumps({"source": source}))
            for file in ("review.html", "angles.csv", "landmarks.csv", "capture.npz"):
                (folder / file).touch()
        station.library.refresh()
        assert set(station.library.exports) == {"1", "2"}
        assert set(Library(scratch, False).exports) == {"0", "2"}
    finally:
        station.close()
