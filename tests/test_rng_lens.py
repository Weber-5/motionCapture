"""Network source contracts from discovery through multiplexed recording."""

import json
import socket
import struct
import time
from unittest.mock import patch

import cv2
import numpy as np
import pytest
from rng_peer import encode, message, phones

from motioncapture import rng_lens
from motioncapture.calibration import fit_usb_floor, fit_usb_lenses, require_same_rig
from motioncapture.devices import Device, supported
from motioncapture.layout import NAMES
from motioncapture.recording import INCOMPLETE, MANIFEST, Clip, load_clip, timestamps
from motioncapture.rig import Rig
from motioncapture.rng_lens import Phone, PhoneCamera, discover_phones, inspect_phone
from motioncapture.simulation import CORNERS, board_frame, lens_frame, virtual_camera
from motioncapture.studio import Station
from motioncapture.sync import review_led
from motioncapture.video import recorded_frame


def until(fn, rig):
    end = time.monotonic() + 9
    while not fn():
        if time.monotonic() > end:
            pytest.fail(str(rig.status()))
        time.sleep(0.015)


@pytest.mark.parametrize(
    "bad",
    [
        "127.0.0.1",
        "localhost",
        "::1",
        "192.168.1.2:8888",
        "http://10.0.0.5",
        "198.51.100.7",
        "224.0.0.1",
        "169.254.169.254",
        "0.0.0.0",
        None,
        123,
    ],
)
def test_only_private_phone_addresses(bad):
    with pytest.raises(ValueError, match="IPv4"):
        Phone.at(bad)


def test_udp_discovery_validates_reply_source_and_deduplicates():
    good = json.dumps(
        {"name": "Same", "rnglens": 1, "port": 38440, "ip": "192.168.10.240"}
    ).encode()
    with patch.object(socket, "socket") as make:
        sock = make.return_value.__enter__.return_value
        sock.recvfrom.side_effect = [
            (b'{"rnglens":1,"port":80}', ("192.168.10.8", 38441)),
            (good, ("8.8.8.8", 38441)),
            (b"bad", ("192.168.10.3", 38441)),
            (good, ("192.168.10.1", 38441)),
            (good, ("192.168.10.1", 38441)),
            (good, ("192.168.10.2", 38441)),
            TimeoutError(),
        ]
        found = discover_phones()
        sock.sendto.assert_called_once_with(b'{"rnglensProbe":1}', ("255.255.255.255", 38441))
        sock.connect.assert_not_called()
    assert [d.host for d in found] == ["192.168.10.1", "192.168.10.2"]
    assert found[0].id != found[1].id
    assert Phone.at("192.168.10.1").id == found[0].id


@pytest.mark.parametrize(
    "raw", [struct.pack("<BI", 3, 1 << 30), struct.pack("<BI", 2, 0), struct.pack("<BI", 80, 1)]
)
def test_bad_header_rejected_before_payload(raw):
    a, b = socket.socketpair()
    with a, b:
        a.sendall(raw)
        with pytest.raises(ValueError, match="长度"):
            rng_lens._receive(b, time.monotonic() + 1)


@pytest.mark.parametrize("codec,rotation", [("H264", 0), ("HEVC", 180)])
def test_phone_decoder_lens_selection_controls_and_thermal_change(codec, rotation):
    with phones(1) as (peer,):
        found = inspect_phone(peer.phone)
        assert [entry["id"] for entry in found.lenses] == ["1", "0"]
        with pytest.raises(ValueError):
            found.configured(codec, rotation, "2")
        cam = PhoneCamera(found.configured(codec, rotation, "1"))
        try:
            t, arrival, packet = cam.read()
            assert t == 10**12 and 0 < arrival <= time.perf_counter_ns()
            assert cam.telemetry["lens"] == "1" and cam.telemetry["battery"] == 84
            assert supported(cam.mode) and cam.mode["format"] == codec
            assert cam.mode["rotation"] == rotation
            b, _, r = cv2.imdecode(np.frombuffer(packet, np.uint8), cv2.IMREAD_COLOR)[100, 120]
            assert (int(b) > int(r)) == (rotation == 180)
            cam.set("focus", "lock")
            for _ in range(20):
                cam.read()
                if cam.controls["focus"]["value"] == "lock":
                    break
            assert cam.controls["focus"]["value"] == "lock"
            peer.disrupt = message(2, struct.pack("<BHH", 0, 1280, 720) + b"data")
            with pytest.raises(ValueError, match="分辨率"):
                for _ in range(60):
                    cam.read()
        finally:
            cam.close()


