import json

import cv2
import numpy as np
import pytest

from motioncapture.calibration import calibrate_usb, load_rig
from motioncapture.geometry import triangulate
from motioncapture.layout import NAMES
from motioncapture.recording import Clip
from motioncapture.simulation import CORNERS, board_frame, lens_frame, virtual_camera


def write_sweep(root, stage, devices):
    with Clip(root, stage, devices, simulated=True) as clip:
        for index, name in enumerate(NAMES):
            cam = virtual_camera(index)
            count = 24 if stage == "intrinsics" else 3
            for j in range(count):
                if stage == "intrinsics":
                    img = lens_frame(cam, j)
                else:
                    img = board_frame(cam.project(CORNERS * [2, -2, 2]))
                packet = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
                for k in range(6):
                    t = round((j * 6 + k) * 1e9 / 30)
                    clip.push(name, t, t, packet)


def test_usb_calibration_from_independent_files_and_measured_scale(scratch):
    devices = dict(zip(NAMES, ("usb-left", "usb-right", "rear-left", "rear-right")))
    lens = scratch / "lens"
    floor = scratch / "floor"
    write_sweep(lens, "intrinsics", devices)
    write_sweep(floor, "floor", devices)
    path = scratch / "setup.rig.json"
    report = calibrate_usb(lens, floor, path, 90)
    assert set(report) == set(NAMES)
    assert json.loads(path.read_text("utf-8"))["usb"]["devices"] == devices
    for i, cam in enumerate(load_rig(path)):
        truth = virtual_camera(i)
        np.testing.assert_allclose(cam.K.diagonal(), truth.K.diagonal(), rtol=0.02)
        assert np.linalg.norm(cam.center - truth.center) < 0.030
        assert report[cam.name]["floor_corners"] >= 25
        assert report[cam.name]["views"] >= 12
        assert report[cam.name]["floor_views"] >= 4
        assert report[cam.name]["floor_rms_px"] < 1
    with pytest.raises(FileExistsError):
        calibrate_usb(lens, floor, path, 90)

    # Independently project a 0.50 m rod at three lateral positions. None of
    # these endpoints is a ChArUco corner or a point used in the fit.
    endpoints = np.array([[x, y, 1.12] for x in (-0.3, 0, 0.3) for y in (-0.25, 0.25)])
    observations = np.stack(
        [np.column_stack((virtual_camera(i).project(endpoints), np.ones(6))) for i in range(4)]
    )
    result = triangulate(load_rig(path), observations)
    lengths = np.linalg.norm(result.xyz[1::2] - result.xyz[::2], axis=1)
    np.testing.assert_allclose(lengths, 0.5, rtol=0.02)
    from motioncapture.calibration import load_usb_rig
    from motioncapture.recording import load_clip

    identity = load_clip(lens, "intrinsics")
    assert len(load_usb_rig(path, identity)[0]) == 4
    with pytest.raises(ValueError, match="bindings"):
        load_usb_rig(path, {**identity, "simulated": False})
    identity["modes"]["cam04"]["rate"] = [30000, 1001]
    with pytest.raises(ValueError, match="modes"):
        load_usb_rig(path, identity)


def test_imported_motion_rejects_mismatched_devices_even_at_1080p(scratch):
    from motioncapture.calibration import load_motion_rig, save_rig

    cams = [virtual_camera(i) for i in range(4)]
    devices = dict(zip(NAMES, ("usb-left", "usb-right", "rear-left", "rear-right")))
    path = scratch / "rig.json"
    save_rig(path, cams, usb={"devices": devices, "simulated": False, "fps": 30})
    run = scratch / "take"
    swapped = {**devices, "cam01": "usb-right", "cam02": "usb-left"}
    frame = cv2.imencode(".jpg", np.zeros((1080, 1920), np.uint8))[1].tobytes()
    with Clip(run, "motion", swapped) as clip:
        for name in NAMES:
            for i in (0, 33_333_333):
                clip.push(name, i, i, frame)
    with pytest.raises(ValueError, match="bindings"):
        load_motion_rig(path, run)
    old = scratch / "old.json"
    save_rig(old, cams)
    with pytest.raises(ValueError, match="USB"):
        load_motion_rig(old, run)
    with pytest.raises(ValueError, match="incomplete"):
        load_motion_rig(path, scratch / "absent")


def test_live_outline_and_floor_offset_warning(scratch, monkeypatch):
    from motioncapture import calibration
    from motioncapture.layout import SIZE

    truth = virtual_camera(0)
    edges = truth.project(CORNERS * [2, -2, 2])
    jpeg = cv2.imencode(".jpg", board_frame(edges))[1].tobytes()
    overlay = calibration.board_outline(jpeg, (truth.K, truth.distortion))
    assert overlay["corners"] >= 10
    np.testing.assert_allclose(overlay["outline"], edges, atol=3)
    lens = calibration.Lens(SIZE, truth.K, truth.distortion, {})
    points = calibration.BOARD.getChessboardCorners()
    pixels = truth.project((points - [0.18, 0.135, 0]) * [2, -2, 2])
    views = [(points, pixels)] * 3
    monkeypatch.setattr(calibration, "_board_views", lambda *a, **k: (SIZE, views))
    with pytest.raises(ValueError, match="不足 4"):
        calibration.fit_floor(scratch / "cam01", lens, 90, usb=True)
    views.append((points, pixels + [4.0, 0]))
    fitted, report = calibration.fit_floor(scratch / "cam01", lens, 90, usb=True)
    np.testing.assert_allclose(fitted.center, truth.center, atol=1e-4)
    assert report["floor_max_offset_px"] == pytest.approx(4)
    assert report["floor_offsets_over_3px"] == len(points)
    assert report["floor_observations"] == 4 * len(points)
    assert any("3 px" in w and "允许试跑" in w for w in report["warnings"])
    (scratch / "cam01").mkdir()
    (scratch / "cam01" / "floor.mkv").touch()
    with pytest.raises(ValueError, match="3 px"):
        calibration.fit_floor(scratch / "cam01", lens, 90)
    views[-1] = (points, pixels + [3.0, 0])
    _, report = calibration.fit_floor(scratch / "cam01", lens, 90, usb=True)
    assert report["floor_offsets_over_3px"] == 0
    assert not any("3 px" in w for w in report["warnings"])
    views[:] = [(points[:9], pixels[:9])] * 4
    with pytest.raises(ValueError, match="10"):
        calibration.fit_floor(scratch / "cam01", lens, 90, usb=True)
    views[:] = [(points, pixels)] * 4
    with pytest.raises(ValueError, match="slot"):
        calibration.fit_floor(scratch / "cam04", lens, 90, usb=True)
