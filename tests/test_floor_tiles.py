"""Physical tile and mixed-board regressions. No operator recordings required."""

import cv2
import numpy as np
import pytest

from motioncapture import calibration as cal
from motioncapture.simulation import virtual_camera


def _paper(wrong):
    paper = cal.BOARD.generateImage((960, 720))
    if wrong:
        top = paper[:360, :480].copy()
        paper[:360, :480] = paper[360:, 480:][::-1, ::-1]
        paper[360:, 480:] = top[::-1, ::-1]
    return cv2.copyMakeBorder(paper, 180, 180, 480, 480, cv2.BORDER_CONSTANT, value=255)


def test_displaced_diagonal_is_reported_instead_of_generic_no_detection():
    lens = virtual_camera(0)
    params = lens.K, lens.distortion
    frame = _paper(True)
    warning = cal.board_outline(cv2.imencode(".jpg", frame)[1], params)
    assert warning and "拼" in warning["warning"]
    assert not warning["outline"] and warning["corners"] == 0
    with pytest.raises(ValueError, match="拼"):
        cal._detect(frame, cal._detectors(params))


def test_rotating_a_whole_sheet_does_not_look_like_swapped_tiles():
    camera = virtual_camera(0)
    for image in (_paper(False), cv2.rotate(_paper(False), cv2.ROTATE_180)):
        result = cal.board_outline(cv2.imencode(".jpg", image)[1], (camera.K, camera.distortion))
        assert result and result["corners"] == 35 and not result.get("warning")


def test_one_corner_on_another_board_cannot_poison_intrinsics():
    from motioncapture.simulation import lens_frame

    truth = virtual_camera(0)
    views = [cal._detect(lens_frame(truth, i), cal._detectors(None)) for i in range(24)]
    views = [v for v in views if v]
    assert len(views) > 12
    obj, pixels = views[4]
    pixels = pixels.copy()
    pixels[0] = [120, 1030]
    views[4] = (obj, pixels)
    fit = cal.fit_views("cam01", (1920, 1080), views, 45)
    assert fit.report["views"] == len(views) - 1
    assert fit.report["intrinsics_rms_px"] < 1
    np.testing.assert_allclose(fit.K.diagonal(), truth.K.diagonal(), rtol=0.02)
    with pytest.raises(ValueError, match="12"):
        cal.fit_views("cam01", (1920, 1080), views[:12], 45)
