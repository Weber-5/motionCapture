from hashlib import sha256
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from motioncapture import placement
from motioncapture.calibration import load_motion_rig
from motioncapture.devices import STANDARD_MODE
from motioncapture.layout import NAMES
from motioncapture.recording import Clip, load_clip
from motioncapture.setup_rig import SetupRig


def jpeg(image):
    return cv2.imencode(".jpg", image)[1].tobytes()


@pytest.fixture()
def scene():
    rng = np.random.default_rng(2026)
    image = cv2.resize(rng.integers(0, 256, (270, 480), dtype=np.uint8), (1920, 1080))
    static = jpeg(image)
    foreground = image.copy()
    foreground[250:, 780:1150] = 40
    shifted = jpeg(np.roll(image, 32, axis=1))
    blank = jpeg(np.zeros_like(image))
    return static, jpeg(foreground), shifted, blank


def test_fixed_background_distinguishes_motion_occlusion_and_camera_change(scene):
    static, foreground, shifted, blank = scene
    ref = placement.reference(static, foreground)
    assert ref and set(ref) == {"version", "size", "xy", "orb"}
    assert placement.compare(ref, foreground)["state"] == "stable"
    changed = placement.compare(ref, shifted)
    assert changed["state"] == "moved"
    assert changed["median_px"] == pytest.approx(32, abs=2)
    assert placement.reference(static, shifted) is None
    assert placement.compare(ref, blank)["state"] == "unknown"
    assert placement.compare(None, static)["state"] == "unknown"
    assert placement.compare({**ref, "orb": "invalid"}, static)["state"] == "unknown"


def test_preflight_never_overrides_moved_camera_and_legacy_needs_ack(scratch, scene):
    static, foreground, shifted, _ = scene
    setup = SetupRig(scratch)
    ident = {
        "devices": dict(zip(NAMES, "abcd")),
        "modes": dict.fromkeys(NAMES, STANDARD_MODE),
        "simulated": False,
        "fps": 30,
    }
    setup.candidate = ([], ident)
    setup.path = scratch / "test.rig.json"
    setup.path.write_bytes(b"test")
    setup.digest = sha256(b"test").hexdigest()
    rig = SimpleNamespace(identity=lambda: ident, latest=lambda name: (foreground, 0))
    with pytest.raises(ValueError, match="人工核实"):
        setup.check_placement(rig, confirmed=False)
    report = setup.check_placement(rig, confirmed=True)
    assert report["state"] == "unknown" and report["operator_confirmed"]
    ident["background"] = dict.fromkeys(NAMES, placement.reference(static, static))
    assert setup.check_placement(rig, confirmed=False)["state"] == "stable"
    rig.latest = lambda name: (shifted if name == "cam02" else static, 0)
    with pytest.raises(ValueError, match="cam02.*偏移"):
        setup.check_placement(rig, confirmed=True)
    assert setup.placement["state"] == "moved"
    assert "orb" not in str(setup.placement)
    setup.path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="发生变化"):
        setup.check_placement(rig, confirmed=True)


def test_moved_calibration_blocks_reconstruction_but_preserves_original(scratch, scene):
    static, foreground, shifted, _ = scene
    refs = dict.fromkeys(NAMES, placement.reference(static, static))
    take = scratch / "sample"
    with Clip(take, "motion", dict(zip(NAMES, "abcd")), background=refs) as clip:
        for name in NAMES:
            for i, image in enumerate([static, shifted if name == "cam03" else foreground, static]):
                stamp = i * 33_333_333
                clip.push(name, stamp, stamp, image)
    info = load_clip(take, "motion", decode=True)
    assert info["placement"]["state"] == "moved"
    assert info["placement"]["views"]["cam03"]["frame"] == 1
    assert all(d["frames"] == 3 for d in info["streams"].values())
    assert "orb" not in str(info)
    with pytest.raises(ValueError, match="机位发生偏移"):
        load_motion_rig(scratch / "unused", take)
