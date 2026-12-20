"""A take without a light must use measured arrival times and report its limitations."""

from copy import deepcopy

import numpy as np
import pytest

from motioncapture import workflow
from motioncapture.__main__ import parser
from motioncapture.devices import STANDARD_MODE
from motioncapture.layout import NAMES
from motioncapture.recording import NS
from motioncapture.studio import Station
from motioncapture.sync import correct_frames, review_host, review_take


def timestamps_fixture(root, duration, rates, offsets):
    info = {"streams": {}, "modes": dict.fromkeys(NAMES, STANDARD_MODE), "simulated": True}
    seconds = np.arange(30 * duration + 1) / 30
    for index, (slot, rate, offset) in enumerate(zip(NAMES, rates, offsets)):
        # Different camera epochs. A scheduling spike must not shift the whole take.
        source = np.rint((seconds + 100 * index) * NS).astype(np.int64)
        host = np.rint((90000 + seconds * rate + offset) * NS).astype(np.int64)
        host[0] += 18_000_000
        root.joinpath(slot).mkdir()
        np.savetxt(
            root / slot / "motion.timestamps.csv",
            np.column_stack((source, host)),
            header="source_ns,host_ns",
            comments="",
            fmt="%d",
            delimiter=",",
        )
        info["streams"][slot] = {"duration_s": duration, "host_start_ns": int(host[0])}
    return info


@pytest.mark.parametrize("duration,rates", [(6, [1] * 4), (45, [1.001, 0.999, 1.0, 1.0005])])
def test_arrival_clocks_overlap_and_manual_override(scratch, duration, rates):
    offsets = np.array([0, 0.12, -0.05, 0.07])
    info = timestamps_fixture(scratch, duration, rates, offsets)
    review = review_take(scratch, info)
    timing = review["timing"]
    assert review["method"] == "host"
    assert timing["warning"] and timing["check_residual_ms"] is None
    assert not timing["events_s"] and not review["automatic"]["errors"]
    expected = np.column_stack((rates[0] / np.asarray(rates), -offsets / rates))
    np.testing.assert_allclose(timing["clocks"], expected, atol=1e-8)
    np.testing.assert_allclose(
        timing["overlap_s"],
        [max(offsets) / rates[0], min(duration * np.asarray(rates) + offsets) / rates[0]],
        atol=1e-8,
    )
    corrected = correct_frames(scratch, info, review, {n: [15, 120] for n in NAMES})
    assert corrected["method"] == "manual" and corrected["timing"]["events_s"]["cam01"] == [0.5, 4]
    assert review["method"] == "host" and review["manual"] is None


def test_sync_fails_when_no_common_time_and_does_not_fake_identity(scratch):
    info = timestamps_fixture(scratch, 3, [1] * 4, [0, 0, 0, 5])
    review = review_take(scratch, info)
    assert review["timing"] is None
    assert "overlap" in review["automatic"]["errors"]["sync"]


def test_recheck_host_clocks_before_solve_and_preserve_failed_scan(scratch, monkeypatch):
    info = timestamps_fixture(scratch, 4, [1] * 4, [0, 0, 0.1, 0.2])
    rig = scratch / "rig.json"
    rig.write_text("{}")
    monkeypatch.setattr(workflow, "load_motion_rig", lambda *_: ([], info))
    failed = {"automatic": {"edges": {}, "errors": {"cam04": "weak"}, "timing": None}}
    review = review_host(scratch, info, failed)
    assert review["automatic"] == failed["automatic"]
    via_cli = workflow.local_inputs(scratch, rig, host_time=True)
    via_ui = workflow.local_inputs(scratch, rig, review=review, expected=info)
    np.testing.assert_allclose(via_cli.clocks, via_ui.clocks)
    changed = deepcopy(review)
    changed["timing"]["clocks"][1][1] = 0.8
    with pytest.raises(ValueError, match="不一致"):
        workflow.local_inputs(scratch, rig, review=changed)


def test_no_led_start_ignores_old_markers_and_rejects_incomplete_opt_in(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    station = Station(scratch, simulate=True)
    calls = []
    monkeypatch.setattr(station.rig, "start", lambda *args, **kw: calls.append(kw))
    try:
        station.rois["cam01"] = [30, 40]
        with pytest.raises(ValueError, match="四路 LED"):
            station.action({"op": "start", "stage": "motion", "use_led": True})
        station.rois = {n: [30, 40] for n in NAMES}
        for options in ({}, {"use_led": False}, {"use_led": True}):
            station.action({"op": "start", "stage": "motion", **options})
        assert [c["rois"] for c in calls] == [None, None, station.rois]
    finally:
        station.close()


def test_explicit_host_time_flags():
    for command in ("sync", "solve"):
        assert parser().parse_args([command, "take", "--host-time"]).host_time
        with pytest.raises(SystemExit):
            parser().parse_args([command, "take", "--host-time", "--events", "cam01=1,4"])
