"""EV-style raw phone input alongside three native MJPEG cameras. No hardware required."""

import io
import time

import cv2
import numpy as np
import pytest

from motioncapture.calibration import fit_usb_floor, fit_usb_lenses, require_same_rig
from motioncapture.devices import STANDARD_MODE, VIRTUAL, CameraPipe
from motioncapture.layout import NAMES
from motioncapture.recording import Clip, load_clip
from motioncapture.rig import Rig
from motioncapture.simulation import (
    CORNERS,
    SimulatedCamera,
    board_frame,
    lens_frame,
    virtual_camera,
)
from motioncapture.sync import review_led
from motioncapture.video import recorded_frame

PHONE = {"format": "YUY2", "size": [1920, 1080], "rate": [30000, 1001]}
MODES = {**dict.fromkeys(NAMES, STANDARD_MODE), "cam04": PHONE}
HEADER = b"M YUY2 1920 1080 30000 1001\nA YUY2 1920 1080 30000 1001\n"


def phone_packet(image, padding=0):
    raw = cv2.cvtColor(image, cv2.COLOR_BGR2YUV_YUY2).reshape(1080, -1)
    if padding:
        raw = np.pad(raw, ((0, 0), (0, padding)), constant_values=255)
    msg = HEADER + f"Y 123000 456700 {raw.size} {raw.shape[1]}\n".encode()
    pipe = CameraPipe(io.BytesIO(msg + raw.tobytes()), None)
    source, host, jpeg = pipe.read()
    assert (source, host) == (123000, 456700) and pipe.mode == PHONE
    return jpeg


