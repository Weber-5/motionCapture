import time

import cv2
import numpy as np
import pytest

from motioncapture.layout import NAMES
from motioncapture.recording import load_clip
from motioncapture.rig import Rig
from motioncapture.video import frames


def wait_for(condition):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.02)
    pytest.fail("Camera state timed out")


def test_simulated_preview_readback_and_group_recording(scratch):
    rig = Rig(simulate=True)
    devices = rig.enumerate()
    ids = {name: device.id for name, device in zip(NAMES, devices)}
    try:
        with pytest.raises(ValueError):
            rig.connect({name: devices[0].id for name in NAMES})
        rig.connect(ids)
        wait_for(lambda: rig.status()["ready"])
        preview = cv2.imdecode(np.frombuffer(rig.preview("cam01"), np.uint8), cv2.IMREAD_COLOR)
        assert preview.shape[:2] == (540, 960)
        rig.set("cam01", "exposure", -7)
        assert rig.status()["views"]["cam01"]["controls"]["exposure"]["value"] == -7
        path = scratch / "take"
        rig.start(path, "floor")
        with pytest.raises(ValueError, match="recording"):
            rig.set("cam01", "exposure", "auto")
        wait_for(lambda: min(v["recorded"] for v in rig.status()["views"].values()) >= 5)
        rig.stop()
        assert not rig.status()["recording"]
        assert load_clip(path, "floor")["simulated"] is True
        for name in NAMES:
            video = list(frames(path / name / "floor.mkv"))
            assert len(video) >= 5 and video[0][1].shape == (1080, 1920, 3)
    finally:
        rig.close()
    assert not rig.status()["views"]


def test_control_capabilities_wrong_readback_and_timeout(monkeypatch):
    from motioncapture import rig as controller
    from motioncapture.simulation import SimulatedCamera

    original = SimulatedCamera.read
    stalled = False

    def sometimes_stuck(self):
        if stalled:
            time.sleep(0.35)
        return original(self)

    monkeypatch.setattr(SimulatedCamera, "read", sometimes_stuck)
    monkeypatch.setattr(controller, "FRAME_TIMEOUT", 0.18)
    rig = Rig(simulate=True)
    mapping = {"cam03": rig.enumerate()[2].id}
    try:
        rig.connect(mapping)
        wait_for(lambda: rig.status()["views"]["cam03"]["live"])
        source = rig.views["cam03"].source
        with pytest.raises(ValueError, match="automatic"):
            rig.set("cam03", "gain", "auto")
        source.controls["gain"]["can_manual"] = False
        with pytest.raises(ValueError, match="manual"):
            rig.set("cam03", "gain", 2)
        source.controls["white_balance"]["can_manual"] = False
        rig.set("cam03", "white_balance", "auto")
        with pytest.raises(ValueError, match="manual"):
            rig.set("cam03", "white_balance", 4500)
        original_set = source.set
        monkeypatch.setattr(source, "set", lambda key, value: original_set(key, -6))
        rig.set("cam03", "exposure", -7)
        warning = rig.status()["views"]["cam03"]["warning"]
        assert "-6" in warning and "-7" in warning
        stalled = True
        wait_for(lambda: rig.closing.is_set())
        assert "cam03" in rig.status()["failure"]
        with pytest.raises(ValueError, match="fresh"):
            rig.preview("cam03")
        rig.close()
        stalled = False
        rig.connect(mapping)
        wait_for(lambda: rig.status()["views"]["cam03"]["live"])
    finally:
        rig.close()


def test_open_error_releases_earlier_cameras(monkeypatch):
    from motioncapture.simulation import SimulatedCamera

    closed = []
    original_init = SimulatedCamera.__init__

    def fail_second(self, device):
        if device == rig.enumerate()[1]:
            raise OSError("Access denied")
        original_init(self, device)

    monkeypatch.setattr(SimulatedCamera, "__init__", fail_second)
    monkeypatch.setattr(SimulatedCamera, "close", lambda self: closed.append(self.index))
    rig = Rig(simulate=True)
    with pytest.raises(OSError, match="denied"):
        rig.connect(dict(zip(NAMES, [d.id for d in rig.enumerate()])))
    assert closed == [0] and not rig.views


@pytest.mark.parametrize("fault", ["unplug", "write", "cancel", "close"])
def test_faults_block_publication_and_allow_new_take(scratch, monkeypatch, fault):
    from motioncapture.recording import INCOMPLETE, MANIFEST

    def fail(*_):
        raise OSError("cam03 disconnected" if fault == "unplug" else "disk full")

    rig = Rig(simulate=True)
    ids = dict(zip(NAMES, [d.id for d in rig.enumerate()]))
    trial = scratch / "interrupted"
    try:
        rig.connect(ids)
        wait_for(lambda: rig.status()["ready"])
        rig.start(trial, "motion")
        wait_for(lambda: min(v["recorded"] for v in rig.status()["views"].values()) >= 3)
        if fault == "unplug":
            monkeypatch.setattr(rig.views["cam03"].source, "read", fail)
        elif fault == "write":
            monkeypatch.setattr(rig.clip.writers["cam03"], "push", fail)
        elif fault == "cancel":
            rig.cancel()
        else:
            rig.close()
        wait_for(lambda: not rig.status()["recording"])
        rig.close()
        assert not (trial / MANIFEST).is_file()
        evidence = (trial / INCOMPLETE).read_bytes()
        if fault in ("write", "unplug"):
            assert b"cam03" in evidence
        rig.connect(ids)
        wait_for(lambda: rig.status()["ready"])
        rig.start(scratch / "retry", "motion")
        wait_for(lambda: min(v["recorded"] for v in rig.status()["views"].values()) >= 3)
        rig.stop()
        assert (scratch / "retry" / MANIFEST).is_file()
        assert (trial / INCOMPLETE).read_bytes() == evidence
    finally:
        rig.close()
