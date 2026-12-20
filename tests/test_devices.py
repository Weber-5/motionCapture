import io
import json
from types import SimpleNamespace

import pytest

from motioncapture import devices
from motioncapture.devices import VIRTUAL, inventory, parse_devices, resolve
from motioncapture.layout import NAMES


def test_distinct_usb_ports_with_the_same_friendly_name_never_follow_list_order():
    a = "USB Camera\t@camera-A"
    b = "USB Camera\t@camera-B"
    first = parse_devices(a + "\n" + b)
    second = parse_devices(b + "\n" + a)
    assert len(first) == 2 and first[0].id != first[1].id
    assert first[0] == second[1] and first[1] == second[0]
    assert first[1].name == "USB Camera"
    # A stale identity is never silently replaced by an arbitrary camera index.
    with pytest.raises(ValueError):
        parse_devices(a + "\n" + a)


def test_usb_worker_packets_carry_time_and_control_readback():
    from motioncapture.devices import CameraPipe

    output = io.BytesIO(
        b'C {"exposure":{"min":-12,"max":-3,"step":1,"value":-8,"auto":false,'
        b'"can_auto":true,"can_manual":true}}\n'
        b"F 33000000 780000000 5\n\xff\xd8\n\xff\xd9"
        b"W control refused\nF 66000000 812000000 17\nshort"
    )
    commands = io.BytesIO()
    pipe = CameraPipe(output, commands)
    assert pipe.read() == (33000000, 780000000, b"\xff\xd8\n\xff\xd9")
    assert pipe.controls["exposure"]["value"] == -8
    pipe.set("exposure", -9)
    pipe.set("exposure", "auto")
    assert commands.getvalue() == b"exposure -9\nexposure auto\n"
    with pytest.raises(ValueError):
        pipe.set("gain", 2)
    with pytest.raises(ValueError):
        pipe.set("exposure", 0)
    with pytest.raises(RuntimeError, match="incomplete"):
        pipe.read()
    assert pipe.warning == "control refused"


