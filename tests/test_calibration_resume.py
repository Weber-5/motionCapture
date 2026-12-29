"""Calibration drafts and auto capture tested with synthetic data only."""

import json
from hashlib import sha256

import cv2
import numpy as np
import pytest

from motioncapture import calibration as cal
from motioncapture import sweep
from motioncapture.devices import VIRTUAL
from motioncapture.layout import NAMES
from motioncapture.recording import MANIFEST, Clip
from motioncapture.simulation import CORNERS, board_frame, lens_frame, virtual_camera
from motioncapture.studio import Station


def _write_lenses(path, ranges):
    devices = {name: d.id for name, d in zip(NAMES, VIRTUAL)}
    with Clip(path, "intrinsics", devices, simulated=True) as clip:
        for i, name in enumerate(NAMES):
            for j, pose in enumerate(ranges[name]):
                jpeg = cv2.imencode(".jpg", lens_frame(virtual_camera(i), pose))[1].tobytes()
                for frame in range(j * 6, j * 6 + 6):
                    time = round(frame * 1e9 / 30)
                    clip.push(name, time, time, jpeg)


def test_offline_history_preserves_success_and_only_adds_unique_missing_views(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    station = Station(scratch, True)
    try:
        first, second = station.takes / "first", station.takes / "second"
        _write_lenses(first, {**dict.fromkeys(NAMES, range(15)), "cam04": range(7)})
        _write_lenses(second, dict.fromkeys(NAMES, range(5, 16)))
        station.library.refresh()
        assert station.snapshot()["lens_takes"] == ["second", "first"]
        with pytest.raises(ValueError, match="录像"):
            station.library.lens_take("../first")
        cmd = {"op": "load-lens-take", "square_mm": 45, "name": "first"}
        station.action(cmd)
        station.thread.join(20)
        draft = station.calibration.draft
        assert draft and set(draft.errors) == {"cam04"}, station.notice
        assert not station.calibration.lenses
        assert len(draft.observations["cam04"]) == 7
        assert not station.rig.views
        before = sha256((first / MANIFEST).read_bytes()).digest()
        add = dict(cmd, name="second", supplement="missing")
        with pytest.raises(ValueError, match="格长"):
            station.action(dict(add, square_mm=42))
        with pytest.raises(ValueError, match="已经加入"):
            sweep.collect_lenses(first, 45, previous=draft)
        station.action(add)
        station.thread.join(20)
        final = station.calibration.draft
        assert station.calibration.lenses, station.notice
        assert final.sources == ("first", "second")
        assert len(final.observations["cam04"]) == 16
        assert len(draft.observations["cam04"]) == 7
        assert all(final.lenses[n] is draft.lenses[n] for n in NAMES[:3])
        assert sha256((first / MANIFEST).read_bytes()).digest() == before
        assert not list(station.calibration.root.iterdir())

        manifest = second / MANIFEST
        data = json.loads(manifest.read_bytes())
        data["devices"]["cam03"] = "different"
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(ValueError, match="bindings"):
            sweep.collect_lenses(second, 45, previous=draft)
    finally:
        station.close()


def test_stationary_print_does_not_hide_moving_copy_with_same_ids():
    detector = sweep.Detector()
    fixed = cal.BOARD.generateImage((400, 300))
    gray = np.full((1080, 1920), 220, np.uint8)
    gray[720:1020, 710:1110] = fixed
    for _ in range(10):
        detector.remember(*detector.markers(gray))
    assert detector.detect(gray) is None
    gray[80:380, 700:1100] = fixed
    found = detector.detect(gray)
    assert found is not None and len(found[0]) >= 30 and found[1][:, 1].max() < 380


def test_floor_preview_rejects_wrong_direction_before_start():
    truth = virtual_camera(0)
    params = truth.K, truth.distortion
    frame = board_frame(truth.project(CORNERS * [2, -2, 2]))
    jpeg = cv2.imencode(".jpg", frame)[1].tobytes()
    good = cal.board_outline(jpeg, params, floor_slot="cam01")
    assert len(good["points"]) >= 10 and not good.get("warning")
    bad = cal.board_outline(jpeg, params, floor_slot="cam04")
    assert "方向" in bad["warning"] and "points" not in bad


def test_unstable_focal_length_is_detected_despite_low_fitting_error(monkeypatch):
    truth = virtual_camera(0)
    lens = cal.Lens(truth.size, truth.K, truth.distortion, {})
    values = iter([1.0, 1.0, 0.6, 1.0, 1.1])
    monkeypatch.setattr(
        cal, "estimate_lens", lambda *args: (0.1, truth.K * next(values), truth.distortion, 33)
    )
    assert sweep.focal_spread(list(range(15)), 45, lens) == pytest.approx(0.5)
