"""Drive the real loopback UI with a disposable rig and the current run's public result."""

import csv
import math
import shutil
import threading
from contextlib import chdir
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from harness import BASE, Blocked, dump, lease, require
from journeys import NAMES


def _check_csv(rows, folder, frame):
    with np.load(folder / "capture.npz", allow_pickle=False) as data:
        xyz = data["xyz_m"][frame]
        coords = np.vstack([xyz, data["derived_xyz_m"][frame]])
        names = [
            *map(str, range(133)),
            *("synthpose:" + s for s in data["additional_marker_names"]),
            *data["derived_ids"],
        ]
        require([row["point_id"] for row in rows] == names, "Export point order changed")
        np.testing.assert_allclose(
            [float(r["time_s"]) for r in rows], data["time_s"][frame], atol=1e-9
        )
        np.testing.assert_allclose(
            [[float(row[k] or "nan") for k in ("x_m", "y_m", "z_m")] for row in rows],
            coords,
            atol=1e-8,
            equal_nan=True,
        )
        for i, row in enumerate(rows):
            require(int(row["valid"]) == np.isfinite(coords[i]).all(), "Incorrect validity flag")
            if i < len(xyz):
                count = int(data["inliers"][:, frame, i].sum())
                require(int(row["views"]) == count, "Incorrect inlier count")
                np.testing.assert_allclose(
                    float(row["rms_px"] or "nan"),
                    data["rms_px"][frame, i],
                    atol=1e-7,
                    equal_nan=True,
                )
            else:
                require(not row["rms_px"] and not row["views"], "Derived quality must be blank")
            if row["angle_name"]:
                index = list(data["angle_columns"]).index(row["angle_name"])
                np.testing.assert_allclose(
                    float(row["angle_deg"] or "nan"),
                    data["joint_angles_deg"][frame, index],
                    atol=1e-7,
                    equal_nan=True,
                )
            else:
                require(not row["angle_deg"], "Point without a defined angle retained one")


def _shoulder(scene, folder, frame):
    """Independently project ID 5 in the default public camera orbit."""
    with np.load(folder / "capture.npz", allow_pickle=False) as data:
        xyz = data["xyz_m"]
        sample = xyz[frame]
        center = sample[[11, 12]].mean(axis=0)
        heights = xyz[:, [0, 7, 8, 9, 10, 99, 120], 2]
        height = max(0.94, (np.nanmax(heights[heights < 2.6]) + 0.1) / 2)
        center[2] = height
        x, y, z = sample[5] - center
    rect = scene.bounding_box()
    w, h = round(rect["width"]), round(rect["height"])
    yaw, pitch = 1.84, 0.16
    depth = math.sin(yaw) * x - math.cos(yaw) * y
    d = math.cos(pitch) * depth + math.sin(pitch) * z
    factor = min((w - 46) / 2.24, (h - 56) / (height * 2 + 0.2)) * 5 / max(2.6, 5 - d)
    return {
        "x": w * 0.50 + (math.cos(yaw) * x + math.sin(yaw) * y) * factor,
        "y": h * 0.52 + (math.sin(pitch) * depth - math.cos(pitch) * z) * factor,
    }


