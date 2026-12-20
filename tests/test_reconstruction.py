"""Independent observations for multi-view and motion constrained reconstruction."""

from dataclasses import replace

import numpy as np
import pytest

from motioncapture.__main__ import parser
from motioncapture.analysis import motion_quality, reconstruct
from motioncapture.geometry import triangulate
from motioncapture.refine import view_consistency
from motioncapture.simulation import virtual_camera
from motioncapture.video import Track


def rig():
    return [
        replace(virtual_camera(i), distortion=np.array([-0.07, 0.012, 0.001, -0.003, 0]))
        for i in range(4)
    ]


def observations(cameras, xyz):
    return np.stack([np.column_stack((c.project(xyz), np.full(len(xyz), 0.8))) for c in cameras])


def test_projection_jacobian_in_world_coordinates():
    points = np.array([[0.23, 0.4, 1.3], [-0.1, -0.3, 0.6]])
    for c in rig():
        uv, jac = c.linearize(points)
        np.testing.assert_allclose(uv, c.project(points))
        for j, inc in enumerate(np.eye(3) * 1e-5):
            expected = (c.project(points + inc) - c.project(points - inc)) / 2e-5
            np.testing.assert_allclose(jac[:, :, j], expected, atol=1e-5)


def test_robust_triangulation_recovers_consensus_and_keeps_outliers_out():
    cameras = rig()
    rng = np.random.default_rng(56)
    truth = rng.uniform([-0.4, -0.4, 0.15], [0.4, 0.4, 1.7], size=(320, 3))
    obs = observations(cameras, truth)
    obs[..., :2] += rng.normal(0, 3.0, size=obs[..., :2].shape)
    obs[0, :100, :2] += [300, -240]
    obs[2:, 100:140, :] = np.nan
    obs[1, 100:140, 2] = 0.1
    result = triangulate(cameras, obs)
    assert not result.inliers[0, :100].any()
    assert not np.isfinite(result.xyz[100:140]).any()
    assert np.isfinite(result.xyz).all(1).sum() >= 275
    assert np.nanmedian(np.linalg.norm(result.xyz - truth, axis=1)) < 0.01


def moving_person(count=260, rate=30, noise=1.9, anatomy=False):
    rng = np.random.default_rng(876)
    cameras = rig()
    t = np.arange(count) / rate
    t[1::2] += 0.002
    phase = np.sin(t * 2 * np.pi * 0.8)
    xyz = np.full((count, 168 if anatomy else 133, 3), np.nan)
    for side, d in enumerate((-0.15, 0.15)):
        xyz[:, 5 + side] = [d * 1.25, 0, 1.42]
        xyz[:, 7 + side] = [d * 1.5, 0, 1.13]
        xyz[:, 9 + side] = [d * 1.5, 0, 0.88]
        xyz[:, 11 + side] = [d, 0, 0.96]
        theta = side * 0.2 + phase * 0.65
        xyz[:, 13 + side] = xyz[:, 11 + side] + np.column_stack(
            [np.zeros(count), 0.42 * np.sin(theta), -0.42 * np.cos(theta)]
        )
        xyz[:, 15 + side] = xyz[:, 13 + side] + [0, 0, -0.39]
    xyz[:, :, :2] += np.column_stack([0.15 * np.sin(t), 0.1 * np.cos(t)])[:, None, :]
    xyz[:, 17] = xyz[:, 15] + [0, 0.12, -0.065]
    xyz[:, 19] = xyz[:, 15] + [0, -0.07, -0.065]
    xyz[:, 91] = xyz[:, 9] + [0, 0, 0.018]
    if anatomy:
        xyz[:, 133] = xyz[:, 5] + [0.18, 0, -0.1]
    tracks = []
    for i, c in enumerate(cameras):
        p = np.ones_like(xyz)
        p[:, :, :2] = c.project(xyz).reshape(len(t), -1, 2)
        p[:, :, :2] += rng.normal(0, noise, p[:, :, :2].shape)
        if noise:
            # Ambiguous left hip under camera-specific detector bias.
            p[:, 11, :2] += np.array([[0, 4], [-16, -5], [12, 1], [-3, 0]])[i]
            p[i::9, 13, :2] += [85, -35]
            p[i::7, 6, :2] += [-75, 48]
        tracks.append(Track(c, t, p))
    return tracks, xyz