def test_four_concurrent_phones_record_separate_clocks_and_reconnect(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    with phones() as peers:
        station = Station(scratch / "studio")
        rig = station.rig
        try:
            snapshot = station.action({"op": "phone-scan"})
            assert len(snapshot["inventory"]["devices"]) == 4
            station.action({"op": "phone-add", "ip": peers[0].phone.host})
            assert not any(p.starts for p in peers)
            assert len(rig.phones) == 4
            mapping = {k: p.phone.id for k, p in zip(NAMES, peers)}
            with pytest.raises(ValueError, match="distinct"):
                rig.connect(dict.fromkeys(NAMES, peers[0].phone.id))
            station.action({"op": "connect", "bindings": mapping})
            until(lambda: rig.status()["ready"], rig)
            assert all(p.commands[0]["camera"] == "0" for p in peers)
            for name in NAMES:
                image = cv2.imdecode(np.frombuffer(rig.preview(name), np.uint8), cv2.IMREAD_COLOR)
                assert image.shape == (540, 960, 3)
            with pytest.raises(ValueError, match="关闭预览"):
                station.action({"op": "phone-scan"})
            identity = rig.identity()
            rig.set("cam02", "exposure", "lock")
            until(
                lambda: rig.status()["views"]["cam02"]["controls"]["exposure"]["value"] == "lock",
                rig,
            )
            peers[1].drop.set()
            until(lambda: rig.status()["views"]["cam02"]["retries"] > 0, rig)
            assert rig.status()["views"]["cam01"]["live"] and not rig.status()["ready"]
            until(lambda: rig.status()["ready"], rig)
            assert peers[1].commands[-1]["ae"] == "lock"
            assert [p.starts for p in peers] == [1, 2, 1, 1]
            assert rig.identity() == identity
            take = scratch / "take"
            rig.start(take, "motion")
            with pytest.raises(ValueError, match="locked"):
                rig.set("cam03", "focus", "lock")
            until(lambda: min(v["recorded"] for v in rig.status()["views"].values()) >= 12, rig)
            rig.stop()
            info = load_clip(take, "motion", decode=True)
            assert info["devices"] == mapping and info["format"] == "MJPEG"
            assert info["modes"] == identity["modes"] and len(info["source_clocks"]) == 4
            assert not any(p.phone.host in json.dumps(info) for p in peers)
            for i, name in enumerate(NAMES):
                video = take / name / "motion.mkv"
                stamps = timestamps(video)
                assert stamps[0, 0] // 10**12 == i + 1
                assert np.all(np.diff(stamps, axis=0) > 0)
                assert set(np.diff(stamps[:, 0])) <= {33333000, 33334000}
                _, packet = recorded_frame(video, 1)
                gray = cv2.imdecode(np.frombuffer(packet, np.uint8), cv2.IMREAD_GRAYSCALE)
                assert abs(int(gray[500, 200]) - (45 + 30 * i)) <= 6
            changed = {**identity, "modes": dict(identity["modes"])}
            changed["modes"]["cam04"] = {**changed["modes"]["cam04"], "rotation": 180}
            with pytest.raises(ValueError, match="modes"):
                require_same_rig({**identity, "fps": 30}, changed)
            lost = scratch / "lost"
            rig.start(lost, "motion")
            until(lambda: rig.status()["views"]["cam01"]["recorded"] >= 3, rig)
            peers[2].drop.set()
            until(lambda: bool(rig.failure), rig)
            assert "cam03" in rig.failure and not rig.clip
            assert (lost / INCOMPLETE).exists() and not (lost / MANIFEST).exists()
            assert peers[2].starts == 1
        finally:
            station.close()
        assert not rig.views and not rig.monitor


def test_no_network_in_simulation_and_no_implicit_native_camera(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    with phones(1) as (peer,):
        station = Station(scratch / "sim", True)
        try:
            with pytest.raises(ValueError, match="模拟模式"):
                station.action({"op": "phone-add", "ip": peer.phone.host})
            assert not station.rig.phones and peer.starts == 0
        finally:
            station.close()


def test_mix_local_and_network_sources(monkeypatch):
    from motioncapture.devices import VIRTUAL
    from motioncapture.simulation import SimulatedCamera

    usb = [Device("USB", f"port-{i}") for i in range(3)]
    with phones(1) as (peer,):
        monkeypatch.setattr("motioncapture.rig.discover", lambda: usb)
        monkeypatch.setattr(
            "motioncapture.rig.LiveCamera", lambda d: SimulatedCamera(VIRTUAL[usb.index(d)])
        )
        rig = Rig()
        rig.phones[peer.phone.id] = peer.phone
        try:
            rig.connect({n: d.id for n, d in zip(NAMES, [*usb, peer.phone])})
            until(lambda: rig.status()["ready"], rig)
            modes = rig.identity()["modes"]
            assert [modes[n]["format"] for n in NAMES] == ["MJPEG"] * 3 + ["H264"]
            assert not rig.simulate
        finally:
            rig.close()


def test_four_encoded_board_sweeps_and_led_alignment(scratch):
    """Send the unique images over TCP; expand hold times on a known test clock."""
    center = (256, 184)
    dark = np.full((1080, 1920, 3), 25, np.uint8)
    lit = dark.copy()
    cv2.circle(lit, center, 12, (245, 245, 245), -1)

    def images(camera):
        for j in range(20):
            yield lens_frame(camera, j)
        yield board_frame(camera.project(CORNERS * [2, -2, 2]))
        yield dark
        yield lit

    modes, packets, ids = {}, {}, {}
    with phones() as peers:
        for i, (name, p) in enumerate(zip(NAMES, peers)):
            ids[name] = p.phone.id
            encoded = encode(images(virtual_camera(i)), i % 2)
            cam = PhoneCamera(p.phone.configured(("H264", "HEVC")[i % 2], 0, ""))
            try:
                with patch("rng_peer.video", return_value=encoded):
                    packets[name] = [cam.read()[2] for _ in range(23)]
                modes[name] = cam.mode
            finally:
                cam.close()
    for stage, n in (("intrinsics", 120), ("floor", 12), ("motion", 165)):
        with Clip(
            scratch / stage, stage, ids, modes=modes, rois=dict.fromkeys(NAMES, center)
        ) as clip:
            for i, name in enumerate(NAMES):
                for j in range(n):
                    slot = j // 6 if stage == "intrinsics" else 20
                    if stage == "motion":
                        slot = 21 + int(any(k + i <= j < k + i + 9 for k in (15, 75, 135)))
                    t = i * 10**12 + round(j * 1e6 / 30) * 1000
                    clip.push(name, t, round(j * 1e9 / 30) + i * 1234567, packets[name][slot])
    cameras, metadata = fit_usb_floor(fit_usb_lenses(scratch / "intrinsics"), scratch / "floor", 90)
    for i, camera in enumerate(cameras):
        assert np.linalg.norm(camera.center - virtual_camera(i).center) < 0.03
    take = scratch / "motion"
    info = load_clip(take, "motion")
    require_same_rig(metadata, info)
    timing = review_led(take, info)
    assert timing["method"] == "led"
    assert max(map(abs, timing["timing"]["check_residual_ms"])) < 1


def test_profile_change_and_thermal_throttle_fail_closed():
    with phones(1) as (peer,):
        cam = PhoneCamera(peer.phone)
        try:
            cam.read()
            state = {**peer.commands[0], "streamWidth": 1920, "streamHeight": 1080, "streamFps": 30}
            cam._state({**state, "thermal": {"throttled": True}})
            assert cam.warning
            for changes in ({"camera": "1"}, {"stab": True}, {"zoom": 1.2}, {"streamFps": 24}):
                with pytest.raises(ValueError):
                    cam._state({**state, **changes})
        finally:
            cam.close()


def test_source_preferences_need_explicit_rediscovery(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    with phones(1) as (peer,):
        key = peer.phone.id
        s = Station(scratch)
        try:
            s.action({"op": "phone-add", "ip": peer.phone.host})
            s.action({"op": "phone-inspect", "id": key})
            s.action(
                {"op": "phone-config", "id": key, "codec": "HEVC", "lens": "1", "rotation": 180}
            )
            assert peer.phone.host not in s.phone_file.read_text("utf8")
        finally:
            s.close()
        reopened = Station(scratch)
        try:
            assert not reopened.rig.phones
            reopened.action({"op": "phone-scan"})
            config = reopened.rig.phones[key]
            assert (config.lens, config.rotation, config.codec) == ("1", 180, "HEVC")
            assert peer.starts == 1
            reopened.action({"op": "phone-remove", "id": key})
            assert (
                not reopened.rig.phones and json.loads(reopened.phone_file.read_text("utf8")) == {}
            )
        finally:
            reopened.close()


def test_corrupt_preferences_and_phone_only_without_native_worker(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    (scratch / "phone-settings.json").write_text("[]", encoding="utf8")
    with phones(1) as (peer,):
        first = Station(scratch)
        try:
            assert "无法读取手机设置" in first.notice
        finally:
            first.close()
        with patch("motioncapture.rig.discover", side_effect=RuntimeError("missing worker")):
            station = Station(scratch)
            try:
                assert "Wi-Fi 手机" in station.notice
                station.action({"op": "phone-add", "ip": peer.phone.host})
                station.action({"op": "connect", "bindings": {"cam04": peer.phone.id}})
                until(lambda: station.snapshot()["views"]["cam04"]["live"], station.rig)
                assert not station.snapshot()["ready"]
            finally:
                station.close()
