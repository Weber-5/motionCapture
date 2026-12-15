import numpy as np
import pytest

from motioncapture.sync import detect_flashes, led_signal, synchronize


def test_synchronize_bright_pulses_with_offset_drift_and_flicker():
    def signal(offset, rate):
        times = np.arange(450) / 30.0
        intensity = []
        for i in range(len(times)):
            image = np.full((90, 160, 3), 40 + (i % 5) * 16, np.uint8)
            if i == 36:
                image[:] = 235
            if 60 <= i < 69 or 210 <= i < 219 or 360 <= i < 369:
                image[40:52, 74:86] = 250
            intensity.append(led_signal(image, (80, 46)))
        return detect_flashes(offset + times * rate, intensity)

    a, b = signal(0, 1), signal(0.156, 1.0008)
    report = synchronize({"cam01": a, "cam02": b})
    np.testing.assert_allclose(report["clocks"], [[1, 0], [1.0008, 0.156]], atol=1e-5)
    assert len(a) == 3 and 1.96 < a[0] < 2.01
    assert report["check_residual_ms"][1] == pytest.approx(0, abs=0.02)
    assert report["reference"] == "cam01"
    with pytest.raises(ValueError, match="check"):
        synchronize({"cam01": a, "cam02": [b[0], b[1] + 0.12, b[2]]})


def test_ambiguous_flashes_and_gaps_are_not_silently_aligned():
    times = np.arange(240) / 30
    light = np.zeros_like(times)
    with pytest.raises(ValueError, match="Weak"):
        detect_flashes(times, light)
    for index in [15, 75, 130, 202]:
        light[index : index + 9] = 100
    with pytest.raises(ValueError, match="got 4"):
        detect_flashes(times, light)
    light[60:150] = 0
    with pytest.raises(ValueError, match="Dropped"):
        detect_flashes(np.delete(times, 14), np.delete(light, 14))
    with pytest.raises(ValueError, match="same"):
        synchronize({"a": [1, 8], "b": [2, 5, 9]})
    with pytest.raises(ValueError, match="disagree"):
        synchronize({"a": [1, 8], "b": [1, 12]})
    assert synchronize({"a": [1, 10], "b": [2, 11]})["check_residual_ms"] is None


@pytest.mark.parametrize("delay", [0.014, -0.014])
def test_measured_rolling_shutter_corrects_each_keypoint_at_its_row(delay):
    from motioncapture.simulation import virtual_camera
    from motioncapture.video import Track

    t = np.arange(12) / 30
    y = np.array([0.0, 539.5, 1079.0])
    actual = t[:, None] + delay * np.array([-0.5, 0, 0.5])
    points = np.ones((len(t), 3, 3))
    points[:, :, 0] = 400 + 900 * actual
    points[:, :, 1] = y
    camera = virtual_camera(1)
    plain = Track(camera, t, points)
    corrected = Track(camera, t, points, readout_ms=1000 * delay, reference_row=539.5)
    assert abs(plain.sample(t)[1, 0, 0] - 430) > 6
    target = t[1:-1] + 0.002
    np.testing.assert_allclose(
        corrected.sample(target)[:, :, 0],
        np.repeat((400 + 900 * target)[:, None], 3, axis=1),
        atol=1e-6,
    )
    bad = points.copy()
    bad[4, 0] = np.nan
    broken = Track(camera, t, bad, readout_ms=1000 * delay, reference_row=539.5)
    assert np.isnan(broken.sample(t)[4, 0, 0])
    with pytest.raises(ValueError, match="readout"):
        Track(camera, t, points, readout_ms=40, reference_row=0)
