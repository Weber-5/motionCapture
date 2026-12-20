import numpy as np

from motioncapture.analysis import Capture, initialize
from motioncapture.geometry import Reconstruction


def neutral_motion():
    t = np.arange(270) / 30
    xyz = np.full((len(t), 133, 3), np.nan)
    for offset, side in enumerate([-1, 1]):
        xyz[:, 5 + offset] = [side * 0.20, 0, 1.5]
        xyz[:, 7 + offset] = [side * 0.20, 0, 1.2]
        xyz[:, 9 + offset] = [side * 0.20, 0, 0.95]
        xyz[t >= 4, 7 + offset] = [side * 0.38, 0, 1.26]
        xyz[t >= 4, 9 + offset] = [side * 0.53, 0, 1.06]
        xyz[:, 11 + offset] = [side * 0.14, 0, 1.0]
        xyz[:, 13 + offset] = [side * 0.14, 0, 0.55]
        xyz[:, 15 + offset] = [side * 0.14, 0, 0.1]
    good = np.isfinite(xyz[..., 0])
    g = Reconstruction(xyz, np.repeat(good[None], 4, 0), np.zeros_like(good), np.zeros_like(good))
    return Capture(t, None, [], g, {})


def test_initialization_keeps_world_coordinates_and_joint_angles():
    result = neutral_motion()
    raw = result.geometry.xyz.copy()
    report = initialize(result, first_flash_s=1)
    assert report["status"] == "ready"
    assert report["segment_lengths_m"]["right_thigh"] == 0.45
    assert report["neutral_bend_deg"]["left_knee"] == 0
    np.testing.assert_allclose(report["pelvis_center_m"], [0, 0, 1])
    np.testing.assert_array_equal(raw, result.geometry.xyz)
    result.geometry.xyz[:, :, 0] += result.time[:, None] * 0.2
    assert initialize(result, 1)["status"] == "review"


def test_missing_joint_or_missing_a_pose_cannot_pass_initialization():
    result = neutral_motion()
    result.geometry.xyz[:, 5:11] = result.geometry.xyz[0, 5:11]
    assert initialize(result, 1)["status"] == "review"
    result.geometry.xyz[:, 13] = np.nan
    assert initialize(result, 1)["status"] == "insufficient"
    assert initialize(neutral_motion(), 8)["status"] == "insufficient"


def test_delayed_poses_have_measured_nonoverlapping_windows_and_fixed_diagnostics():
    result = neutral_motion()
    result.time = result.time + 2.15 + 0.001 * np.sin(result.time * 9)
    report = initialize(result, 0)
    assert report["status"] == "ready"
    assert report["guide_windows"]["neutral"] is None
    a, b = report["windows"].values()
    assert a["end_s"] < b["start_s"] and b["start_s"] >= 6.1
    assert a["end_frame"] < b["start_frame"] and a["frames"] >= 48
    assert a["min_visibility"] == 1.0 and b["p90_displacement_m"] < 1e-4
    assert len(report["segment_lengths_m"]) == 8
    assert max(report["neutral_bend_deg"].values()) == 0


def test_reject_reversed_postures_forward_reach_unilateral_and_extreme_motion():
    for mode in ("reverse", "forward", "one-side", "move", "stationary-a", "relocate"):
        result = neutral_motion()
        xyz = result.geometry.xyz
        if mode == "reverse":
            xyz[:] = xyz[::-1].copy()
        elif mode == "forward":
            xyz[120:, 9:11, 0] = [-0.2, 0.2]
            xyz[120:, 9:11, 1] = 0.5
        elif mode == "one-side":
            xyz[120:, [8, 10]] = xyz[0, [8, 10]]
        elif mode == "move":
            xyz[:, 10, 0] += np.sin(result.time * 7) * 0.3
        elif mode == "relocate":
            xyz[120:, :, 1] += 0.8
        else:
            xyz[:] = xyz[-1]
        result = initialize(result, 0)
        assert result["status"] == "review", mode
        assert "segment_lengths_m" not in result and "pelvis_center_m" not in result


def test_only_supported_observations_contribute_and_gaps_cannot_make_a_hold():
    result = neutral_motion()
    result.geometry.inliers[1:, :, 13] = False
    assert initialize(result, 0)["status"] == "insufficient"
    result = neutral_motion()
    result.time = result.time + np.floor(result.time / 1.4) * 0.35
    assert initialize(result, 0)["status"] == "insufficient"
    result = neutral_motion()
    result.geometry.xyz[:, 7] = result.geometry.xyz[:, 5]
    assert initialize(result, 0)["status"] == "insufficient"
    assert initialize(neutral_motion(), float("nan"))["status"] == "insufficient"
