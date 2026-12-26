"""Read-only release discovery. Only a user action can open a release page."""

import json
import os
import re
import ssl
import threading
import time
import webbrowser
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from . import __version__

REPOSITORY = "Weber-5/motionCapture"
RELEASES = f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=30"
MAX_RESPONSE = 2 * 1024**2
INTERVAL = 24 * 60 * 60
_TAG = re.compile(r"v?(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")


def version(tag):
    match = isinstance(tag, str) and _TAG.fullmatch(tag)
    return tuple(map(int, match.groups())) if match else None


def select_release(entries, edition):
    """Match a public, stable Windows installer even when a newer release is incomplete."""
    if not isinstance(entries, list):
        raise TypeError("Expected a release list")
    matches = []
    for row in entries:
        if not isinstance(row, dict) or row.get("draft") is not False:
            continue
        tag = row.get("tag_name")
        if row.get("prerelease") is not False or not version(tag):
            continue
        filename = f"MotionCapture-{tag.removeprefix('v')}-Windows-x64-{edition}-setup.exe"
        assets = row.get("assets")
        if isinstance(assets, list) and any(
            isinstance(asset, dict)
            and asset.get("name") == filename
            and asset.get("state") == "uploaded"
            for asset in assets
        ):
            matches.append(tag)
    return max(matches, key=version, default=None)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _tls():
    if os.name != "nt":
        return ssl.create_default_context()
    # Use trusted server roots and the intermediate chain sent by GitHub. The
    # Windows CA cache can also contain expired copies of intermediates.
    roots = [
        der
        for der, kind, trust in ssl.enum_certificates("ROOT")
        if kind == "x509_asn" and (trust is True or ssl.Purpose.SERVER_AUTH.oid in trust)
    ]
    return ssl.create_default_context(cadata=b"".join(roots) or None)


def fetch_release(edition):
    request = Request(
        RELEASES,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "MotionCapture"},
    )
    client = build_opener(_NoRedirect(), HTTPSHandler(context=_tls()))
    with client.open(request, timeout=7) as response:
        payload = response.read(MAX_RESPONSE + 1)
    if len(payload) > MAX_RESPONSE:
        raise ValueError("Unexpected release response size")
    return select_release(json.loads(payload), edition)


class ReleaseMonitor:
    def __init__(self, path, edition):
        self.path = Path(path)
        self.edition = edition
        self.lock = threading.Lock()
        self.enabled = True
        self.checked = 0
        self.attempt = 0
        self.tag = None
        self.error = ""
        self.checking = False
        self.thread = None
        try:
            saved = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError, RecursionError):
            return
        if not isinstance(saved, dict):
            return
        self.enabled = saved.get("enabled") is not False
        checked, tag = saved.get("checked"), saved.get("tag")
        if (
            saved.get("edition") == edition
            and saved.get("current") == __version__
            and type(checked) is int
            and 0 < checked <= time.time()
            and (tag is None or version(tag))
        ):
            self.checked, self.tag = checked, tag

    def _save(self):
        record = {
            "current": __version__,
            "edition": self.edition,
            "enabled": self.enabled,
            "checked": self.checked,
            "tag": self.tag,
        }
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with TemporaryDirectory(dir=self.path.parent) as temp:
            pending = Path(temp) / self.path.name
            pending.write_text(json.dumps(record), encoding="utf-8")
            pending.replace(self.path)

    def set_enabled(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("请指定是否自动检查更新")
        with self.lock:
            previous, self.enabled = self.enabled, enabled
            try:
                self._save()
            except OSError as exc:
                self.enabled = previous
                raise ValueError("无法保存更新设置") from exc

    def check(self, *, automatic=False):
        with self.lock:
            now = time.time()
            if self.checking or (
                automatic and (not self.enabled or now - max(self.checked, self.attempt) < INTERVAL)
            ):
                return
            self.attempt = int(now)
            self.checking = True
            self.error = ""
            self.thread = threading.Thread(target=self._check, name="Release check", daemon=True)
            self.thread.start()

    def _check(self):
        failure = ""
        try:
            tag = fetch_release(self.edition)
        except HTTPError as exc:
            failure = "请求受限，请稍后重试" if exc.code in (403, 429) else "GitHub 暂时不可用"
        except (HTTPException, OSError, ValueError, TypeError, RecursionError):
            failure = "无法检查更新，请检查网络"
        with self.lock:
            self.error = failure
            if not failure:
                self.checked = int(time.time())
                self.tag = tag
                try:
                    self._save()
                except OSError:
                    self.error = "本次检查完成，无法保存记录"
            self.checking = False

    def _available(self):
        return self.tag if self.tag and version(self.tag) > version(__version__) else None

    def snapshot(self):
        with self.lock:
            tag = self._available()
            return {
                "enabled": self.enabled,
                "checking": self.checking,
                "checked": self.checked,
                "error": self.error,
                "latest": self.tag,
                "available": tag.removeprefix("v") if tag else None,
                "edition": self.edition,
            }

    def open_release(self):
        with self.lock:
            tag = self._available()
        if not tag:
            raise ValueError("暂无匹配的新版本")
        # Never navigate the local WebView, or open a URL from the feed or UI.
        url = f"https://github.com/{REPOSITORY}/releases/tag/{tag}"
        if os.name == "nt":
            os.startfile(url)
        elif not webbrowser.open_new_tab(url):
            raise ValueError("无法打开默认浏览器")