def test_motion_fit_has_valid_evidence_and_tracks_fast_motion():
    tracks, truth = moving_person()
    clocks = [(1, 0)] * 4
    base = reconstruct(tracks, clocks, method="classic")
    fit = reconstruct(tracks, clocks, method="joint")
    assert fit.optimization["method"] == "joint"
    assert fit.optimization["bones"]
    assert fit.frame_geometry is not None
    xyz = fit.geometry.xyz
    main = np.s_[:, 5:17]
    assert np.isfinite(xyz[main]).all(2).mean() > 0.99

    def error(x):
        return np.nanmean(np.linalg.norm(x[main] - truth[main], axis=2))

    assert error(xyz) < 0.92 * error(base.geometry.xyz)
    # Treat amplitude as a separate requirement: a frozen skeleton is stable too.
    assert np.isclose(np.ptp(xyz[:, 13, 1]), np.ptp(truth[:, 13, 1]), rtol=0.06)
    assert np.nanmax(np.abs(np.diff(xyz[:, 13, 1]))) < 0.10
    assert np.nanstd(np.linalg.norm(xyz[:, 13] - xyz[:, 11], axis=1)) < np.nanstd(
        np.linalg.norm(base.geometry.xyz[:, 13] - base.geometry.xyz[:, 11], axis=1)
    )
    assert_evidence(fit)


def assert_evidence(cap):
    xyz = cap.geometry.xyz
    used = cap.geometry.inliers
    valid = np.isfinite(xyz).all(2)
    assert np.array_equal(valid, used.sum(0) >= 2)
    err = np.zeros(valid.shape)
    for i, c in enumerate(cap.cameras):
        sel = used[i]
        assert c.usable(cap.observations[i][sel]).all()
        assert (xyz[sel] @ c.R[2] + c.t[2] > 0).all()
        if not sel.any():
            continue
        residual = c.project(xyz[sel]) - cap.observations[i][sel, :2]
        assert (np.linalg.norm(residual, axis=1) <= 12.000001).all()
        err[sel] += np.sum(residual**2, axis=1)
    np.testing.assert_allclose(
        cap.geometry.rms_px[valid], np.sqrt(err[valid] / used.sum(0)[valid]), atol=1e-6
    )
    assert np.all(cap.geometry.angle_deg[valid] >= 12)
    assert np.isnan(cap.geometry.rms_px[~valid]).all()
    assert np.isnan(cap.geometry.angle_deg[~valid]).all()


def test_holes_stay_missing_even_when_neighboring_bones_are_observed(scratch):
    tracks, _ = moving_person(count=65, anatomy=True)
    for tr in tracks[1:]:
        tr.points[13:18, 11] = np.nan
        tr.points[30, 13, 2] = 0.02
        tr.points[5:55, 133] = np.nan
    cap = reconstruct(tracks, [(1, 0)] * 4, method="joint")
    assert np.isnan(cap.geometry.xyz[13:18, 11]).all()
    assert np.isnan(cap.derived[13:18, 1]).all()
    assert np.isnan(cap.angles["left_knee_bend_deg"][30])
    assert np.isnan(cap.geometry.xyz[5:55, 133]).all()
    assert_evidence(cap)
    cap.save(scratch / "trial")
    with np.load(scratch / "trial/capture.npz", allow_pickle=False) as z:
        np.testing.assert_allclose(z["frame_xyz_m"], cap.frame_geometry.xyz, equal_nan=True)
        np.testing.assert_allclose(z["xyz_m"], cap.geometry.xyz, equal_nan=True)
        np.testing.assert_array_equal(z["frame_inliers"], cap.frame_geometry.inliers)
        np.testing.assert_allclose(z["observations_uv_score"], cap.observations, equal_nan=True)


def test_joint_refinement_respects_timestamp_gaps_and_cancellation():
    tracks, truth = moving_person(count=126)
    for tr in tracks:
        tr.time[60:] += 1.0
        tr.points[60:, :, :2] = tr.camera.project(truth[60:] + [0.7, 0, 0]).reshape(66, -1, 2)
    cap = reconstruct(tracks, [(1, 0)] * 4, method="joint")
    assert np.linalg.norm(cap.geometry.xyz[59, 11] - cap.geometry.xyz[60, 11]) > 0.6
    calls = []

    def check():
        calls.append(1)
        if len(calls) == 5:
            raise RuntimeError("stop requested")

    with pytest.raises(RuntimeError, match="stop requested"):
        reconstruct(tracks, [(1, 0)] * 4, method="joint", check=check)
    with pytest.raises(ValueError, match="reconstruction"):
        reconstruct(tracks, [(1, 0)] * 4, method="invalid")


