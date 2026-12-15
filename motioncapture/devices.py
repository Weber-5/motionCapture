"""Windows Media Foundation device identities and isolated per-camera capture workers."""

import json
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from .layout import FPS, MODEL, NAMES, POSITIONS, SIZE

EXE = Path(__file__).resolve().parents[1] / ".local" / "native" / "uvc.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STANDARD_MODE = {"format": "MJPEG", "size": list(SIZE), "rate": [FPS, 1]}


@dataclass(frozen=True)
class Device:
    name: str
    link: str

    @property
    def id(self):
        # Do not export a Windows device path or hardware serial into a recording.
        return sha256(self.link.encode("utf-8")).hexdigest()[:16]


VIRTUAL = [Device("Virtual OV2720", f"simulation:{i}") for i in range(4)]


def supported(mode):
    rate = mode.get("rate")
    return (
        mode.get("format") == "MJPEG"
        and mode.get("size") == list(SIZE)
        and isinstance(rate, (list, tuple))
        and len(rate) == 2
        and all(type(v) is int and v > 0 for v in rate)
        and Fraction(*rate) in (FPS, Fraction(30000, 1001))
    )


def mode_label(mode):
    w, h = mode["size"]
    n, d = mode["rate"]
    return f"{mode['format']} {w}x{h} {n}/{d} fps"


def _native_match(actual, native):
    return (
        actual is not None
        and supported(actual)
        and any(supported(m) and Fraction(*m["rate"]) == Fraction(*actual["rate"]) for m in native)
    )


def _mode(body):
    fmt, width, height, n, d = body.split()
    return {"format": fmt, "size": [int(width), int(height)], "rate": [int(n), int(d)]}


def resolve(mapping, devices, *, complete=False):
    """Only select explicit, unambiguous local IDs. Enumeration order is immaterial."""
    if not mapping or not set(mapping).issubset(NAMES) or (complete and set(mapping) != set(NAMES)):
        raise ValueError("Select cam01 to cam04. Recording requires all four camera slots.")
    if not all(isinstance(v, str) and v for v in mapping.values()) or len(
        set(mapping.values())
    ) != len(mapping):
        raise ValueError("Select distinct connected cameras. One camera cannot occupy two slots.")
    available = {d.id: d for d in devices}
    if len(available) != len(devices):
        raise ValueError("Duplicate camera identity")
    selected = {}
    for name in NAMES:
        if name in mapping:
            if mapping[name] not in available:
                raise ValueError(
                    f"{name}: disconnected. Check USB port and confirm by covering the lens."
                )
            selected[name] = available[mapping[name]]
    return selected


def binding_path(simulate):
    return Path(".local") / ("simulation.bindings.json" if simulate else "usb.bindings.json")


def read_bindings(simulate=False):
    path = binding_path(simulate)
    if not path.exists():
        return {}
    mapping = json.loads(path.read_text("utf-8"))
    if (
        not isinstance(mapping, dict)
        or not set(mapping).issubset(NAMES)
        or not all(
            isinstance(v, str) and len(v) == 16 and all(c in "0123456789abcdef" for c in v)
            for v in mapping.values()
        )
        or len(set(mapping.values())) != len(mapping)
    ):
        raise ValueError("Invalid camera bindings. Select the USB cameras again.")
    return mapping


def save_bindings(mapping, devices, simulate=False):
    selected = resolve(mapping, devices)
    if any((d in VIRTUAL) != simulate for d in selected.values()):
        raise ValueError("Do not mix simulated and real camera bindings")
    path = binding_path(simulate)
    path.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        json.dump({name: d.id for name, d in selected.items()}, f, indent=2)
    Path(f.name).replace(path)


def inventory(devices, mapping, simulate=False):
    ids = {d.id: d for d in devices}
    slots = []
    for name in NAMES:
        key = mapping.get(name)
        slots.append(
            {
                "slot": name,
                "label": POSITIONS[name],
                "id": key,
                "online": key in ids,
                "detected": ids[key].name if key in ids else None,
            }
        )
    return {
        "planned_model": MODEL,
        "simulated": simulate,
        "slots": slots,
        "online": sum(s["online"] for s in slots),
        "devices": [{"id": d.id, "name": d.name} for d in devices],
    }


def parse_devices(lines):
    devices = []
    for line in lines.splitlines():
        if not line:
            continue
        name, link = line.split("\t", 1)
        device = Device(name, link)
        if not link or any(d.id == device.id for d in devices):
            raise ValueError("Duplicate or empty camera identity")
        devices.append(device)
    return devices


