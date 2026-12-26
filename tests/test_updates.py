"""Release matching, desktop notifications, cache expiry and offline failures."""

import io
import json
import os
import ssl
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest

from motioncapture import updates
from motioncapture.studio import OperatorServer, Station


def release(tag, edition="NVIDIA", **fields):
    return {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "assets": [
            {
                "name": f"MotionCapture-{tag.removeprefix('v')}-Windows-x64-{edition}-setup.exe",
                "state": "uploaded",
                "browser_download_url": "https://example.invalid/file",
            }
        ],
        "html_url": "https://example.invalid/tag",
        **fields,
    }


def test_select_highest_stable_matching_published_installer():
    items = [
        release("v11.0.0", prerelease=True),
        release("v12.0.0", draft=True),
        release("v13.0.0", assets=[]),
        release(
            "v14.0.0",
            assets=[{"name": "MotionCapture-14.0.0-Windows-x64-NVIDIA-setup.exe", "state": "new"}],
        ),
        release(
            "v15.0.0",
            assets=[
                {"name": "MotionCapture-15.0.0-Windows-arm64-NVIDIA-setup.exe", "state": "uploaded"}
            ],
        ),
        release("v9.10.3"),
        release("v9.9.12"),
        release("v9.10.2"),
        release("10.0.0", "CPU"),
        release("v9.11.1-rc.1"),
        release("v99.0.0/../../"),
        {"tag_name": {}, "assets": None},
        None,
    ]
    assert updates.select_release(items, "NVIDIA") == "v9.10.3"
    assert updates.select_release(items, "CPU") == "10.0.0"
    assert updates.select_release(items[:5], "NVIDIA") is None
    with pytest.raises(TypeError):
        updates.select_release({"message": "error"}, "CPU")


@pytest.mark.parametrize("tag", ["v1.2", "v1.0.0\n", "v1.0.0?redir=...", "v01.2.3", None, []])
def test_invalid_tags_are_never_opened(tag):
    assert updates.version(tag) is None


def test_fetch_uses_fixed_public_endpoint_verified_tls_and_bounded_response(monkeypatch):
    data = json.dumps([release("v1.2.3")]).encode()

    class Client:
        def open(self, req, timeout):
            assert 0 < timeout < 15
            assert req.full_url == updates.RELEASES and req.get_method() == "GET"
            assert req.data is None and {k.lower() for k in req.headers} == {
                "user-agent",
                "accept",
            }
            return io.BytesIO(data)

    def build(redirect, https):
        assert redirect.redirect_request() is None
        assert https._context.verify_mode == ssl.CERT_REQUIRED
        assert https._context.check_hostname
        return Client()

    monkeypatch.setattr(updates, "build_opener", build)
    assert updates.fetch_release("NVIDIA") == "v1.2.3"
    data = b"x" * (updates.MAX_RESPONSE + 1)
    with pytest.raises(ValueError, match="size"):
        updates.fetch_release("NVIDIA")


def test_offline_check_is_nonblocking_and_does_not_replace_previous_release(scratch, monkeypatch):
    monitor = updates.ReleaseMonitor(scratch / "updates.json", "NVIDIA")
    release_gate = threading.Event()
    calls = []

    def delayed(edition):
        calls.append(edition)
        release_gate.wait(5)
        return "v8.7.6"

    monkeypatch.setattr(updates, "fetch_release", delayed)
    monitor.check()
    monitor.check()
    assert monitor.snapshot()["checking"]
    release_gate.set()
    monitor.thread.join(3)
    assert calls == ["NVIDIA"]
    assert monitor.snapshot()["available"] == "8.7.6"
    first_check = monitor.checked
    for error in (URLError("offline"), HTTPError("", 403, "limit", {}, None), ValueError()):

        def failure(_edition, fault=error):
            raise fault

        monkeypatch.setattr(updates, "fetch_release", failure)
        monitor.check()
        monitor.thread.join(3)
        status = monitor.snapshot()
        assert status["error"] and not status["checking"]
        assert status["checked"] == first_check and status["available"] == "8.7.6"


