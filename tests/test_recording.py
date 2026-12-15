import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import av
import cv2
import numpy as np
import pytest

from motioncapture.layout import NAMES
from motioncapture.recording import INCOMPLETE, MANIFEST, Clip, load_clip, storage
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


def write_packets(clip, times):
    packet = jpg(88)
    for name in NAMES:
        for t in times:
            clip.push(name, t + 100, t + 200, packet)


def test_exact_rate_large_gap_and_tamper_detection(scratch):
    modes = {key: {"format": "MJPEG", "size": [1920, 1080], "rate": [30000, 1001]} for key in NAMES}
    root = scratch / "ntsc"
    with Clip(root, "motion", dict(zip(NAMES, "abcd")), modes=modes) as clip:
        write_packets(clip, [0, 33_366_667, 166_833_333])
        assert not (root / MANIFEST).exists()
        assert (root / INCOMPLETE).is_file()
    report = load_clip(root, "motion", decode=True)
    assert not (root / INCOMPLETE).exists()
    assert report["modes"] == modes
    s = report["streams"]["cam04"]
    assert s["estimated_missing"] == 3 and s["gaps"] == 1
    assert s["source_start_ns"] == 100 and s["host_end_ns"] == 166_833_533
    path = root / "cam04" / "motion.mkv"
    with path.open("r+b") as stream:
        stream.truncate(path.stat().st_size // 2)
    with pytest.raises(ValueError, match="cam04.*Truncated"):
        load_clip(root, "motion")


@pytest.mark.parametrize("case", ["resized", "missing", "host_repeat", "write", "close", "verify"])
def test_failed_recording_never_publishes_success(scratch, monkeypatch, case):
    from motioncapture import recording

    root = scratch / "bad"

    def io_error(*args, **kwargs):
        raise OSError("disk full")

    with (
        pytest.raises((ValueError, OSError, RuntimeError)),
        Clip(root, "motion", dict(zip(NAMES, "abcd"))) as clip,
    ):
        if case == "missing":
            clip.push("cam01", 0, 0, jpg())
        else:
            write_packets(clip, [0, 33_333_333])
            if case == "resized":
                clip.push("cam03", 66_666_666, 66_666_666, jpg(size=(1280, 720)))
            if case == "host_repeat":
                clip.push("cam02", 66_666_666, 33_333_533, jpg())
            if case == "write":
                monkeypatch.setattr(clip.writers["cam03"], "push", io_error)
                clip.submit("cam03", 66_666_666, 66_666_666, jpg())
            if case == "close":
                clip.stack.callback(io_error)
            if case == "verify":
                monkeypatch.setattr(recording, "_validate_stream", io_error)
    assert not (root / MANIFEST).exists()
    reason = json.loads((root / INCOMPLETE).read_text("utf-8"))["reason"]
    assert reason and any(root.glob("*/motion.timestamps.csv"))
    if case in {"write", "close", "verify"}:
        assert "disk full" in reason


def test_insufficient_storage_stops_before_creating_take(scratch, monkeypatch):
    from time import monotonic, sleep

    from motioncapture import recording
    from motioncapture.rig import Rig

    monkeypatch.setattr(
        recording.shutil, "disk_usage", lambda p: SimpleNamespace(free=recording.RESERVE + 200)
    )
    assert storage(scratch, 100)["remaining_s"] == 2 and not storage(scratch, 100)["enough"]
    rig = Rig(simulate=True)
    try:
        rig.connect(dict(zip(NAMES, [d.id for d in rig.enumerate()])))
        end = monotonic() + 5
        while not rig.capacity(scratch)["bytes_per_second"]:
            assert monotonic() < end
            sleep(0.03)
        with pytest.raises(ValueError, match="空间不足"):
            rig.start(scratch / "unwritten", "motion")
        assert not (scratch / "unwritten").exists()
    finally:
        rig.close()