def _run_worker(*args):
    if not EXE.is_file():
        raise RuntimeError("Run .\\native\\build.ps1 on Windows first, or select --simulate")
    try:
        return subprocess.run(
            [str(EXE), *args],
            check=False,
            capture_output=True,
            encoding="utf-8",
            timeout=12,
            creationflags=NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Camera timeout. Check permission, device use and USB cable.") from exc


def discover():
    result = _run_worker("--list")
    if result.returncode:
        raise RuntimeError(
            result.stdout.strip() or result.stderr.strip() or "Camera discovery failed"
        )
    return parse_devices(result.stdout)


def probe(device):
    """Query native and selected media types only on explicit request."""
    if device in VIRTUAL:
        return {"native": [STANDARD_MODE], "actual": STANDARD_MODE}
    result = _run_worker("--probe", device.link)
    native, actual, error = [], None, ""
    for line in result.stdout.splitlines():
        kind, _, body = line.partition(" ")
        if kind == "M":
            native.append(_mode(body))
        elif kind == "A":
            actual = _mode(body)
        elif kind == "E":
            error = body
    if result.returncode or not _native_match(actual, native):
        modes = ", ".join(mode_label(m) for m in ([actual] if actual else native))
        raise RuntimeError(
            f"{error or 'Camera mode unavailable'} | actual: {modes or 'unknown'} | "
            "required: native MJPEG 1920x1080 30/1 or 30000/1001 fps"
        )
    return {"native": native, "actual": actual}


def validate_setting(controls, name, value):
    if name not in ("exposure", "gain", "white_balance") or name not in controls:
        raise ValueError(f"Unsupported camera control: {name}")
    c = controls[name]
    if value == "auto":
        if not c["can_auto"]:
            raise ValueError(f"{name} has no automatic mode")
    elif (
        type(value) is not int
        or not c["can_manual"]
        or c["step"] <= 0
        or not c["min"] <= value <= c["max"]
        or (value - c["min"]) % c["step"]
    ):
        raise ValueError(f"Invalid value or unsupported manual mode for {name}")


class CameraPipe:
    """Line-oriented commands and status, with binary, length-delimited MJPEG payloads."""

    def __init__(self, output, commands):
        self.output, self.commands = output, commands
        self.controls = {}
        self.warning = ""
        self.native = []
        self.mode = None
        self.revision = 0

    def send(self, line):
        self.commands.write((line + "\n").encode("ascii"))
        self.commands.flush()

    def set(self, name, value):
        validate_setting(self.controls, name, value)
        self.warning = ""
        self.send(f"{name} {value}")

    def read(self):
        while True:
            line = self.output.readline(4096).decode("utf-8").strip()
            key, _, body = line.partition(" ")
            if key == "M":
                self.native.append(_mode(body))
            elif key == "A":
                self.mode = _mode(body)
                if not _native_match(self.mode, self.native):
                    raise RuntimeError(
                        f"Actual {mode_label(self.mode)}, expected native MJPEG "
                        "1920x1080 30/1 or 30000/1001 fps"
                    )
            elif key == "C":
                self.controls = json.loads(body)
                self.revision += 1
            elif key == "W":
                self.warning = body
            elif key == "F":
                source_ns, host_ns, size = map(int, body.split())
                if not 4 <= size <= 16 * 1024 * 1024:
                    raise RuntimeError("Invalid JPEG size reported by device")
                jpeg = self.output.read(size)
                if (
                    len(jpeg) != size
                    or not jpeg.startswith(b"\xff\xd8")
                    or not jpeg.endswith(b"\xff\xd9")
                ):
                    raise RuntimeError("Camera returned an incomplete JPEG")
                return source_ns, host_ns, jpeg
            else:
                error = body if key == "E" else "Camera stream closed unexpectedly"
                if self.native and self.mode is None:
                    error += " | available: " + ", ".join(map(mode_label, self.native))
                raise RuntimeError(error)


class LiveCamera(CameraPipe):
    """One process per camera so an unresponsive driver cannot hang the other views."""

    def __init__(self, device):
        self.process = subprocess.Popen(
            [str(EXE), "--stream", device.link],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            creationflags=NO_WINDOW,
        )
        super().__init__(self.process.stdout, self.process.stdin)

    def read(self):
        packet = super().read()
        if self.mode is None:
            raise RuntimeError("Missing actual camera mode. Rebuild native\\uvc.cpp")
        return packet

    def close(self):
        proc = self.process
        try:
            if proc.poll() is None:
                try:
                    self.send("stop")
                except OSError:
                    pass
                proc.wait(timeout=0.6)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        finally:
            proc.stdout.close()
            proc.stdin.close()
