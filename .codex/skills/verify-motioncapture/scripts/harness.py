"""MotionCapture verification infrastructure. All mutable runs live under .local."""

import contextlib
import hashlib
import json
import msvcrt
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
BASE = ROOT / ".local" / "verification"
RUNS = BASE / "runs"
WORK = BASE / "work"
TOOLS = BASE / "tools" / "Lib" / "site-packages"
APP = ROOT / ".venv" / "Scripts" / "python.exe"
sys.path.insert(0, str(ROOT))
sys.path.append(str(TOOLS))

# Transparent instrumentation in the disposable child directory only. The PTY still
# sees normal user output. Never log URLs/credentials. Cache-only drives fail closed.
MONITOR = r"""
import os
import sys
from pathlib import Path

out = Path(os.environ["MC_VERIFY_LOG"])
def audit(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "urllib.Request", "webbrowser.open"):
        with (out / "external.log").open("a", encoding="ascii") as f:
            f.write(event + "\n")
        if os.environ["MC_VERIFY_ONLINE"] != "1" or event == "webbrowser.open":
            raise PermissionError("External request during an offline verification")

class Tee:
    def __init__(self, stream, name):
        self.stream = stream
        self.file = (out / name).open("w", encoding="utf-8", buffering=1)
    def write(self, text):
        self.file.write(text)
        return self.stream.write(text)
    def flush(self):
        self.file.flush()
        self.stream.flush()
    def __getattr__(self, attr):
        return getattr(self.stream, attr)

sys.addaudithook(audit)
sys.stdout = Tee(sys.stdout, "stdout.log")
sys.stderr = Tee(sys.stderr, "stderr.log")
(out / "external.log").touch()
"""


