import csv
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
import pytest

from motioncapture.__main__ import _clocks, parser
from motioncapture.analysis import bend, event_clocks, reconstruct
from motioncapture.calibration import BOARD, board_svg, floor_pose, load_rig, save_rig
from motioncapture.geometry import Camera
from motioncapture.refine import leave_one_out, refine_rotations
from motioncapture.review import write_review
from motioncapture.video import Track, align


@pytest.fixture
def scratch():
    with TemporaryDirectory(prefix="mocap-") as folder:
        yield Path(folder)


def rig():
    cams = []
    for azimuth in [-35, 35, 125, -135]:
        angle = np.deg2rad(azimuth)
        center = np.array([3 * np.sin(angle), -3 * np.cos(angle), 1.25])
        f = np.array([0.0, 0.0, 0.9]) - center
        f /= np.linalg.norm(f)
        right = np.cross(f, [0, 0, 1])
        right /= np.linalg.norm(right)
        R = np.stack([right, np.cross(f, right), f])
        cams.append(
            Camera(
                f"cam{len(cams)}",
                (1080, 1920),
                [[1580, 0, 540], [0, 1580, 960], [0, 0, 1]],
                [-0.03, 0.02, 0.0004, -0.0003],
                R,
                -R @ center,
            )
        )
    return cams


def test_floor_coherent_units_and_world_axes(scratch):
    board = BOARD.getChessboardCorners().astype(float)
    world = (board - [0.18, 0.135, 0]) * [2, -2, 2]
    recovered = []
    for cam in rig():
        pixels = cam.project(world)
        error, fit = floor_pose(cam.name, cam.size, cam.K, cam.distortion, board, pixels, 90)
        assert error < 1e-5
        np.testing.assert_allclose(fit.center, cam.center, atol=1e-5)
        np.testing.assert_allclose(fit.R, cam.R, atol=1e-5)
        recovered.append(fit)
    path = scratch / "session.rig.json"
    save_rig(path, recovered)
    for source, restored in zip(recovered, load_rig(path)):
        np.testing.assert_allclose(source.center, restored.center)
    with pytest.raises(FileExistsError):
        save_rig(path, recovered)


def test_targets_and_help():
    assert 'width="420mm"' in board_svg() and 'width="840mm"' in board_svg(floor=True)
    assert "print at 100%" in parser().format_help()


def test_event_offset_drift_and_mixed_rate():
    a, b = rig()[:2]
    times = np.arange(8) / 60
    second = np.arange(5) / 30

    def signal(t):
        return np.column_stack((2 * t, 1 - t, np.ones(len(t))))[:, None, :]

    tracks = [Track(a, times, signal(times)), Track(b, 0.05 + second * 1.001, signal(second))]
    clocks = event_clocks([[0, 0.1], [0.05, 0.1501]])
    np.testing.assert_allclose(clocks, [[1, 0], [1.001, 0.05]])
    np.testing.assert_allclose(_clocks(tracks, ["cam1=0.05,0.1501", "cam0=0,0.1"]), clocks)
    with pytest.raises(ValueError, match="outside"):
        _clocks(tracks, ["cam1=0.05,5", "cam0=0,0.1"])
    time, pts = align(tracks, clocks)
    np.testing.assert_allclose(time, times)
    np.testing.assert_allclose(pts[0], pts[1], atol=1e-8)
    with pytest.raises(ValueError, match="no usable overlap"):
        align(tracks, [[1, 0], [1, 5]])
    with pytest.raises(ValueError):
        event_clocks([[0, 1], [0, 0]])


def test_skips_dropped_frame_gaps_and_endpoints():
    p = np.ones((5, 1, 3))
    p[1] = np.nan
    track = Track(rig()[0], [0, 1, 2, 5, 6], p)
    samples = track.sample([-1, 0, 1.5, 2, 3, 4, 5, 7])
    assert np.isfinite(samples).all(axis=(1, 2)).tolist() == [
        False,
        True,
        False,
        True,
        False,
        False,
        True,
        False,
    ]
    with pytest.raises(ValueError, match="increasing"):
        Track(track.camera, [0, 1, 1, 3, 4], p)


