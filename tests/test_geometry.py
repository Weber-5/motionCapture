import numpy as np
import pytest

from motioncapture.geometry import Camera, triangulate


def cameras():
    K = np.array([[1350, 0, 960], [0, 1350, 540], [0, 0, 1]])
    return [
        Camera(str(i), (1920, 1080), K, [-0.04, 0.03, 0.001, -0.002], np.eye(3), [-x, -y, 0])
        for i, (x, y) in enumerate([(-1, 0), (1, 0.15), (-0.25, 0.8), (0.7, -0.5)])
    ]


def observations(cams, xyz):
    return np.array([np.column_stack((cam.project(xyz), np.ones(len(xyz)))) for cam in cams])


def test_distorted_two_view_roundtrip():
    cams = cameras()[:2]
    points = np.array([[0.0, 0.1, 3.5], [-0.25, 0.25, 3.1]])
    result = triangulate(cams, observations(cams, points))
    np.testing.assert_allclose(result.xyz, points, atol=1e-7)
    assert result.inliers.all() and np.all(result.rms_px < 1e-4)
    np.testing.assert_allclose(cams[0].center, [-1, 0, 0])


def test_outliers_and_missing_evidence():
    cams = cameras()
    truth = np.array([[0.0, 0.1, 3.5], [0.35, 0.2, 3]])
    obs = observations(cams, truth)
    obs[0, 0, :2] += [230, -180]
    obs[:2, 1] = np.nan
    obs[2, 1, 2] = 0.05
    result = triangulate(cams, obs)
    np.testing.assert_allclose(result.xyz[0], truth[0], atol=1e-6)
    assert result.inliers[:, 0].tolist() == [False, True, True, True]
    assert np.isnan(result.xyz[1]).all() and np.isnan(result.rms_px[1])
    assert not result.inliers[:, 1].any()


def test_poor_geometry_is_missing():
    cams = cameras()[:2]
    points = np.array([[0, 0, 100], [0, 0, -3]])
    result = triangulate(cams, observations(cams, points))
    assert np.isnan(result.xyz).all()
    assert not result.inliers.any()
    with pytest.raises(ValueError):
        triangulate(cams[:1], observations(cams[:1], points))


def test_coincident_centers_and_inconsistent_views():
    cams = cameras()[:2]
    points = np.array([[0, 0, 3.3]])
    obs = observations(cams, points)
    assert np.isnan(triangulate([cams[0]] * 2, obs[[0, 0]]).xyz).all()
    obs[1, :, 1] += 100
    assert np.isnan(triangulate(cams, obs).xyz).all()


def test_bad_rotation_rejected():
    with pytest.raises(ValueError, match="proper rotation"):
        Camera("x", (800, 600), np.eye(3), np.zeros(5), -np.eye(3), np.ones(3))


def test_points_outside_the_sensor_are_not_observations():
    cams = cameras()[:2]
    obs = observations(cams, [[1.6, 0.1, 3]])
    assert not cams[0].usable(obs[0])[0]
    assert np.isnan(triangulate(cams, obs).xyz).all()