def test_preference_and_daily_cache_are_persistent_and_edition_aware(scratch, monkeypatch):
    path = scratch / "updates.json"
    calls = []
    monkeypatch.setattr(updates, "fetch_release", lambda e: calls.append(e) or "v0.1.0")
    monitor = updates.ReleaseMonitor(path, "CPU")
    monitor.set_enabled(False)
    disabled = updates.ReleaseMonitor(path, "CPU")
    disabled.check(automatic=True)
    assert not calls and not disabled.snapshot()["enabled"]
    disabled.check()
    disabled.thread.join(3)
    assert calls == ["CPU"] and disabled.snapshot()["available"] is None
    disabled.set_enabled(True)
    fresh = updates.ReleaseMonitor(path, "CPU")
    fresh.check(automatic=True)
    assert fresh.thread is None and calls == ["CPU"]
    other = updates.ReleaseMonitor(path, "NVIDIA")
    other.check(automatic=True)
    other.thread.join(3)
    assert calls[-1] == "NVIDIA"
    expiry = updates.ReleaseMonitor(path, "NVIDIA")
    expiry.checked = int(time.time()) - updates.INTERVAL
    expiry.check(automatic=True)
    expiry.thread.join(3)
    assert len(calls) == 3
    with pytest.raises(ValueError):
        expiry.set_enabled("no")


def test_manual_check_isolated_from_simulated_recording_and_opens_only_selected_tag(
    scratch, monkeypatch
):
    monkeypatch.chdir(scratch)
    calls = []
    opened = []
    monkeypatch.setattr(updates, "fetch_release", lambda e: calls.append(e) or "v4.2.1")
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(updates.webbrowser, "open_new_tab", lambda url: opened.append(url) or True)
    with OperatorServer(Station(scratch / "studio-simulated", True), check_updates=True) as srv:
        station = srv.station
        assert not calls and station.updates.thread is None
        with pytest.raises(ValueError, match="暂无"):
            station.action({"op": "open-update", "url": "file:///other"})
        station.action({"op": "auto-updates", "enabled": False})
        station.action({"op": "check-updates"})
        station.updates.thread.join(3)
        status = station.snapshot()
        assert not status["job"] and not status["notice"] and not opened
        assert status["updates"]["available"] == "4.2.1"
        station.action({"op": "open-update", "url": "file:///other"})
        assert opened == ["https://github.com/Weber-5/motionCapture/releases/tag/v4.2.1"]


def test_damaged_cache_and_stale_url_are_ignored(scratch):
    path = scratch / "updates.json"
    for contents in ("", "{", "[]", '{"enabled": false,"tag":"v7.0.0"}'):
        path.write_text(contents, encoding="utf-8")
        assert not updates.ReleaseMonitor(path, "CPU").snapshot()["available"]
    path.write_text(
        json.dumps(
            {
                "current": updates.__version__,
                "edition": "CPU",
                "checked": int(time.time()),
                "tag": "v1.0.0#redirect",
            }
        )
    )
    with pytest.raises(ValueError, match="暂无"):
        updates.ReleaseMonitor(path, "CPU").open_release()


def test_server_checks_only_normal_idle_sessions_and_throttles_failures(scratch, monkeypatch):
    calls = []

    def fail(edition):
        calls.append(edition)
        raise URLError("offline")

    monkeypatch.setattr(updates, "fetch_release", fail)
    monitor = updates.ReleaseMonitor(scratch / "updates.json", "CPU")
    rig = SimpleNamespace(simulate=False, views={}, clip=None)
    station = SimpleNamespace(updates=monitor, rig=rig, job=None, close=lambda: None)
    with OperatorServer(station, check_updates=True) as server:
        for station.job, rig.views, rig.clip in (
            ({"kind": "solve"}, {}, None),
            (None, {"cam01": object()}, None),
            (None, {}, object()),
        ):
            server.next_check = 0
            server.service_actions()
            assert not calls
        rig.clip = None
        server.next_check = 0
        server.service_actions()
        monitor.thread.join(3)
        assert monitor.snapshot()["error"]
        server.next_check = 0
        server.service_actions()
        assert calls == ["CPU"]