def studio(run):
    from playwright.sync_api import expect, sync_playwright

    from motioncapture.devices import VIRTUAL
    from motioncapture.simulation import LED_PIXELS
    from motioncapture.studio import OperatorServer, Station

    folder = run.out / "sample"
    if not (folder / "review.html").is_file():
        raise Blocked("Requires this run's own demo result")
    output = run.out / "studio"
    output.mkdir()
    errors, external, actions = [], [], []
    with chdir(run.work), sync_playwright() as pw:
        station = Station(run.work / "station", True)
        shutil.copytree(folder, station.library.results / "demo")
        basic = run.out / "sample-basic"
        shutil.copytree(basic, station.library.results / "basic")
        station.library.refresh()
        with OperatorServer(station) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page(
                    viewport={"width": 1366, "height": 768}, locale="zh-CN", color_scheme="light"
                )
                page.set_default_timeout(10000)
                page.on("pageerror", lambda exc: errors.append(str(exc)))

                def record_request(r):
                    if not r.url.startswith((server.origin + "/", "blob:", "data:")):
                        external.append(r.url.partition(":")[0])

                page.on("request", record_request)
                page.goto(server.origin + "/#" + server.token)

                def button(name):
                    return page.get_by_role("button", name=name, exact=True)

                def click(name):
                    button(name).click()
                    actions.append(name)

                def shot(name):
                    page.screenshot(path=output / (name + ".png"))
                    (output / (name + ".aria.txt")).write_text(
                        page.locator("body").aria_snapshot(), encoding="utf-8"
                    )

                expect(page.locator("#simulation")).to_be_visible()
                click("设置")
                expect(page.locator("#app-version")).to_contain_text(station.runtime["version"])
                with patch("motioncapture.updates.fetch_release", return_value="v99.1.0"):
                    click("检查更新")
                    expect(page.locator("#update-message")).to_contain_text("v99.1.0")
                    expect(button("前往 GitHub")).to_be_visible()
                    shot("update-fixture")
                click("关闭设置")
                expect(page.locator("#update-banner")).to_be_visible()
                click("稍后")
                expect(page.locator("#update-banner")).to_be_hidden()
                click("设置")
                click("环境与模型")
                expect(page.locator("#module-list")).to_contain_text("基础人体")
                expect(page.locator("#environment")).to_contain_text("ONNX Runtime")
                expect(button("导入离线包")).to_be_visible()
                click("管理")
                expect(button("基础人体 离线导入")).to_be_visible()
                click("完成")
                shot("components")
                click("返回设置")
                click("环境与模型")
                click("关闭环境与模型")
                click("设置")
                click("数据目录与归档")
                expect(page.locator("#data-path")).to_contain_text("station")
                expect(page.locator("#data-volume")).to_contain_text("GB")
                shot("storage")
                click("关闭数据管理")
                click("设置")
                profiles = page.locator("#anatomy")
                method = page.get_by_role("combobox", name="三维重建方式")
                expect(method).to_have_value("joint")
                for variant in ("classic", "robust", "joint"):
                    method.select_option(variant)
                    expect(method).to_have_value(variant)
                expect(profiles).to_have_value("basic")
                expect(profiles).to_contain_text("基础 133 点")
                profiles.select_option("anatomical")
                expect(profiles).to_have_value("anatomical")
                expect(profiles).to_contain_text("解剖 168 点")
                shot("pose-profiles")
                profiles.select_option("basic")
                click("关闭设置")
                for name, d in zip(NAMES, VIRTUAL):
                    page.locator("#port-" + name).select_option(d.id)
                click("连接预览")
                expect(page.locator("#connected")).to_have_text("4/4 已连接")
                expect(page.locator(".picture img:visible")).to_have_count(4)
                handles = [v.source for v in station.rig.views.values()]
                click("镜头标定")
                expect(page.locator(".corners:visible")).to_have_count(4)
                click("深色")
                shot("equipment-dark")
                click("浅色")
                shot("equipment-light")
                click("开始拍摄")
                expect(page.locator(".sweep:visible")).to_have_count(4)
                expect(page.locator("#instruction")).to_contain_text("实时估计")
                expect(page.locator(".sweep.enough:visible")).to_have_count(4, timeout=25000)
                shot("sweep-live")
                click("停止拍摄")
                expect(page.locator("#calibration-progress")).to_contain_text(
                    "镜头标定通过", timeout=45000
                )
                for report in station.calibration.status()["reports"].values():
                    require(report["cached_samples"] > 0, "Live samples were not reused")
                    require(report["views"] >= 12 and report["tilt_span_deg"] >= 15, "Bad fit")
                shot("sweep-final")
                click("录制与解析")
                mode = page.get_by_role("combobox", name="录制对时方式")
                expect(mode).to_have_value("host")
                expect(page.locator("#mark")).to_be_hidden()
                expect(button("开始录制")).to_be_enabled()
                click("开始录制")
                expect(mode).to_be_disabled()
                expect(page.locator("#record-help")).to_contain_text("垂臂自然站立")
                expect(button("模拟闪灯")).to_be_hidden()
                shot("record-no-led")
                expect(page.locator("#record-help")).to_contain_text("双臂向外展开")
                click("停止录制")
                expect(button("文件详情")).to_be_visible(timeout=30000)
                require(not station.motion["led_rois"], "Unexpected light markers in no-LED take")
                require(station.review["method"] == "host", "Expected measured arrival times")
                click("对时复核")
                expect(page.locator("#sync-summary")).to_contain_text("未经闪光验证")
                shot("review-no-led")
                click("关闭对时")
                mode.select_option("led")
                expect(button("开始录制")).to_be_disabled()
                page.locator("#mark").click()
                page.locator(".picture").first.click(position={"x": 5, "y": 135})
                for i, (x, y) in enumerate(LED_PIXELS):
                    tile = page.locator(".picture").nth(i)
                    box = tile.bounding_box()
                    scale = min(box["width"] / 1920, box["height"] / 1080)
                    tile.click(
                        position={
                            "x": box["width"] / 2 + (x - 960) * scale,
                            "y": box["height"] / 2 + (y - 540) * scale,
                        }
                    )
                    expect(page.locator("#mark")).to_contain_text(f"{i + 1}/4")
                rois = station.rois.copy()
                require(
                    all(
                        max(abs(u - a), abs(v - b)) <= 6
                        for (u, v), (a, b) in zip(rois.values(), LED_PIXELS)
                    ),
                    "LED mapping lost the original image coordinates",
                )
                page.locator("#mark").click()
                click("开始录制")
                expect(button("停止录制")).to_be_visible()
                click("深色")
                shot("record-dark")
                page.set_viewport_size({"width": 1920, "height": 1080})
                click("浅色")
                shot("record-light")
                require(
                    handles == [v.source for v in station.rig.views.values()],
                    "Theme reopened a device",
                )
                require(rois == station.rois, "Theme or resize moved a marker")
                click("停止录制")
                expect(button("文件详情")).to_be_visible()
                require(station.review["timing"] is None, "An unlit recording incorrectly passed")
                click("无法对时 · 选择方式")
                click("跳过 LED，使用电脑时间")
                expect(page.locator("#sync-summary")).to_contain_text("未经闪光验证")
                require(station.review["automatic"]["errors"], "Lost the failed LED evidence")
                shot("review-fallback")
                click("关闭对时")
                mode.select_option("host")
                expect(page.locator("#mark")).to_be_hidden()
                expect(page.locator('.led-cross[visibility="visible"]')).to_have_count(0)
                click("设备与标定")
                click("设备连接")
                click("关闭预览")
                click("回放与导出")
                scene = page.locator("#mc-scene")
                expect(scene).to_have_attribute("data-renderer", "blender-glb")
                expect(scene).to_have_attribute("data-bones", "168")
                expect(scene).to_have_attribute("data-asset", "skeleton-anatomy.glb")
                page.get_by_role("slider", name="播放位置").fill("50")
                scene.click(position=_shoulder(scene, folder, 50))
                expect(button("左肩")).to_have_attribute("aria-pressed", "true")
                angle = page.locator("#mc-value").inner_text()
                click("深色")
                shot("playback-dark")
                click("浅色")
                shot("playback-light")
                page.get_by_placeholder("搜索关节").fill("左肩")
                click("左肩")
                require(
                    angle == page.locator("#mc-value").inner_text(),
                    "Picking and searching disagree",
                )
                for group, label in [
                    ("头颈", "鼻"),
                    ("头颈", "颈根参考点"),
                    ("躯干", "骨盆中心"),
                    ("上肢", "右腕"),
                    ("下肢", "左膝"),
                    ("手部", "右手食指指尖"),
                    ("足部", "左足跟"),
                ]:
                    click(group)
                    if group == "手部":
                        page.locator("#mc-more").click()
                    click(label)
                    expect(page.locator("#mc-curve-label")).to_contain_text(label)
                    expect(page.locator("#mc-frame")).to_have_text("第 51 / 100 帧")
                click("导出数据")
                with page.expect_download() as download:
                    click("当前帧全部点位 CSV")
                with download.value.path().open(encoding="utf-8-sig", newline="") as f:
                    rows = list(csv.DictReader(f))
                _check_csv(rows, folder, 50)
                with page.expect_download() as archive:
                    click("完整结果 ZIP")
                with ZipFile(archive.value.path()) as bundle:
                    require(
                        set(bundle.namelist()) == {p.name for p in folder.iterdir() if p.is_file()},
                        "Archive contents differ",
                    )
                    require(
                        all(bundle.read(n) == (folder / n).read_bytes() for n in bundle.namelist()),
                        "Archive data changed",
                    )
                click("关闭导出")
                trial = page.locator("#mc-trial")
                trial.select_option("basic")
                expect(scene).to_have_attribute("data-bones", "133")
                expect(scene).to_have_attribute("data-asset", "skeleton.glb")
                expect(page.locator("#mc-layer")).to_be_hidden()
                page.locator("#mc-scrub").fill("50")
                shot("playback-basic")
                click("导出数据")
                with page.expect_download() as download:
                    click("当前帧全部点位 CSV")
                with download.value.path().open(encoding="utf-8-sig", newline="") as f:
                    basic_rows = list(csv.DictReader(f))
                _check_csv(basic_rows, basic, 50)
                click("关闭导出")
                trial.select_option("demo")
                expect(scene).to_have_attribute("data-bones", "168")
                expect(page.locator("#mc-layer")).to_be_visible()
                page.get_by_placeholder("搜索关节").fill("左膝内侧")
                click("左膝内侧")
                expect(page.locator("#mc-point-info")).to_contain_text("l_mknee")
                expect(page.locator("#mc-markers")).to_be_checked()
                shot("playback-anatomy")
                before = scene.screenshot()
                click("放大所选点位")
                expect(page.locator("#mc-zoom")).to_have_attribute("aria-pressed", "true")
                require(scene.screenshot() != before, "Joint close-up did not change the camera")
                page.locator("#mc-scrub").fill("50")
                expect(page.locator("#mc-point-info")).to_contain_text("l_mknee")
                shot("playback-knee")
                click("复位视角")
                expect(page.locator("#mc-zoom")).to_have_attribute("aria-pressed", "false")
                # Drive both solves via the actual settings selector. Staged
                # public inputs only, independent of both CLI export folders.
                solves = []
                with lease(BASE / "inference.lock"):
                    for choice, count in [("basic", 133), ("anatomical", 168)]:
                        click("设置")
                        profiles.select_option(choice)
                        page.locator("#provider").select_option(run.device)
                        click("解析公开样例")
                        expect(button("取消解析")).to_be_visible()
                        expect(button("取消解析")).to_be_hidden(timeout=600000)
                        require(not station.notice, station.notice)
                        expect(button("查看回放")).to_be_visible()
                        click("查看回放")
                        expect(scene).to_have_attribute("data-bones", str(count))
                        expect(trial).to_have_value(station.result["id"])
                        entry = station.result["metrics"]
                        require(entry["reconstruction"]["method"] == "joint", "Wrong reconstruction")
                        expect(page.locator("#mc-method")).to_contain_text("联合优化")
                        provider = (
                            "CUDAExecutionProvider"
                            if run.device == "cuda"
                            else "CPUExecutionProvider"
                        )
                        require(entry["provider"] == provider, "Wrong provider for studio solve")
                        require(entry["anatomy"] == (count == 168), "Wrong pose model")
                        require(
                            ("SynthPose-B" in entry["models"]) == (count == 168),
                            "Wrong weights for selected pose model",
                        )
                        require(entry["frames"] == 100, "Missing studio poses")
                        solves.append(
                            {
                                "bones": count,
                                "provider": entry["provider"],
                                "models": list(entry["models"]),
                                "frames": entry["frames"],
                            }
                        )
                        shot("studio-solve-" + str(count))
                require(not errors and not external, "Browser errors or external requests")
                return {
                    "actions": len(actions),
                    "csv_points": len(rows),
                    "basic_csv_points": len(basic_rows),
                    "bones": [168, 133, 168],
                    "solves": solves,
                    "renderer": "blender-glb",
                    "external": external,
                }
            finally:
                browser.close()
                server.shutdown()
                thread.join()
                dump(
                    output / "actions.json",
                    {"actions": actions, "page_errors": errors, "external": external},
                )
