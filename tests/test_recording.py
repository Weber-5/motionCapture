from concurrent.futures import ThreadPoolExecutor

import av
import cv2
import numpy as np
import pytest

from motioncapture.layout import NAMES
from motioncapture.recording import Clip, load_clip
from motioncapture.video import frames


def jpg(index=0, size=(1920, 1080)):
    img = np.full((size[1], size[0], 3), index, np.uint8)
    return cv2.imencode(".jpg", img)[1].tobytes()


def test_four_usb_streams_keep_native_jpegs_precise_pts_and_gaps(scratch):
    root = scratch / "take"
    devices = {name: f"device-{i}" for i, name in enumerate(NAMES)}
    with Clip(root, "motion", devices) as clip:
        packets = [jpg(i * 40) for i in range(4)]

        def emit(name):
            for t, packet in zip([0, 33_333_300, 66_666_700, 133_333_300], packets):
                clip.push(name, t + 900_000_000, t + 7_000_000_000, packet)

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(emit, NAMES))
    report = load_clip(root, "motion")
    assert report["devices"] == devices
    for name in NAMES:
        path = root / name / "motion.mkv"
        with av.open(str(path)) as video:
            assert len(video.streams) == 1 and video.streams[0].codec_context.name == "mjpeg"
            assert [bytes(p) for p in video.demux() if p.size] == packets
        decoded = list(frames(path))
        np.testing.assert_allclose(
            [t for t, _ in decoded], [0, 0.0333333, 0.0666667, 0.1333333], atol=1e-8
        )
        assert report["streams"][name]["gaps"] == 1
        assert report["streams"][name]["frames"] == 4
    with pytest.raises(FileExistsError), Clip(root, "motion", devices):
        pass


def test_capture_never_commits_a_truncated_take_or_wrong_camera_mode(scratch):
    devices = dict(zip(NAMES, "abcd"))
    dest = scratch / "bad"
    with pytest.raises(ValueError, match="1920x1080"), Clip(dest, "motion", devices) as clip:
        clip.push("cam01", 0, 0, jpg(size=(1919, 1079)))
    assert not (dest / "usb.capture.json").exists()
    with pytest.raises(ValueError, match="distinct"):
        Clip(scratch / "duplicate", "motion", dict.fromkeys(NAMES, "usb"))
    dest = scratch / "badclock"
    with (
        pytest.raises(ValueError, match="increasing"),
        Clip(dest, "intrinsics", devices) as clip,
    ):
        clip.push("cam01", 1, 10, jpg())
        clip.push("cam01", 1, 30, jpg())
    assert not (dest / "usb.capture.json").exists()


def test_bad_timestamps_or_missing_video_refuses_processing(scratch):
    devices = dict(zip(NAMES, "abcd"))
    dest = scratch / "footage"
    with Clip(dest, "motion", devices) as clip:
        for name in NAMES:
            for i in range(4):
                clip.push(name, i * 33_333_333, i * 33_333_333, jpg(i))
    (dest / "cam03" / "motion.timestamps.csv").write_text(
        "source_ns,host_ns\n0,0\n33333333,33333333\n", encoding="ascii"
    )
    with pytest.raises(ValueError, match="timestamps"):
        load_clip(dest, "motion")
