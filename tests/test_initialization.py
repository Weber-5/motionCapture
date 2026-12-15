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
