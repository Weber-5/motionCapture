import numpy as np

from motioncapture.markers import NAMES, decode_markers
from motioncapture.pose import MIRROR, decode_simcc


def test_mirror_is_an_involution():
    np.testing.assert_array_equal(MIRROR[MIRROR], np.arange(133))
    assert MIRROR[11] == 12 and MIRROR[17] == 20 and MIRROR[91] == 112


def test_mirrored_logits_and_subpixel_peak():
    x = -0.2 * (np.arange(100) - np.linspace(25, 75, 133)[:, None]) ** 2
    y = -0.3 * (np.arange(130) - 50.25) ** 2 + np.zeros((133, 1))
    uv, weights = decode_simcc(np.stack([x, x[MIRROR, ::-1]]), np.stack([y, y[MIRROR]]), True)
    np.testing.assert_allclose(uv[0, :, 0], np.linspace(25, 75, 133) / 2)
    np.testing.assert_allclose(uv[0, :, 1], 25.125)
    assert np.all((weights > 0.9) & (weights <= 1.0))
    _, flat = decode_simcc(np.zeros((1, 133, 576)), np.zeros((1, 133, 768)), False)
    assert np.all(flat < 0.1)


def test_synthpose_order_and_subpixel_decoding():
    # Make the first 17 heatmaps different to catch an accidental COCO overlap.
    maps = np.zeros((2, 52, 64, 48))
    y, x = np.mgrid[0:64, 0:48]
    maps[:, 17:] = np.exp(-((x - 11.2) ** 2 + (y - 24.3) ** 2) / 2)
    maps[1, 51] = 0
    points = decode_markers(maps, [(10, 20), (0, 0)], [(470, 630), (47, 63)])
    assert len(set(NAMES)) == 35 and NAMES[11] == "r_ASIS" and NAMES[-1] == "T6"
    assert points.shape == (2, 35, 3)
    np.testing.assert_allclose(points[0, 0, :2], [122, 263])
    np.testing.assert_allclose(points[1, 0, :2], [11.2, 24.3])
    assert points[1, -1, 2] == 0 and 0.9 < points[0, 0, 2] <= 1
