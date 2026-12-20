"""Independent synthetic projections, clocks and adverse motion cases."""

import json
from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from motioncapture import workflow
from motioncapture.__main__ import parser
from motioncapture.layout import NAMES
from motioncapture.motion_sync import refine_motion_clocks
from motioncapture.simulation import virtual_camera
from motioncapture.sync import motion_timing
from motioncapture.video import Track

DELAYS = np.array([0, 0.049, -0.034, 0.081])


def scenario(delays=DELAYS, duration=10, failure=None):
    rng = np.random.default_rng(3201)
    clocks = np.array([[1, 0], [0.999, 0.021], [1.0015, -0.042], [1, -0.018]])
    tracks = []
    for i, (a, b) in enumerate(clocks):
        cam = virtual_camera(i)
        stamps = np.arange(0, duration, 1 / (30 if i % 2 else 30000 / 1001))
        stamps = stamps + 0.0002 * np.sin(stamps * 31)
        delay = delays[i]
        if failure == "inconsistent" and i == 3:
            delay = np.where(stamps > duration / 2, -0.14, delay)
        t = ((stamps - b) / a - delay)[:, None]
        if failure == "static":
            t *= 0
        elif failure == "one-burst":
            t = np.minimum(t, duration * 0.28)
        j = np.arange(133, dtype=float)[None]
        coordinates = np.stack(
            [
                0.27 * np.sin(5.7 * t + j) + 0.10 * np.cos(3.5 * t - j),
                0.22 * np.cos(4.1 * t - 0.7 * j),
                1.2 + 0.34 * np.sin(4.7 * t + j * 0.17) + 0.14 * np.sin(8.3 * t),
            ],
            axis=-1,
        )
        obs = np.ones_like(coordinates)
        obs[..., :2] = cam.project(coordinates).reshape(len(t), -1, 2)
        obs[..., :2] += rng.normal(scale=0.35, size=obs[..., :2].shape)
        if i == 3 and failure == "missing":
            obs[:, 5:17] = np.nan
        if i == 3 and failure == "moved":
            obs[:, 5:17, :2] += 150
        tracks.append(Track(cam, stamps, obs))
    return tracks, clocks


@pytest.mark.parametrize("duration", [10, 48])
def test_recovers_bidirectional_delays_without_changing_clock_rates(duration):
    tracks, clocks = scenario(duration=duration)
    saved = clocks.copy()
    frames = tracks[1].time.copy()
    corrected, evidence = refine_motion_clocks(tracks, clocks)
    assert evidence["applied"], evidence
    assert len(evidence["pairs"]) == 6
    assert evidence["check_motion_px"][1] < evidence["check_motion_px"][0] * 0.3
    np.testing.assert_allclose(corrected[:, 1], saved[:, 1] + DELAYS * saved[:, 0], atol=0.005)
    np.testing.assert_array_equal(corrected[:, 0], saved[:, 0])
    np.testing.assert_array_equal(clocks, saved)
    np.testing.assert_array_equal(tracks[1].time, frames)
    json.dumps(evidence, allow_nan=False)


@pytest.mark.parametrize(
    "kind", ["static", "one-burst", "missing", "inconsistent", "moved", "short", "aligned"]
)
def test_no_correction_without_independent_motion_confirmation(kind):
    tracks, clocks = scenario(
        np.zeros(4) if kind == "aligned" else DELAYS,
        duration=2 if kind == "short" else 10,
        failure=kind,
    )
    corrected, evidence = refine_motion_clocks(tracks, clocks)
    assert not evidence["applied"], evidence
    assert evidence["reason"] and not any(evidence["offsets_ms"].values())
    np.testing.assert_array_equal(corrected, clocks)


def test_pose_timing_does_not_replace_other_timing_modes_or_mutate_the_review():
    tracks, clocks = scenario()
    info, review = _review(tracks, clocks)
    before = deepcopy(review)
    adjusted = motion_timing(tracks, review, info)
    assert adjusted["method"] == "motion"
    assert adjusted["host_timing"] == before["timing"]
    assert adjusted["timing"]["check_residual_ms"] is None
    assert adjusted["timing"]["overlap_s"][1] < tracks[0].time[-1]
    assert review == before
    for method in ("manual", "led"):
        with pytest.raises(ValueError, match="电脑时间"):
            motion_timing(tracks, {**review, "method": method}, info)
    assert parser().parse_args(["solve", "take", "--motion-sync"]).motion_sync
    with pytest.raises(SystemExit):
        parser().parse_args(["solve", "take", "--motion-sync", "--led"])


def _review(tracks, clocks):
    info = {"streams": {n: {"duration_s": float(tr.time[-1])} for n, tr in zip(NAMES, tracks)}}
    review = {
        "method": "host",
        "timing": {
            "clocks": clocks.tolist(),
            "frame_ms": 33.3333,
            "camera_order": list(NAMES),
            "check_residual_ms": None,
            "warning": "coarse",
            "mapping": {n: {"a": float(a), "b_s": float(b)} for n, (a, b) in zip(NAMES, clocks)},
        },
    }
    return info, review


def test_solve_writes_consistent_corrected_times_and_keeps_originals(scratch, monkeypatch):
    tracks, clocks = scenario(duration=4)
    info, review = _review(tracks, clocks)
    cameras = [t.camera for t in tracks]
    inputs = workflow.Inputs(
        cameras, list(NAMES), clocks, "simulated", "hash", "test", review, info
    )
    monkeypatch.setattr(workflow, "checked_models", lambda _: {})
    monkeypatch.setattr(workflow, "_network", lambda *_: SimpleNamespace(provider="test"))
    monkeypatch.setattr(
        workflow, "infer_track", lambda cam, *a, **kw: tracks[NAMES.index(cam.name)]
    )
    output = scratch / "motion"
    metrics = workflow.process(inputs, output, motion_sync=True, reconstruction="classic")
    assert metrics["timing_method"] == "motion"
    timing = json.loads((output / "timing.json").read_text("utf-8"))
    assert timing["host_timing"] == review["timing"] and timing["motion_sync"]["applied"]
    with np.load(output / "capture.npz", allow_pickle=False) as z:
        np.testing.assert_array_equal(z["clock_rate_offset_s"], timing["timing"]["clocks"])
        np.testing.assert_array_equal(z["clock_rate_offset_s"], list(metrics["clocks"].values()))
        for i, (a, b) in enumerate(z["clock_rate_offset_s"]):
            np.testing.assert_array_equal(z[f"source_time_s_{i}"], tracks[i].time)
            np.testing.assert_allclose(z["aligned_camera_time_s"][i], z["time_s"] * a + b)
