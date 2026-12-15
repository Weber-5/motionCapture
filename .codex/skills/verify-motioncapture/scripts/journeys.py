"""Checks against the project's CLI, public USB API and persisted files."""

import csv
import json
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from fractions import Fraction

import av
import cv2
import numpy as np
from harness import ROOT, Blocked, digest, dump, require

NAMES = ("cam01", "cam02", "cam03", "cam04")


def native(run):
    """Build a private copy and enumerate names only. Never open a video device."""
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if not shell or not (ROOT / "native/build.ps1").exists():
        raise Blocked("Windows Build Tools and native/build.ps1 required")
    source = run.work / "native"
    source.mkdir()
    for name in ("build.ps1", "uvc.cpp"):
        shutil.copyfile(ROOT / "native" / name, source / name)
    rc = run.process(
        "build", [shell, "-NoProfile", "-NonInteractive", "-File", source / "build.ps1"]
    )
    exe = run.work / ".local/native/uvc.exe"
    require(rc == 0 and exe.is_file(), "Native build failed. See build logs.")
    listed = subprocess.run(
        [exe, "--list"],
        cwd=run.work,
        capture_output=True,
        encoding="utf-8",
        timeout=12,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    require(listed.returncode == 0, "Native device enumeration failed")
    from motioncapture.devices import parse_devices

    count = len(parse_devices(listed.stdout))
    # The output contains device paths. Only persist the count.
    return {
        "command": "uvc.exe --list",
        "exit": listed.returncode,
        "count": count,
        "binary_sha256": digest(exe),
        "stream_opened": False,
    }


def boards(run):
    for floor in (False, True):
        file = "floor.svg" if floor else "board.svg"
        args = ["board"] + (["--floor"] if floor else [])
        result, _ = run.cli("make-" + file, *args)
        path = run.work / ".local" / file
        size = ("840mm", "594mm") if floor else ("420mm", "297mm")
        svg = ET.parse(path).getroot()
        paper = "A1" if floor else "A3"
        require(
            (svg.get("width"), svg.get("height")) == size and paper in result,
            f"{paper} drawing has wrong dimensions",
        )
        ink = svg.find("{http://www.w3.org/2000/svg}path")
        require(
            ink is not None and ink.get("d", "").count("M") >= 24, "Board has no marker pattern"
        )
        original = digest(path)
        shutil.copyfile(path, run.out / file)
        run.cli("duplicate-" + file, *args, expected=2)
        require(digest(path) == original, "Refusing overwrite changed an existing SVG")
    run.cli("custom-board", "board", "another/target.svg")
    require(
        digest(run.work / "another/target.svg") == digest(run.out / "board.svg"),
        "Wrong custom board",
    )
    return {"targets": ["A3 45mm", "A1 90mm"], "overwrite": "rejected"}


def recorded_files(root, info, field_run):
    """Independently count decoded frames, timestamps and oversize gaps."""
    stats = {}
    require(info.get("simulated") is (not field_run), "Wrong evidence type")
    require(
        set(info["devices"]) == set(NAMES) and len(set(info["devices"].values())) == 4,
        "Expected four independent cameras",
    )
    stage = info["stage"]
    for name in NAMES:
        video = root / name / (stage + ".mkv")
        timing = video.with_suffix(".timestamps.csv")
        with timing.open(encoding="ascii", newline="") as f:
            rows = list(csv.DictReader(f))
        pts = np.array([int(x["source_ns"]) for x in rows], dtype=np.int64)
        hosts = np.array([int(x["host_ns"]) for x in rows], dtype=np.int64)
        require(
            len(pts) > 1 and np.all(np.diff(pts) > 0) and np.all(np.diff(hosts) >= 0),
            f"{name}: invalid camera/host sequence",
        )
        with av.open(str(video)) as f:
            require(len(f.streams) == 1 and len(f.streams.video) == 1, f"{name}: not video only")
            stream = f.streams.video[0]
            require(stream.codec_context.name == "mjpeg", f"{name}: expected MJPEG")
            times = []
            for frame in f.decode(stream):
                require((frame.width, frame.height) == (1920, 1080), f"{name}: wrong frame size")
                times.append(float(frame.pts * frame.time_base))
        require(info["streams"][name]["frames"] == len(times) == len(pts), f"{name}: lost frames")
        t = (pts - pts[0]) / 1e9
        np.testing.assert_allclose(np.array(times) - times[0], t, rtol=0, atol=0.00051)
        fps = (len(t) - 1) / float(t[-1])
        gaps = int((np.diff(t) > 1.6 / 30).sum())
        require(gaps == info["streams"][name]["gaps"], f"{name}: wrong gap count")
        stats[name] = {
            "frames": len(times),
            "fps": round(fps, 4),
            "duration_s": round(float(t[-1]), 4),
            "gaps": gaps,
            "max_gap_ms": round(float(np.diff(t).max()) * 1000, 3),
        }
    return stats


def simulated(run):
    from motioncapture.rig import Rig

    rig = Rig(simulate=True)
    events = []
    try:
        devices = dict(zip(NAMES, [d.id for d in rig.enumerate()], strict=True))
        rig.connect(devices)
        deadline = time.monotonic() + 10
        while not rig.status()["ready"]:
            if time.monotonic() > deadline:
                raise RuntimeError("No live virtual camera previews")
            time.sleep(0.02)
        events.append(["connect", list(rig.status()["views"])])
        initial = rig.status()["views"]
        for name in NAMES:
            data = rig.preview(name)
            preview = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
            require(
                preview.shape[:2] == (540, 960) and preview.std() > 5, "Empty/incorrect preview"
            )
            (run.out / (name + ".jpg")).write_bytes(data)
        rig.set("cam01", "exposure", -7)
        views = rig.status()["views"]
        require(views["cam01"]["controls"]["exposure"]["value"] == -7, "Exposure not applied")
        for name in NAMES[1:]:
            require(
                views[name]["controls"] == initial[name]["controls"], "Another camera was changed"
            )
        events.append(["cam01 exposure -7", views["cam01"]["controls"]["exposure"]])
        dest = run.work / "virtual-recording"
        rig.start(dest, "floor")
        events.append(["start floor", rig.status()["recording"]])
        deadline = time.monotonic() + 8
        while min(v["recorded"] for v in rig.status()["views"].values()) < 12:
            require(time.monotonic() < deadline, "Missing virtual frames")
            time.sleep(0.02)
        rig.stop()
        require(rig.status()["recording"] is None, "Stop did not finish")
        events.append(["stop", rig.status()["recording"]])
    finally:
        rig.close()
        events.append(["close", len(rig.status()["views"])])
        dump(run.out / "virtual-actions.json", events)
    require(not rig.status()["views"], "Virtual cameras still active")
    info = json.loads((dest / "usb.capture.json").read_text("utf-8"))
    dump(run.out / "virtual.capture.json", info)
    stats = recorded_files(dest, info, False)
    for name in NAMES:
        require(stats[name]["frames"] >= 12, "Short virtual recording")
        shutil.copyfile(dest / name / "floor.timestamps.csv", run.out / (name + ".timestamps.csv"))
    return stats


def field(run, take):
    if not take:
        raise Blocked(
            "No real four-camera recording supplied. Use -Take on a completed local motion take."
        )
    from motioncapture.recording import load_clip

    raw = json.loads((take / "usb.capture.json").read_text("utf-8"))
    if raw.get("simulated") is not False:
        raise Blocked("Cannot use synthetic or unlabelled input as hardware evidence")
    info = load_clip(take, "motion")
    stats = recorded_files(take, info, True)
    dump(run.out / "field-counts.json", stats)
    for name, v in stats.items():
        require(
            v["duration_s"] + 1 / 30 >= 599.999 and v["fps"] >= 29.5,
            f"{name}: need ten minutes at >=29.5 fps",
        )
    return {
        "statistics": stats,
        "scope": "file integrity only. Independent physical checks still required",
    }


def led(run):
    """Exercise actual encoded frames at 30 fps. LED sequences are disposable stimuli."""
    from motioncapture.sync import scan_led

    paths, rois = {}, {}
    for i, name in enumerate(NAMES):
        paths[name] = run.work / f"{name}.mkv"
        cx, cy = 50 + i * 12, 45
        rois[name] = (cx, cy)
        with av.open(str(paths[name]), "w") as movie:
            stream = movie.add_stream("mjpeg", rate=30)
            stream.width, stream.height, stream.pix_fmt = 160, 90, "yuvj420p"
            for n in range(165):
                img = np.full((90, 160, 3), 220 if n == 50 else 30, np.uint8)
                if any(start + i <= n < start + i + 9 for start in [15, 75, 135]):
                    img[cy - 6 : cy + 6, cx - 6 : cx + 6] = 250
                frame = av.VideoFrame.from_ndarray(img, format="bgr24")
                for packet in stream.encode(frame):
                    movie.mux(packet)
            for packet in stream.encode():
                movie.mux(packet)
    report = scan_led(paths, rois)
    dump(run.out / "led.json", report)
    np.testing.assert_allclose(report["clocks"], [[1, i / 30] for i in range(4)], atol=0.001)
    require(max(map(abs, report["check_residual_ms"])) < 1.1, "Independent middle pulse failed")
    return {"input": "4 synthetic 30 fps clips", "offsets_s": [p[1] for p in report["clocks"]]}


def calibration(run):
    """Build public-format board videos and calibrate through the real CLI."""
    from motioncapture.simulation import CORNERS, board_frame, lens_frame, virtual_camera

    centers = []
    for index, name in enumerate(NAMES):
        camera = virtual_camera(index)
        centers.append(camera.center)
        path = run.work / "sweep" / name
        path.mkdir(parents=True)
        for stage in ("intrinsics", "floor"):
            with av.open(str(path / f"{stage}.mkv"), "w") as f:
                video = f.add_stream("mjpeg", rate=30)
                video.width, video.height, video.pix_fmt = 1920, 1080, "yuvj420p"
                for pose in range(24 if stage == "intrinsics" else 1):
                    img = (
                        lens_frame(camera, pose)
                        if stage == "intrinsics"
                        else board_frame(camera.project(CORNERS * [2, -2, 2]))
                    )
                    data = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
                    for n in range(12):
                        packet = av.Packet(data)
                        packet.stream = video
                        packet.dts = packet.pts = pose * 12 + n
                        packet.time_base = Fraction(1, 30)
                        f.mux(packet)
    inputs = ["sweep/" + name for name in NAMES]
    run.cli("calibrate", "calibrate", *inputs, "--floor-square-mm", "90", "--rig", "test.rig.json")
    result = run.work / "test.rig.json"
    reported = json.loads(result.read_text("utf-8"))
    require(reported["axes"] == "Z-up" and reported["units"] == "m", "Wrong coordinate frame")
    require([c["name"] for c in reported["cameras"]] == list(NAMES), "Missing or swapped cameras")
    measured = [-np.array(c["R"]).T @ c["t"] for c in reported["cameras"]]
    errors = np.linalg.norm(np.array(measured) - centers, axis=1)
    shutil.copyfile(result, run.out / result.name)
    require((errors < 0.03).all(), f"Simulated centre error over 30 mm: {errors}")
    _, err = run.cli(
        "bad-calibration",
        "calibrate",
        inputs[0],
        inputs[0],
        "--floor-square-mm",
        "90",
        "--rig",
        "rejected.rig.json",
        expected=2,
    )
    require(
        "uniquely named" in err and not (run.work / "rejected.rig.json").exists(),
        "Duplicate cameras were not rejected cleanly",
    )
    return {"synthetic_center_error_mm": (errors * 1000).round(3).tolist()}