def test_isolate_consistent_camera_disagreement_without_mutating_observations():
    tracks, _ = moving_person(count=35)
    tracks[1].points[:, 5:17, :2] += [180, -130]
    inputs = [tr.points.copy() for tr in tracks]
    cap = reconstruct(tracks, [(1, 0)] * 4)
    weights = cap.optimization["view_weights"]
    assert len(cap.optimization["view_pairs"]) == 6
    assert 0 < weights["cam02"] < 0.5
    assert all(w == 1 for name, w in weights.items() if name != "cam02")
    assert_evidence(cap)
    for tr, before in zip(tracks, inputs):
        np.testing.assert_array_equal(tr.points, before)
    # Two mismatched cameras do not establish which one is wrong.
    two, pairs = view_consistency(cap.cameras[:2], cap.observations[:2])
    np.testing.assert_array_equal(two, [1, 1])
    assert pairs == []
    with pytest.raises(ValueError, match="weight"):
        triangulate(cap.cameras, cap.observations[:, 0], view_weights=[1, 1, 0, np.nan])


def test_robust_stage_matches_standalone_and_is_independent_of_anatomy():
    tracks, _ = moving_person(count=52, anatomy=True)
    clocks = [(1, 0)] * 4
    core = [Track(tr.camera, tr.time, tr.points[:, :133]) for tr in tracks]
    joint = reconstruct(tracks, clocks)
    robust = reconstruct(core, clocks, method="robust")
    basic = reconstruct(core, clocks)
    assert robust.frame_geometry is None
    np.testing.assert_allclose(
        joint.frame_geometry.xyz[:, :133], robust.geometry.xyz, equal_nan=True
    )
    np.testing.assert_allclose(joint.geometry.xyz[:, :133], basic.geometry.xyz, equal_nan=True)
    np.testing.assert_array_equal(joint.geometry.inliers[:, :, :133], basic.geometry.inliers)
    # Camera order may change the reference clock, but on identical clocks the
    # physical result must be invariant to a slot permutation.
    shuffled = reconstruct([core[k] for k in (3, 1, 0, 2)], clocks)
    np.testing.assert_allclose(shuffled.geometry.xyz, basic.geometry.xyz, atol=1e-6, equal_nan=True)


def test_quality_never_counts_gaps_or_missing_samples_as_motion():
    tracks, _ = moving_person(count=16)
    for tr in tracks:
        tr.time[8:] += 1
        tr.points[5, 11] = np.nan
    fit = reconstruct(tracks, [(1, 0)] * 4)
    q = motion_quality(fit.time, fit.geometry)
    assert q["steps"] == 14 * 12 - 2
    assert q["hip_steps"] == q["knee_steps"] == 14 * 2 - 2
    assert fit.optimization["method"] == "joint"
    assert parser().parse_args(["demo"]).reconstruction == "joint"
    for method in ("classic", "robust", "joint"):
        cmd = parser().parse_args(["solve", "recording", "--host-time", "--reconstruction", method])
        assert cmd.reconstruction == method


def test_short_take_without_usable_bones_is_not_filled_in():
    tracks, _ = moving_person(count=5)
    for tr in tracks:
        tr.points[:, :, :] = np.nan
    empty = reconstruct(tracks, [(1, 0)] * 4)
    assert empty.optimization["bones"] == []
    assert not empty.geometry.inliers.any()
    assert np.isnan(empty.geometry.xyz).all()
    q = motion_quality(empty.time, empty.geometry)
    assert q["steps"] == 0 and q["knee_step_p95_deg"] is None


def test_leave_one_view_out_compares_the_same_observations(scratch):
    from tools.check_reconstruction import evaluate, load_tracks

    tracks, _ = moving_person(count=30)
    cap = reconstruct(tracks, [(1, 0)] * 4)
    cap.save(scratch / "result")
    reference = load_tracks(scratch / "result")
    assert reference[0].points.shape == (30, 23, 3)
    report = evaluate(reference)
    assert 0 < report["matched"] <= 30 * 4 * 12
    assert report["methods"]["joint"]["coverage"] == cap.coverage()["main_12"]
    for name in ("classic", "robust", "joint"):
        result = report["methods"][name]
        assert result["held_out_available"] >= report["matched"]
        assert 0 <= result["median_px"] <= result["p95_px"]