def test_explicit_slot_bindings_never_select_an_integrated_camera(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    internal = devices.Device("Integrated Camera", "@internal")
    assert inventory([], {})["online"] == inventory([internal], {})["online"] == 0
    selected = dict(zip(NAMES, (d.id for d in VIRTUAL)))
    devices.save_bindings(selected, VIRTUAL, True)
    assert devices.read_bindings() == {}
    assert devices.read_bindings(True) == selected
    assert resolve(selected, VIRTUAL[::-1], complete=True) == dict(zip(NAMES, VIRTUAL))
    report = inventory(VIRTUAL[:-1] + [internal], selected, True)
    assert report["online"] == 3 and not report["slots"][3]["online"]
    assert report["slots"][0]["detected"] != report["planned_model"]
    assert [s["label"] for s in report["slots"]] == ["01 左前", "02 右前", "03 左后", "04 右后"]
    assert "@internal" not in json.dumps(report)
    with pytest.raises(ValueError, match="disconnected"):
        resolve(selected, VIRTUAL[1:] + [internal])
    with pytest.raises(ValueError, match="distinct"):
        resolve(dict.fromkeys(NAMES, internal.id), [internal])
    with pytest.raises(ValueError, match="four"):
        resolve({"cam01": internal.id}, [internal], complete=True)
    with pytest.raises(ValueError, match="mix"):
        devices.save_bindings(selected, VIRTUAL)


@pytest.mark.parametrize(
    "fmt,w,h,n,d,ok",
    [
        ("MJPEG", 1920, 1080, 30, 1, True),
        ("MJPEG", 1920, 1080, 30000, 1001, True),
        ("MJPEG", 1920, 1080, 2997, 100, False),
        ("MJPEG", 1920, 1080, 2996, 100, False),
        ("MJPEG", 1280, 720, 30, 1, False),
        ("MJPEG", 1920, 1080, 5, 1, False),
        ("YUY2", 1920, 1080, 30, 1, True),
        ("YUY2", 1920, 1080, 30000, 1001, True),
        ("YUY2", 1080, 1920, 30, 1, False),
        ("YUY2", 1920, 1080, 25, 1, False),
        ("NV12", 1920, 1080, 30, 1, False),
        ("MJPEG", 1920, 1080, 0, 0, False),
    ],
)
def test_native_and_opened_mode_both_required(monkeypatch, fmt, w, h, n, d, ok):
    body = f"{fmt} {w} {h} {n} {d}"
    report = f"M {body}\nA {body}\n"
    result = SimpleNamespace(returncode=0, stdout=report)
    monkeypatch.setattr(devices, "_run_worker", lambda *args: result)
    camera = devices.Device("USB Camera", "@private")
    data = (report + "F 0 1 4\n").encode() + b"\xff\xd8\xff\xd9"
    pipe = devices.CameraPipe(io.BytesIO(data), None)
    if ok:
        assert devices.probe(camera)["actual"]["rate"] == [n, d]
        if fmt == "YUY2":
            with pytest.raises(RuntimeError, match="Unexpected MJPEG"):
                pipe.read()
        else:
            pipe.read()
        assert pipe.mode == pipe.native[0]
    else:
        with pytest.raises(RuntimeError, match="1920x1080"):
            devices.probe(camera)
        with pytest.raises(RuntimeError, match="1920x1080"):
            pipe.read()
    result.stdout = "M YUY2 1920 1080 5 1\nA MJPEG 1920 1080 30 1\n"
    with pytest.raises(RuntimeError, match="native"):
        devices.probe(camera)
    result.stdout = "M MJPEG 1920 1080 30 1\nA YUY2 1920 1080 30 1\n"
    with pytest.raises(RuntimeError, match="native"):
        devices.probe(camera)


def test_devices_cli_does_not_probe_without_consent(scratch, monkeypatch, capsys):
    from motioncapture.__main__ import list_devices, parser

    monkeypatch.chdir(scratch)
    args = parser().parse_args(["devices", "--simulate"])
    list_devices(args)
    assert "modes" not in json.loads(capsys.readouterr().out)
    args.bind = [f"cam02={VIRTUAL[1].id}"]
    args.probe = True
    list_devices(args)
    report = json.loads(capsys.readouterr().out)
    assert report["online"] == 1 and report["simulated"] is True
    assert report["modes"]["cam02"]["actual"]["format"] == "MJPEG"
    assert devices.read_bindings(True) == {"cam02": VIRTUAL[1].id}


@pytest.mark.parametrize(
    "message",
    [
        "Access denied. Check Windows camera privacy.",
        "Device busy. Close other camera applications.",
        "Disconnected. Check the USB port.",
    ],
)
def test_native_failure_identifies_endpoint_and_releases_entire_preview(monkeypatch, message):
    """Replay native worker diagnostics, without opening a physical camera."""
    import time

    from motioncapture.rig import Rig
    from motioncapture.simulation import SimulatedCamera

    original = SimulatedCamera.read
    broken = False

    def read(self):
        if broken and self.index == 2:
            pipe = devices.CameraPipe(io.BytesIO(f"E {message}\n".encode()), None)
            return pipe.read()
        return original(self)

    monkeypatch.setattr(SimulatedCamera, "read", read)
    rig = Rig(simulate=True)
    mapping = dict(zip(NAMES, (d.id for d in VIRTUAL)))
    try:
        rig.connect(mapping)
        end = time.monotonic() + 8
        while not rig.status()["ready"] and time.monotonic() < end:
            time.sleep(0.02)
        assert rig.status()["ready"]
        workers = [v.worker for v in rig.views.values()]
        broken = True
        assert rig.closing.wait(5)
        rig.monitor.join(5)
        result = rig.status()
        assert result["failure"] == "cam03: " + message and not result["ready"]
        assert not any(w.is_alive() for w in workers)
        assert not any(v["live"] for v in result["views"].values())
    finally:
        rig.close()