def test_padded_phone_color_orientation_and_preview():
    image = np.zeros((1080, 1920, 3), np.uint8)
    image[:540, :960] = (8, 10, 230)
    image[540:, 960:] = (230, 50, 15)
    packet = phone_packet(image, padding=64)
    for scale, buf in [(1, packet), (2, Rig.preview_image("cam04", packet))]:
        result = cv2.imdecode(np.frombuffer(buf, np.uint8), cv2.IMREAD_COLOR)
        assert result.shape == (1080 // scale, 1920 // scale, 3)
        for y, x in [(50, 50), (800, 1220), (800, 50)]:
            np.testing.assert_allclose(result[y // scale, x // scale], image[y, x], atol=6)


@pytest.mark.parametrize(
    "header,frame",
    [
        (HEADER, b"Y 1 2 4147200 3840\nshort"),
        (HEADER, b"Y 1 2 4147200 3841\n"),
        (HEADER, b"Y 1 2 2160 2\n"),
        (HEADER, b"Y 1 2 27000000 25000\n"),
        (b"", b"Y 1 2 4147200 3840\n"),
        (HEADER.replace(b"YUY2", b"MJPEG"), b"Y 1 2 4147200 3840\n"),
    ],
)
def test_invalid_raw_packet_is_rejected_before_recording(header, frame):
    with pytest.raises(RuntimeError, match="YUY2"):
        CameraPipe(io.BytesIO(header + frame), None).read()


def test_static_virtual_source_keeps_preview_and_recovers(monkeypatch, scratch):
    # Timestamped duplicates are common while the EV client waits for Wi-Fi.
    class Phone(SimulatedCamera):
        mode = PHONE
        changed = False

        def read(self):
            stamp, arrival, jpeg = super().read()
            if self.changed:
                jpeg = self.alternate
            return stamp, arrival, jpeg

    Phone.alternate = phone_packet(lens_frame(virtual_camera(3), 2))
    monkeypatch.setattr(
        "motioncapture.simulation.SimulatedCamera",
        lambda device: (Phone if device == VIRTUAL[3] else SimulatedCamera)(device),
    )
    rig = Rig(simulate=True)

    def wait_for(predicate):
        deadline = time.monotonic() + 6
        while not predicate():
            assert time.monotonic() < deadline, rig.failure
            time.sleep(0.02)

    try:
        rig.connect({name: device.id for name, device in zip(NAMES, VIRTUAL)})
        wait_for(lambda: all(v["live"] for v in rig.status()["views"].values()))
        assert rig.status()["views"]["cam04"]["unchanged"] and not rig.status()["ready"]
        assert rig.preview("cam04")
        with pytest.raises(ValueError, match="cam04"):
            rig.start(scratch / "blocked", "motion")
        assert not (scratch / "blocked").exists()
        Phone.changed = True
        wait_for(lambda: rig.status()["ready"])
        with rig.lock:
            rig.views["cam04"].last_change -= 3
        assert not rig.status()["ready"]
        Phone.changed = False
        wait_for(lambda: rig.status()["ready"])
    finally:
        rig.close()


def test_mixed_camera_calibration_led_and_frame_readback(scratch):
    ids = dict(zip(NAMES, "abcd"))
    for stage in ("intrinsics", "floor"):
        with Clip(scratch / stage, stage, ids, simulated=True, modes=MODES) as clip:
            for i, name in enumerate(NAMES):
                camera = virtual_camera(i)
                for index in range(20 if stage == "intrinsics" else 2):
                    image = (
                        lens_frame(camera, index)
                        if stage == "intrinsics"
                        else board_frame(camera.project(CORNERS * [2, -2, 2]))
                    )
                    packet = (
                        phone_packet(image) if i == 3 else cv2.imencode(".jpg", image)[1].tobytes()
                    )
                    for j in range(6):
                        t = round((6 * index + j) * 1e9 / (30000 / 1001 if i == 3 else 30))
                        clip.push(name, t, t + 1200, packet)
    progress = []
    lenses = fit_usb_lenses(scratch / "intrinsics", progress=progress.append)
    assert all(any(name in msg for msg in progress) for name in NAMES)
    cameras, meta = fit_usb_floor(lenses, scratch / "floor", 90)
    assert meta["modes"] == MODES
    assert np.linalg.norm(cameras[3].center - virtual_camera(3).center) < 0.03
    with pytest.raises(ValueError, match="modes"):
        require_same_rig(meta, {**meta, "modes": dict.fromkeys(NAMES, STANDARD_MODE)})
    center = (356, 440)
    off = np.full((1080, 1920, 3), 30, np.uint8)
    on = off.copy()
    cv2.circle(on, center, 12, (245, 245, 245), -1)
    mobile = [phone_packet(x) for x in (off, on)]
    usb = [cv2.imencode(".jpg", x)[1].tobytes() for x in (off, on)]
    root = scratch / "motion"
    with Clip(
        root, "motion", ids, simulated=True, modes=MODES, rois=dict.fromkeys(NAMES, center)
    ) as clip:
        for i, name in enumerate(NAMES):
            for j in range(162):
                lit = any(k + i <= j < k + i + 9 for k in (15, 75, 135))
                stamp = round(j * 1e9 / (30000 / 1001 if i == 3 else 30))
                clip.push(name, stamp, stamp + 1200, (mobile if i == 3 else usb)[int(lit)])
    info = load_clip(root, "motion", decode=True)
    require_same_rig(meta, info)
    assert info["format"] == "MJPEG" and info["modes"] == MODES
    assert info["streams"]["cam04"]["repeated_frames"] == 155
    assert info["streams"]["cam04"]["max_repeat_ms"] == pytest.approx(50 * 1001 / 30, abs=0.001)
    assert "repeated_frames" not in info["streams"]["cam01"]
    assert recorded_frame(root / "cam04" / "motion.mkv", 18)[1] == mobile[1]
    assert recorded_frame(root / "cam01" / "motion.mkv", 15)[1] == usb[1]
    sync = review_led(root, info)
    assert sync["method"] == "led" and max(map(abs, sync["timing"]["check_residual_ms"])) < 1
