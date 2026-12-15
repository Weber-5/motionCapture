"""Independent PTS, packet seeking and timing evidence for the operator workflow."""

import cv2
import numpy as np
import pytest

from motioncapture.layout import NAMES
from motioncapture.recording import Clip, load_clip
from motioncapture.simulation import virtual_camera
from motioncapture.sync import CheckFailed, correct_frames, review_led, synchronize, usb_timing
from motioncapture.video import Track, align, recorded_frame


def test_cam01_reference_independent_of_input_order_and_true_overlap():
    times = np.arange(150) / 30
    rates = [1, 1.001, 0.999, 1.0003]
    offsets = [0, 0.12, -0.21, 0.09]
    events = {}
    tracks = []
    for i, (name, rate, d) in enumerate(zip(NAMES, rates, offsets)):
        events[name] = [rate * t + d for t in (0.8, 3.8)]
        observations = np.ones((150, 1, 3))
        observations[:, 0, 0] = (times - d) / rate
        keep = np.arange(150) != 45 if i == 2 else np.ones(150, bool)
        tracks.append(Track(virtual_camera(i), times[keep], observations[keep]))
    info = {
        "modes": {"cam01": {"rate": [30, 1]}},
        "streams": {key: {"duration_s": float(times[-1])} for key in NAMES},
    }
    timing = usb_timing(info, dict(reversed(list(events.items()))))
    assert timing["reference"] == "cam01" and timing["camera_order"] == list(NAMES)
    np.testing.assert_allclose(timing["clocks"], np.column_stack((rates, offsets)), atol=1e-8)
    t, aligned = align(tracks, timing["clocks"])
    lo, hi = timing["overlap_s"]
    assert t[0] >= lo and t[-1] <= hi and 0 <= t[0] - lo < 1 / 30 and 0 <= hi - t[-1] < 1 / 30
    missing = np.isnan(aligned[2, :, 0, 0])
    assert missing.any()
    np.testing.assert_allclose(aligned[2, ~missing, 0, 0], t[~missing], atol=1e-8)
    assert timing["check_residual_ms"] is None
    with pytest.raises(CheckFailed) as failure:
        synchronize({"cam02": [0.5, 3.2, 6.5], "cam01": [0.5, 3.0, 6.5]})
    assert failure.value.report["check_residual_ms"] == [0, 200]
    with pytest.raises(ValueError, match="two seconds"):
        synchronize({"cam02": [0.5, 1.1, 6.5], "cam01": [0.5, 1.1, 6.5]})


def test_usb_encoded_edges_seek_and_manual_evidence(scratch):
    path = scratch / "take"
    center = (113, 155)
    off = np.full((1080, 1920, 3), 30, np.uint8)
    on = off.copy()
    cv2.circle(on, center, 9, (245, 245, 245), -1)
    packets = [cv2.imencode(".jpg", img)[1].tobytes() for img in (off, on)]
    with Clip(
        path, "motion", dict(zip(NAMES, "abcd")), simulated=True, rois=dict.fromkeys(NAMES, center)
    ) as clip:
        for i, name in enumerate(NAMES):
            for k in range(165):
                lit = any(j + i <= k < j + i + 9 for j in (15, 75, 135))
                ns = round(k * 1e9 / 30)
                clip.push(name, ns + 9_000_000, ns + 80_000_000, packets[int(lit)])
    info = load_clip(path, "motion")
    auto = review_led(path, info)
    assert auto["method"] == "led" and auto["timing"]["check_residual_ms"] == [0, 0, 0, 0]
    edge = auto["automatic"]["edges"]["cam02"][0]
    assert edge["before_frame"] == 15 and edge["after_frame"] == 16
    assert edge["before_s"] == 0.5 and edge["midpoint_s"] == pytest.approx(15.5 / 30)
    for frame in (0, 1, 15, 16, 60, 164):
        t, packet = recorded_frame(path / "cam02" / "motion.mkv", frame)
        assert t == pytest.approx(frame / 30, abs=1e-8)
        assert packet == packets[int(frame == 16)]
    choices = {n: [15 + i, 135 + i] for i, n in enumerate(NAMES)}
    corrected = correct_frames(path, info, auto, choices)
    assert auto["manual"] is None and corrected["automatic"] == auto["automatic"]
    assert corrected["timing"]["check_residual_ms"] is None
    assert corrected["manual"]["events_s"]["cam01"] == [0.5, 4.5]
    with pytest.raises(ValueError, match="cam02"):
        correct_frames(path, info, auto, {**choices, "cam02": [0, 165]})
    blocked = review_led(path, {**info, "led_rois": {}})
    assert blocked["timing"] is None and set(blocked["automatic"]["errors"]) == set(NAMES)
    assert correct_frames(path, info, blocked, choices)["timing"]


def test_row_delay_interpolation_preserves_gap_and_exact_endpoint():
    t = np.array([0, 1, 2, 5, 6]) / 30
    points = np.ones((5, 1, 3))
    points[:, :, 1] = 1079
    corrected = Track(virtual_camera(0), t, points, readout_ms=12, reference_row=0)
    sample = corrected.sample([0, t[2] + 0.012, 0.12, t[3] + 0.012, t[4] + 0.015])
    assert np.isfinite(sample).all(axis=(1, 2)).tolist() == [False, True, False, True, False]
    with pytest.raises(ValueError, match="readout"):
        Track(virtual_camera(0), t, points, readout_ms=np.nan)