def test_unsigned_bend():
    xyz = np.array(
        [[[0.0, 0, 0], [1, 0, 0], c] for c in ([2, 0, 0], [1, 1, 0], [1, 0, 0], [np.nan, 0, 0])]
    )
    np.testing.assert_allclose(bend(xyz, (0, 1, 2)), [0, 90, np.nan, np.nan], equal_nan=True)


def test_rotation_refinement_keeps_centers_and_generalizes():
    cams = rig()
    rng = np.random.default_rng(214)
    truth = rng.uniform([-0.6, -0.6, 0.1], [0.6, 0.6, 1.8], (250, 3))
    obs = np.stack([np.column_stack((c.project(truth), np.ones(len(truth)))) for c in cams])
    drifted = []
    for c in cams:
        r = cv2.Rodrigues(rng.uniform(-0.008, 0.008, 3))[0] @ c.R
        drifted.append(replace(c, R=r, t=-r @ c.center))
    before = leave_one_out(drifted, obs[:, 150:])
    fitted, degrees = refine_rotations(drifted, obs[:, :150])
    after = leave_one_out(fitted, obs[:, 150:])
    np.testing.assert_allclose([c.center for c in fitted], [c.center for c in cams], atol=1e-8)
    assert 0 < np.max(degrees) < 2
    assert np.nanmedian(after) < 0.1 * np.nanmedian(before)
    with pytest.raises(ValueError):
        refine_rotations(cams[:2], obs[:2])
    with pytest.raises(ValueError):
        refine_rotations(cams, np.zeros_like(obs))


def test_full_pipeline_and_export(scratch):
    cams = rig()[:2]
    time = np.arange(67) / 60
    rng = np.random.default_rng(4123)
    truth = rng.uniform([-0.4, -0.4, 0.2], [0.4, 0.4, 1.7], (len(time), 133, 3))
    tracks = []
    for cam in cams:
        obs = np.ones_like(truth)
        obs[..., :2] = cam.project(truth).reshape(len(time), 133, 2)
        tracks.append(Track(cam, time, obs))
    tracks[1].points[2, 13] = np.nan
    truth[2, 13] = np.nan
    cap = reconstruct(tracks, [(1, 0), (1, 0)])
    np.testing.assert_allclose(cap.geometry.xyz, truth, atol=1e-6, equal_nan=True)
    assert cap.coverage()["main_12"]["views_ge_2"] < 1
    assert cap.compare_views()["complete_12_point_frames"]["cam0+cam1"] == 66
    dest = scratch / "out"
    cap.save(dest)
    with np.load(dest / "capture.npz", allow_pickle=False) as data:
        np.testing.assert_allclose(data["xyz_m"], truth, atol=1e-6, equal_nan=True)
    with (dest / "angles.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
        assert len(rows) == len(time) and rows[2]["left_knee_bend_deg"] == ""
    with pytest.raises(FileExistsError):
        cap.save(dest)


def test_offline_player_and_marker_export(scratch):
    cameras = rig()[:2]
    cameras[0].name = "cam</script><img>"
    rng = np.random.default_rng(1234)
    xyz = rng.uniform([-0.4, -0.4, 0.2], [0.4, 0.4, 1.7], (3, 168, 3))
    tracks = []
    for c in cameras:
        pts = np.ones_like(xyz)
        pts[..., :2] = c.project(xyz).reshape(3, 168, 2)
        pts[0, 7] = np.nan
        tracks.append(Track(c, [0, 0.03, 0.05], pts))
    result = reconstruct(tracks, [(1, 0)] * 2)
    target = scratch / "review.html"
    write_review(result, target)
    text = target.read_text(encoding="utf-8")
    assert "cam</script>" not in text and "connect-src 'none'" in text
    payload = text.split('<script id="mc-payload" type="application/json">')[1].split("</script>")[
        0
    ]
    data = json.loads(payload)
    assert data["anatomy"] and len(data["frames"]) == 3
    assert len(data["frames"][0]["p"]) == 300
    assert data["frames"][0]["n"][7] == 0
    assert data["frames"][0]["a"][2] == -999999
    folder = scratch / "data"
    result.save(folder)
    with (folder / "markers.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
        assert len(rows) == 35 * 3
        assert rows[0]["synthpose_marker"] == "sternum"
        assert rows[-1]["synthpose_marker"] == "T6"
        np.testing.assert_allclose(float(rows[0]["x_m"]), xyz[0, 133, 0], rtol=1e-6)