class Blocked(RuntimeError):
    """Required environment or user data is missing."""


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def dump(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def revision():
    p = subprocess.run(
        ["git", "--no-optional-locks", "rev-parse", "HEAD"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    return p.stdout.strip() if p.returncode == 0 else "unversioned"


def sources():
    files = [ROOT / "pyproject.toml", ROOT / "uv.lock"]
    files.extend(sorted((ROOT / "assets/blender").glob("*.blend")))
    for folder in ("motioncapture", "native", "tests", ".codex", "tools"):
        files.extend(
            p
            for p in sorted((ROOT / folder).rglob("*"))
            if p.is_file()
            and p.suffix in {".py", ".js", ".html", ".css", ".ps1", ".cpp", ".txt", ".md", ".glb"}
        )
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in files if p.is_file()}


def safe_local(p):
    """Reject traversal, symlinks or junctions out of this project's scratch tree."""
    if p.resolve() != p or not p.is_relative_to(BASE):
        raise RuntimeError(f"Not an isolated verification path: {p}")
    return p


@contextlib.contextmanager
def lease(file):
    # A live test owns this byte. Crashed processes release their lock automatically.
    with safe_local(file).open("a+b") as fh:
        if fh.tell() == 0:
            fh.write(b"1")
            fh.flush()
        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise Blocked(f"Already in use: {file.name}") from exc
        try:
            yield
        finally:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def cleanup(run_id):
    if not re.fullmatch(r"\d{8}T\d{6}-[0-9a-f]{12}", run_id or ""):
        raise ValueError("Supply the exact run ID printed by verify")
    work = safe_local(WORK / run_id)
    evidence = safe_local(RUNS / run_id)
    if not evidence.is_dir():
        raise ValueError("Unknown run ID")
    with lease(evidence / "owner.lock"):
        if work.exists():
            marker = safe_local(work / ".owned")
            if work.parent != WORK or marker.read_text("ascii") != run_id:
                raise RuntimeError("Refusing to remove unrecognized scratch data")
            for folder, dirs, _ in os.walk(work, followlinks=False):
                for name in dirs:
                    safe_local(Path(folder) / name)
            shutil.rmtree(work)
    require(not work.exists() and evidence.is_dir(), "Cleanup did not preserve evidence")


class Run:
    def __init__(self, stage, device):
        self.id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:12]
        self.out = safe_local(RUNS / self.id)
        self.work = safe_local(WORK / self.id)
        self.out.mkdir(parents=True)
        self.device = device
        self.results = []
        self.info = {
            "run": self.id,
            "stage": stage,
            "device": device,
            "head": revision(),
            "checks": self.results,
            "files": sources(),
            "cleaned": False,
        }
        self.index = 0
        self.save()

    def save(self):
        dump(self.out / "result.json", self.info)

    @contextlib.contextmanager
    def workspace(self):
        with lease(self.out / "owner.lock"):
            self.work.mkdir(parents=True)
            (self.work / ".owned").write_text(self.id, encoding="ascii")
            (self.work / "temp").mkdir()
            hook = self.work / "observer"
            hook.mkdir()
            (hook / "sitecustomize.py").write_text(MONITOR, encoding="utf-8")
            yield

    def check(self, label, action):
        start = time.monotonic()
        row = {"name": label}
        try:
            data = action()
            row.update(status="PASS", data=data)
        except Exception as exc:  # noqa: BLE001 - preserve each failed journey and continue the rest
            import traceback

            status = "BLOCKED" if isinstance(exc, Blocked) else "FAIL"
            row.update(status=status, reason=str(exc))
            (self.out / (label + ".error.log")).write_text(traceback.format_exc(), encoding="utf-8")
        row["seconds"] = round(time.monotonic() - start, 3)
        self.results.append(row)
        self.save()
        print(f"[{row['status']}] {label}  {row['seconds']}s  {row.get('reason', '')}", flush=True)
        return row["status"] == "PASS"

    def cli(self, name, *args, expected=0, online=False, timeout=900):
        """Drive the unmodified module in a fresh Windows pseudo console."""
        from winpty import PtyProcess

        self.index += 1
        folder = self.out / f"{self.index:02d}-{name}"
        folder.mkdir()
        cmd = [str(APP), "-B", "-P", "-u", "-m", "motioncapture", *map(str, args)]
        env = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join([str(self.work / "observer"), str(ROOT)]),
            "PYTHONUTF8": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "MC_VERIFY_LOG": str(folder),
            "MC_VERIFY_ONLINE": str(int(online)),
            "TMP": str(self.work / "temp"),
            "TEMP": str(self.work / "temp"),
            "NO_COLOR": "1",
        }
        proc = PtyProcess.spawn(cmd, cwd=str(self.work), env=env, dimensions=(200, 300))
        meta = {
            "argv": cmd,
            "cwd": str(self.work),
            "pid": proc.pid,
            "online": online,
            "expected_exit": expected,
            "exit": None,
        }
        dump(folder / "command.json", meta)
        deadline = time.monotonic() + timeout
        try:
            proc.fileobj.settimeout(0.5)
            with (folder / "terminal.log").open("w", encoding="utf-8") as transcript:
                while True:
                    if time.monotonic() > deadline:
                        raise TimeoutError(f"{name} exceeded {timeout} seconds")
                    try:
                        transcript.write(proc.read(8192))
                    except TimeoutError:
                        continue
                    except EOFError:
                        break
            while proc.isalive() and time.monotonic() < deadline:
                time.sleep(0.02)
            meta["exit"] = proc.exitstatus
        finally:
            proc.close(force=True)
            dump(folder / "command.json", meta)
        external = folder / "external.log"
        require(external.is_file(), f"Missing CLI observer: {folder.name}")
        require(online or not external.stat().st_size, f"External request in {name}")
        err = (folder / "stderr.log").read_text("utf-8")
        out = (folder / "stdout.log").read_text("utf-8")
        require(
            meta["exit"] == expected,
            f"{name} exited {meta['exit']} instead of {expected}: {(err or out)[-400:]}",
        )
        return out, err

    def process(self, name, args, *, cwd=None, timeout=300):
        """A short owned child process for pytest or the native build."""
        env = {
            **os.environ,
            "PYTHONPATH": str(ROOT),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
            "TMP": str(self.work / "temp"),
            "TEMP": str(self.work / "temp"),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PYTEST_ADDOPTS": "",
            "NO_COLOR": "1",
        }
        folder = self.out / name
        folder.mkdir()
        cwd = cwd or self.work
        cmd = list(map(str, args))
        with (folder / "stdout.log").open("wb") as out, (folder / "stderr.log").open("wb") as err:
            result = subprocess.run(
                cmd,
                cwd=cwd,
                stdout=out,
                stderr=err,
                env=env,
                timeout=timeout,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        dump(folder / "command.json", {"argv": cmd, "cwd": str(cwd), "exit": result.returncode})
        return result.returncode
