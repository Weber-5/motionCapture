"""Drive the camera parameters dialog with four isolated, encoded loopback streams."""

import sys
import threading
from contextlib import chdir

from harness import ROOT, dump, require


def wifi_sources(run):
    from playwright.sync_api import expect, sync_playwright

    from motioncapture.studio import OperatorServer, Station

    sys.path.insert(0, str(ROOT / "tests"))
    try:
        from rng_peer import phones
    finally:
        sys.path.pop(0)

    out = run.out / "wifi"
    out.mkdir()
    events, errors, external = [], [], []
    # phones() replaces native discovery and addresses before station construction.
    with (
        chdir(run.work),
        phones() as peers,
        sync_playwright() as pw,
        OperatorServer(Station(run.work / "wifi-station")) as server,
    ):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = pw.chromium.launch(headless=True)
        try:
            p = browser.new_page(viewport={"width": 1366, "height": 768}, locale="zh-CN")
            p.set_default_timeout(8000)
            p.on("pageerror", lambda e: errors.append(str(e)))

            def request(r):
                if not r.url.startswith((server.origin + "/", "blob:", "data:")):
                    external.append(r.url.partition(":")[0])

            p.on("request", request)
            p.goto(server.origin + "/#" + server.token)

            def click(name):
                p.get_by_role("button", name=name, exact=True).click()
                events.append(name)

            def shot(name):
                p.screenshot(path=out / (name + ".png"))
                (out / (name + ".aria.txt")).write_text(
                    p.locator("body").aria_snapshot(), encoding="utf-8"
                )

            labels = ["01 左前", "02 右前", "03 左后", "04 右后"]
            for i, peer in enumerate(peers):
                click(labels[i] + " 参数")
                click("Wi-Fi 手机")
                if i == 0:
                    p.locator("#phone-ip").fill(peer.phone.host)
                    click("添加 IP")
                    expect(p.locator("#phone-device")).to_have_value(peer.phone.id)
                if i == 1:
                    click("搜索手机")
                    expect(p.locator("#phone-device option")).to_have_count(4)
                    p.locator("#phone-device").select_option(peers[0].phone.id)
                    expect(p.locator("#phone-message")).to_contain_text("已分配")
                p.locator("#phone-device").select_option(peer.phone.id)
                if i == 3:
                    click("读取镜头")
                    expect(p.locator("#phone-lens option")).to_have_count(3)
                    p.locator("#phone-lens").select_option("0")
                    p.locator("#phone-codec").select_option("HEVC")
                    p.locator("#phone-rotation").select_option("180")
                    shot("01-settings")
                click("用于当前机位")
                expect(p.locator("#controls")).not_to_be_visible()
                for j in range(i + 1):
                    expect(p.locator(f"#port-cam0{j + 1}")).to_have_value(peers[j].phone.id)
            require(
                [v.starts for v in peers] == [0, 0, 0, 1],
                "Unexpected phone access before preview",
            )
            click("连接预览")
            expect(p.locator("#connected")).to_have_text("4/4 已连接")
            expect(p.locator(".picture img:visible")).to_have_count(4)
            expect(p.locator("#step-intrinsics")).to_be_enabled()
            shot("02-four-phones")
            click("04 右后 参数")
            expect(p.locator("#phone-stream")).to_contain_text("HEVC")
            expect(p.locator("#phone-stats")).to_contain_text("84%")
            for label in ("锁定曝光", "锁定白平衡", "锁定对焦"):
                click(label)
                expect(p.get_by_role("button", name=label, exact=True)).to_have_attribute(
                    "aria-pressed", "true"
                )
            shot("03-live")
            click("关闭摄像头设置")
            click("深色")
            peers[3].drop.set()
            expect(p.locator("#connected")).to_have_text("3/4 已连接")
            expect(p.locator("#connected")).to_have_text("4/4 已连接")
            click("04 右后 参数")
            expect(p.get_by_role("button", name="锁定曝光", exact=True)).to_have_attribute(
                "aria-pressed", "true"
            )
            shot("04-restored")
            click("关闭摄像头设置")
            click("关闭预览")
            expect(p.locator("#connected")).to_have_text("0/4 已连接")
            require(
                not errors and not external,
                "Local studio UI error or unexpected browser request",
            )
            return {
                "actions": len(events),
                "phones": 4,
                "codecs": ["H264", "HEVC"],
                "restored": True,
            }
        finally:
            browser.close()
            server.shutdown()
            thread.join()
            dump(
                out / "actions.json",
                {"actions": events, "errors": errors, "external": external},
            )
