import numpy as np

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
