import json
from hashlib import sha256

import cv2
import numpy as np
import pytest

from motioncapture import calibration as cal
from motioncapture import sweep
from motioncapture.layout import NAMES, SIZE
from motioncapture.recording import MANIFEST, Clip, load_clip, timestamps
from motioncapture.simulation import lens_frame, virtual_camera


def packet(index):
    return cv2.imencode(".jpg", lens_frame(virtual_camera(0), index))[1].tobytes()


def test_non_consecutive_duplicate_and_missing_board_do_not_increase_coverage():
    lane = sweep._Lane(45)
    detector = sweep.Detector()
    blank = cv2.imencode(".jpg", np.zeros(SIZE[::-1], np.uint8))[1].tobytes()
    images = (packet(0), packet(1))
    for i in range(3):
        lane.observe(detector, i * 6, 200_000_000 * i, 0, blank)
    assert lane.status["tilt"] is None and lane.status["views"] == 0
    assert "未识别" in lane.status["hint"]
    for i in range(3, 18):
        lane.observe(detector, i * 6, 200_000_000 * i, 0, images[i % 2])
    assert lane.status["views"] == 2 and "重复" in lane.status["hint"]
    assert 0 < len(lane.status["covered"]) <= 9 and lane.status["outline"]["corners"] >= 10
    lane.observe(detector, 192, 6_400_000_000, 0, images[1])
    assert lane.status["views"] == 2 and "冻结" in lane.status["hint"]
    with pytest.raises(ValueError, match="cam03.*12"):
        cal.fit_views("cam03", SIZE, lane.views.accepted, 45)


def test_writer_has_priority_and_detection_queue_never_waits():
    lane = sweep._Lane(45)
    for i in range(12):
        lane.submit(i, 1, 1, b"", busy=True)
    for i in range(12, 60):
        lane.submit(i, 1, 1, b"", busy=False)
    assert lane.queue.qsize() == 3 and lane.skipped == 7
    lane.queue.get_nowait()
    lane.submit(sweep.MAX_SAMPLES * sweep.STRIDE, 1, 1, b"", busy=False)
    assert lane.queue.qsize() == 2 and lane.skipped == 8


def test_capture_cache_fills_holes_and_rejects_tampering(scratch, monkeypatch):
    root = scratch / "lens"
    devices = dict(zip(NAMES, "abcd"))
    with Clip(root, "intrinsics", devices, simulated=True, lens_square_mm=45) as clip:
        first = clip.sweep.lanes[NAMES[0]]
        monkeypatch.setattr(first, "submit", lambda *args: None)
        for i in range(14):
            data = packet(i)
            for k in range(6):
                t = round(1e9 * (6 * i + k) / 30)
                for name in NAMES:
                    clip.push(name, t, t + 42, data)
    info = load_clip(root, "intrinsics", decode=True)
    assert all(not w.is_alive() for w in clip.sweep.workers)
    cache = root / sweep.CACHE
    assert sha256(cache.read_bytes()).hexdigest() == info["views_sha256"]
    parsed = json.loads(cache.read_bytes())
    assert parsed["size"] == list(SIZE) and parsed["square_mm"] == 45
    assert not sweep._cache(root, info, 44.8)
    entry = parsed["streams"]["cam02"]
    stream = info["streams"]["cam02"]
    times = timestamps(root / "cam02" / "intrinsics.mkv")
    rows = entry["samples"]
    assert rows and all(idx % 6 == 0 and host == source + 42 for idx, source, host, *_ in rows)
    assert len(sweep._cached_samples(entry, stream, times)) == len(rows)
    rows[0][1] += 1
    assert not sweep._cached_samples(entry, stream, times)
    rows[0][1] -= 1
    rows[0][4] = [0] * len(rows[0][4])
    assert not sweep._cached_samples(entry, stream, times)
    cached = cal.fit_usb_lenses(root)
    assert cached.lenses["cam01"].report["computed_samples"] == 14
    assert cached.lenses["cam02"].report["cached_samples"] == len(rows)
    for name, lens in cached.lenses.items():
        assert lens.report["unique_views"] == lens.report["views"] == 14
        assert lens.report["computed_samples"] + lens.report["cached_samples"] == 14
        np.testing.assert_array_equal(lens.K, cached.lenses["cam01"].K)
    cache.write_bytes(b"bad cache")
    assert not sweep._cache(root, info, 45)
    cache.unlink()
    fallback = cal.fit_usb_lenses(root)
    for name, lens in fallback.lenses.items():
        assert lens.report["cached_samples"] == 0
        np.testing.assert_array_equal(lens.K, cached.lenses[name].K)
    path = root / "cam03" / "intrinsics.mkv"
    with path.open("r+b") as f:
        f.truncate(path.stat().st_size - 2)
    with pytest.raises(ValueError, match="cam03.*Truncated"):
        cal.fit_usb_lenses(root)


def test_failed_detector_and_cache_are_disposable(scratch, monkeypatch):
    def fail(*args):
        raise RuntimeError("detector busy")

    monkeypatch.setattr(sweep.Detector, "detect", fail)
    root = scratch / "sweep"
    with Clip(root, "intrinsics", dict(zip(NAMES, "abcd")), lens_square_mm=45) as clip:
        (root / sweep.CACHE).write_bytes(b"occupied")
        image = packet(0)
        for name in NAMES:
            for i in range(13):
                t = round(i * 1e9 / 30)
                clip.push(name, t, t, image)
    assert (root / MANIFEST).is_file()
    assert all(lane.errors for lane in clip.sweep.lanes.values())
    assert "views_sha256" not in load_clip(root, "intrinsics", decode=True)
    monkeypatch.undo()
    with pytest.raises(ValueError, match="cam01.*1 个有效视图"):
        cal.fit_usb_lenses(root)


def test_tilt_estimate_is_provisional_and_gate_applies_to_final_fit(monkeypatch):
    lens = virtual_camera(0)
    lane = sweep._Lane(45)
    detector = sweep.Detector()
    for i in range(12):
        lane.observe(detector, i * 6, 200_000_000 * i, 0, packet(i))
        if i < 5:
            assert lane.status["tilt"] is None
    assert lane.status["tilt"] >= 15
    assert len(lane.status["covered"]) >= 6
    monkeypatch.setattr(cal, "estimate_lens", lambda *a: (0.3, lens.K, lens.distortion, 14.99))
    with pytest.raises(ValueError, match="cam02.*15"):
        cal.fit_views("cam02", SIZE, lane.views.accepted, 45)


def test_returning_to_prior_view_preserves_time_quantiles_without_double_count():
    views = sweep.Views()
    points = sweep.POINTS
    poses = [(points, points[:, :2] * 100 + [k * 10, 10]) for k in range(12)]
    order = [0, 1, 2, 3, 4, 5, 1, 6, 7, 8, 9, 10, 11]
    for index in order:
        views.add(poses[index])
    assert len(views.accepted) == 12
    assert views.positions == [0, 1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12]
    chosen = views.fitting_views(4)
    assert [int(p[0, 0] // 10) for _, p in chosen] == [0, 4, 7, 11]
    chosen = views.fitting_views(7)
    assert len({id(p) for _, p in chosen}) == 7
