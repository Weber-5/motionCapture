"""Verify the shipped CLI and its actual offline review, using only the public demo."""

import csv
import json
import re
import shutil
from itertools import islice

import av
import numpy as np
from harness import HERE, Blocked, digest, dump, require
from journeys import NAMES

BENDS = {
    "left_knee": (11, 13, 15),
    "right_knee": (12, 14, 16),
    "left_elbow": (5, 7, 9),
    "right_elbow": (6, 8, 10),
}


def inspect_export(folder, count, with_markers):
    with np.load(folder / "capture.npz", allow_pickle=False) as data:
        xyz = data["xyz_m"]
        times = data["time_s"]
        support = data["inliers"].sum(axis=0)
        require(list(data["camera_names"]) == list(NAMES), "Camera order mismatch")
        require(
            xyz.shape == (count, 168 if with_markers else 133, 3), f"Bad output shape {xyz.shape}"
        )
        require(np.all(np.diff(times) > 0), "Non-increasing result time")
        require(
            np.array_equal(np.isfinite(xyz).all(axis=2), support >= 2), "Support vs XYZ mismatch"
        )
        require((folder / "markers.csv").exists() == with_markers, "Wrong marker export")
        for file, n, offset, key in [
            ("landmarks.csv", 133, 0, "coco_wholebody_id"),
            ("markers.csv", 35, 133, "synthpose_marker"),
        ]:
            if offset and not with_markers:
                continue
            ids = data["additional_marker_names"] if offset else np.arange(n)
            with (folder / file).open("r", encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            require(len(rows) == n * count, f"Incomplete {file}")
            require(
                all(r[key] == str(ids[i % n]) for i, r in enumerate(rows)), f"{file} ID mismatch"
            )
            require(
                all(int(r["views"]) == support[i // n, i % n + offset] for i, r in enumerate(rows)),
                "CSV view counts disagree",
            )
            # Check all records, including the blank fields at missing observations.
            values = np.array(
                [
                    [
                        float(r[k]) if r[k] else np.nan
                        for k in ["x_m", "y_m", "z_m", "rms_px", "time_s"]
                    ]
                    for r in rows
                ]
            )
            np.testing.assert_allclose(
                values[:, :3],
                xyz[:, offset : offset + n].reshape(-1, 3),
                rtol=1e-6,
                atol=1e-8,
                equal_nan=True,
            )
            np.testing.assert_allclose(
                values[:, 3],
                data["rms_px"][:, offset : offset + n].ravel(),
                rtol=5.1e-5,
                atol=1e-7,
                equal_nan=True,
            )
            np.testing.assert_allclose(values[:, 4], np.repeat(times, n), atol=1e-7)
        with (folder / "angles.csv").open("r", encoding="utf-8", newline="") as stream:
            angles = list(csv.DictReader(stream))
        require(len(angles) == count, "Missing angle rows")
        np.testing.assert_allclose([float(r["time_s"]) for r in angles], times, atol=1e-6)
        for name, (a, b, c) in BENDS.items():
            # Independent angle oracle from segment lengths (law of cosines).
            lengths = lambda i, j: np.linalg.norm(xyz[:, i] - xyz[:, j], axis=-1)
            first, second, span = lengths(a, b), lengths(b, c), lengths(a, c)
            with np.errstate(invalid="ignore", divide="ignore"):
                cosine = (span**2 - first**2 - second**2) / (2 * first * second)
                expected = np.degrees(np.arccos(np.clip(cosine, -1, 1)))
            expected[(first < 1e-6) | (second < 1e-6)] = np.nan
            actual = [float(r[name + "_bend_deg"] or "nan") for r in angles]
            np.testing.assert_allclose(actual, expected, atol=0.0001, rtol=1e-6, equal_nan=True)
        valid = support[:, 5:17] >= 2
        require(
            float(valid.mean()) >= 0.90, "Public sample: fewer than 90% main joint observations"
        )
        require((folder / "review.html").is_file(), "Missing offline player")
        return {
            "frames": count,
            "main_complete_frames": int(valid.all(axis=1).sum()),
            "main_coverage": round(float(valid.mean()), 5),
            "rows": count * 133,
            "marker_rows": count * 35 if with_markers else 0,
        }


def import_clips(run, generated):
    # Reuse the demo calibration, not nominal plan geometry, to import a short clip.
    with np.load(generated / "capture.npz", allow_pickle=False) as data:
        cams = []
        for i, name in enumerate(NAMES):
            cams.append(
                {
                    "name": name,
                    "size": data["camera_size_wh"][i].tolist(),
                    "K": data["K"][i].tolist(),
                    "R": data["R"][i].tolist(),
                    "t": data["t_m"][i].tolist(),
                    "distortion": data[f"distortion_{i}"].tolist(),
                }
            )
    rig = run.work / "import.rig.json"
    dump(rig, {"schema": 1, "axes": "Z-up", "units": "m", "cameras": cams})
    for name in NAMES:
        target = run.work / "input" / name
        target.mkdir(parents=True)
        video = run.work / ".local/demo/videos" / f"{name}.mp4"
        with av.open(str(video)) as src, av.open(str(target / "motion.mp4"), "w") as dest:
            stream = dest.add_stream("libx264", rate=60)
            stream.options = {"preset": "ultrafast", "crf": "15"}
            stream.width, stream.height = cams[NAMES.index(name)]["size"]
            stream.pix_fmt = "yuv420p"
            for idx, frame in enumerate(islice(src.decode(video=0), 12)):
                image = av.VideoFrame.from_ndarray(frame.to_ndarray(format="bgr24"), format="bgr24")
                image.pts = idx
                for packet in stream.encode(image):
                    dest.mux(packet)
            for packet in stream.encode():
                dest.mux(packet)
    args = ["solve", "input", "--rig", rig.name, "--device", run.device]
    run.cli("missing-sync", *args, "--output", "rejected", expected=2)
    require(not (run.work / "rejected").exists(), "Rejected input created an output")
    modes = {
        "synced": ["--synced"],
        "events": ["--events", *[n + "=0,0.15" for n in reversed(NAMES)]],
    }
    for mode, flags in modes.items():
        run.cli("solve-" + mode, *args, *flags, "--output", mode)
        inspect_export(run.work / mode, 12, False)
        shutil.copyfile(run.work / mode / "angles.csv", run.out / (mode + "-angles.csv"))
    with (
        np.load(run.work / "events/capture.npz") as a,
        np.load(run.work / "synced/capture.npz") as b,
    ):
        np.testing.assert_allclose(a["time_s"], b["time_s"], atol=1e-8)
        np.testing.assert_allclose(
            a["xyz_m"][:, 5:17], b["xyz_m"][:, 5:17], atol=0.002, rtol=0, equal_nan=True
        )
    before = digest(run.work / "synced/angles.csv")
    run.cli("no-overwrite", *args, "--synced", "--output", "synced", expected=2)
    require(digest(run.work / "synced/angles.csv") == before, "Existing export was changed")


def reference(run, imports, both):
    dest = run.out / "sample"
    args = [
        "demo",
        "--device",
        run.device,
        "--anatomy",
        "--compare-views",
        "--refine-frames",
        "50",
        "--output",
        dest,
    ]
    out, _ = run.cli("demo", *args)
    provider = "CUDAExecutionProvider" if run.device == "cuda" else "CPUExecutionProvider"
    require(provider in out, "Missing requested provider")
    for name in NAMES:
        require(re.search(name + r"\s+100 frames", out), f"Unexpected decoded length: {name}")
    payload = out[out.index("{") :]
    comparison, end = json.JSONDecoder().raw_decode(payload)
    metrics = json.loads(payload[end:])
    combinations = comparison["complete_12_point_frames"]
    require(len(combinations) == 11 and comparison["frames"] == 50, "Bad view comparison")
    require(metrics["frames"] == 100, "Wrong reconstruction length")
    summary = inspect_export(dest, 100, True)
    require(
        summary["main_coverage"] == metrics["coverage"]["main_12"]["views_ge_2"],
        "Coverage disagrees with stored observations",
    )
    summary["provider"] = provider
    if both:
        basic = run.out / "sample-basic"
        log, _ = run.cli(
            "demo-basic", "demo", "--device", run.device, "--refine-frames", "50", "--output", basic
        )
        require(provider in log and "SynthPose-B" not in log, "Wrong base profile")
        summary["basic"] = inspect_export(basic, 100, False)
        with np.load(basic / "capture.npz") as a, np.load(dest / "capture.npz") as b:
            np.testing.assert_array_equal(a["time_s"], b["time_s"])
    if imports:
        import_clips(run, dest)
        summary["solve_modes"] = ["--synced", "--events"]
    return summary


def player(run, acceptance):
    from playwright.sync_api import sync_playwright

    target = run.out / "sample/review.html"
    if not target.is_file():
        raise Blocked("No fresh demo review.html. Check the demo-and-exports step first.")
    output = run.out / ("v1-review" if acceptance else "player")
    output.mkdir()
    events, requests, errors = [], [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            context = browser.new_context(
                viewport={"width": 1366, "height": 768},
                locale="zh-CN",
                color_scheme="light",
                offline=True,
                service_workers="block",
            )
            context.set_default_timeout(5000)
            page = context.new_page()
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("request", lambda r: requests.append(r.url.partition(":")[0]))
            page.goto(target.as_uri(), wait_until="load")
            card = page.locator("#mc-player")
            card.wait_for(state="visible")

            def shot(name):
                # Sample settled colors even when Chromium switches scheme mid-transition.
                page.wait_for_function(
                    """() => !document.getAnimations().some(
                      a => a instanceof CSSTransition && a.playState === 'running'
                    )"""
                )
                page.screenshot(path=output / (name + ".png"), full_page=True)
                (output / (name + ".aria.txt")).write_text(card.aria_snapshot(), encoding="utf-8")

            check_profile(page, 168, target.parent, events)
            shot("01-open")
            if acceptance:
                check_v1(page, shot, events)
            else:
                inspect_player(page, shot, events, target.parent)
            basic = run.out / "sample-basic"
            page.goto((basic / "review.html").as_uri(), wait_until="load")
            check_profile(page, 133, basic, events)
            shot("06-basic")
            require(not errors, f"Page errors: {errors}")
            require(requests and set(requests) == {"file"}, f"Unexpected request types: {requests}")
        finally:
            browser.close()
            dump(
                output / "actions.json",
                {"actions": events, "requests": requests, "page_errors": errors},
            )
    return {"actions": len(events), "requests": requests, "page_errors": errors}


def check_profile(page, count, folder, events):
    from playwright.sync_api import expect

    canvas = page.locator("#mc-scene")
    expect(canvas).to_have_attribute("data-renderer", "blender-glb")
    expect(canvas).to_have_attribute("data-bones", str(count))
    expect(canvas).to_have_attribute("data-points", str(count))
    expect(page.locator("#mc-model-name")).to_contain_text(f"{count} 点")
    expect(page.locator("#mc-layer")).to_be_visible(visible=count == 168)
    with np.load(folder / "capture.npz", allow_pickle=False) as data:
        valid = np.isfinite(data["xyz_m"]).all(axis=2).sum(axis=1)
    page.locator("#mc-scrub").fill("50")
    expect(page.locator("#mc-coverage")).to_have_text(f"本帧有效 {valid[50]} / {count}")
    expect(canvas).to_have_attribute("data-renderer", "blender-glb")
    before = canvas.screenshot()
    toggle = page.locator("#mc-points")
    toggle.click()
    expect(toggle).to_have_attribute("aria-pressed", "true")
    require(canvas.screenshot() != before, "RTMW point layer did not change the image")
    toggle.click()
    expect(page.locator("#mc-scrub")).to_have_value("50")
    evidence = page.evaluate((HERE / "rig_checks.js").read_text("utf-8"))
    require(evidence["bones"] == count, "Wrong control count")
    events.append({"profile": evidence, "valid_frame_51": int(valid[50])})


def inspect_player(page, shot, events, folder):
    from playwright.sync_api import expect

    with (folder / "angles.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    with np.load(folder / "capture.npz", allow_pickle=False) as d:
        support = d["inliers"].sum(axis=0)
        error = d["rms_px"]
    card = page.locator("#mc-player")

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def click(label):
        button(label).click()
        events.append({"click": label, "frame": frame.inner_text()})

    def seek(i):
        scrub.fill(str(i))
        expect(frame).to_have_text(f"第 {i + 1} / {len(rows)} 帧")
        events.append({"seek": i, "frame": frame.inner_text()})

    frame = page.locator("#mc-frame")
    scrub = page.get_by_role("slider", name="播放位置")
    expect(page.locator("#mc-source")).to_contain_text("Pose2Sim")
    expect(card).to_contain_text("4 机位")
    expect(card).to_contain_text("Motion Capture")
    seek(0)
    expect(button("上一帧")).to_be_disabled()
    click("下一帧")
    expect(frame).to_have_text("第 2 / 100 帧")
    click("上一帧")
    expect(frame).to_have_text("第 1 / 100 帧")
    speed = page.get_by_role("combobox", name="播放速度")
    speed.select_option("0.25")
    events.append({"speed": speed.input_value()})
    click("播放")
    expect(frame).not_to_have_text("第 1 / 100 帧")
    click("暂停")
    require(int(scrub.input_value()) > 0, "Playback failed to advance")
    seek(len(rows) - 1)
    expect(button("下一帧")).to_be_disabled()
    for i in (0, len(rows) // 2, len(rows) - 1):
        seek(i)
        for title, (key, (_, joint, _)) in zip(("左膝", "右膝", "左肘", "右肘"), BENDS.items()):
            pick = page.get_by_role("button", name=re.compile("^" + title))
            pick.click()
            expect(pick).to_have_attribute("aria-pressed", "true")
            expect(page.locator("#mc-curve-label")).to_contain_text(title)
            text = pick.locator("span").inner_text()
            value = rows[i][key + "_bend_deg"]
            if value:
                require(
                    abs(float(text.rstrip("°")) - float(value)) <= 0.051, "Angle differs from CSV"
                )
            else:
                require(text == "—", "Missing angle was displayed as a number")
            expect(page.locator("#mc-support")).to_have_text(f"{support[i, joint]} / 4")
            rms = page.locator("#mc-rms").inner_text()
            if np.isfinite(error[i, joint]):
                require(abs(float(rms.split()[0]) - error[i, joint]) <= 0.051, "Wrong point RMS")
            else:
                require(rms == "—", "Missing error was displayed as a number")
            events.append({"click": title, "frame_index": i, "angle": text, "rms": rms})
    seek(50)
    layer = page.get_by_role("switch", name="解剖标志点")
    layer.check()
    expect(layer).to_be_checked()
    events.append({"markers": layer.is_checked()})
    canvas = page.locator("#mc-scene")
    before = canvas.screenshot()
    click("向右旋转 30 度")
    require(canvas.screenshot() != before, "Rotation had no visible effect")
    shot("02-elbow")
    click("向左旋转 30 度")
    for label, field, filename in (
        ("机位布局", "坐标 X", "03-layout"),
        ("多路画面", "画幅", "04-views"),
    ):
        click(label)
        click("机位 3 cam03")
        expect(button("机位 3 cam03")).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#mc-details")).to_contain_text(field)
        shot(filename)
    click("三维分析")
    expect(frame).to_have_text("第 51 / 100 帧")
    light = card.evaluate("el=>getComputedStyle(el).backgroundColor")
    page.set_viewport_size({"width": 1920, "height": 1080})
    page.emulate_media(color_scheme="dark")
    expect(card).not_to_have_css("background-color", light)
    events.append({"system_theme": "dark", "frame": frame.inner_text()})
    expect(frame).to_have_text("第 51 / 100 帧")
    shot("05-dark")
    page.reload()
    expect(frame).to_have_text("第 51 / 100 帧")
    expect(page.locator("#mc-curve-label")).to_contain_text("右肘")
    expect(speed).to_have_value("0.25")
    expect(layer).to_be_checked()
    events.append({"reload": "frame 51, right elbow, speed and marker layer retained"})
    for width, height in ((1366, 768), (1920, 1080), (360, 880)):
        page.set_viewport_size({"width": width, "height": height})
        state = card.evaluate(
            "el=>[el.clientWidth,el.scrollWidth,document.documentElement.scrollWidth]"
        )
        require(state[1] <= state[0] + 1 and state[2] <= width + 1, f"Overflow at {width}px")
        events.append({"viewport": [width, height], "widths": state})


def check_v1(page, shot, events):
    """Explicit, opt-in acceptance probe. Never pass a design image as an app."""
    from playwright.sync_api import expect

    search = page.get_by_placeholder("搜索关节")
    groups = ("头颈", "躯干", "上肢", "下肢", "手部", "足部")
    missing = [title for title in groups if not page.get_by_text(title, exact=True).count()]
    if not search.count():
        missing.append("搜索关节")
    events.append({"requested": "A playback", "missing": missing})
    if missing:
        raise Blocked("Offline v1 controls unavailable: " + ", ".join(missing))
    for label in groups:
        page.get_by_text(label, exact=True).click()
        events.append({"select_group": label})
    search.fill("左肩")
    page.get_by_role("button", name=re.compile("^左肩")).first.click()
    expect(page.locator("#mc-scene")).to_have_attribute("aria-label", re.compile("左肩"))
    events.append({"search": "左肩"})
    frame = page.locator("#mc-frame")
    now = frame.inner_text()
    for mode in ("深色", "浅色"):
        control = page.get_by_role("button", name=re.compile(mode))
        if not control.count():
            raise Blocked(f"No accessible control for {mode}")
        previous = page.locator("#mc-player").evaluate("el=>getComputedStyle(el).backgroundColor")
        control.first.click()
        expect(page.locator("#mc-player")).not_to_have_css("background-color", previous)
        expect(frame).to_have_text(now)
        expect(page.locator("#mc-scene")).to_have_attribute("aria-label", re.compile("左肩"))
        events.append({"appearance": mode, "frame": now})
        shot("left-shoulder-" + mode)
