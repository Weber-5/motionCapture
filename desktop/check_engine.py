"""Release smoke check for a frozen Windows engine. Uses only simulated camera endpoints."""

import argparse
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from urllib.request import ProxyHandler, Request, build_opener


def check(program, work, edition, *, cache=None):
    env = {**os.environ, "PATH": str(Path(os.environ["SystemRoot"]) / "System32")}
    for key in ("PYTHONPATH", "PYTHONHOME", "CUDA_PATH"):
        env.pop(key, None)
    proc = subprocess.Popen(
        [str(program), "--desktop", "--simulate"],
        cwd=work,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    events = Queue()

    def receive():
        for line in proc.stdout:
            events.put(json.loads(line))

    def send(command):
        proc.stdin.write((command + "\n").encode("ascii"))
        proc.stdin.flush()

    def expect_event(name):
        item = events.get(timeout=60)
        if item.get("event") != name:
            raise RuntimeError(f"Expected {name}")
        return item

    threading.Thread(target=receive, daemon=True).start()
    try:
        send("start")
        ready = expect_event("ready")
        root, token = ready["url"].split("#")
        if not root.startswith("http://127.0.0.1:") or ready["cuda"] != (edition == "gpu"):
            raise RuntimeError("Unexpected edition or service origin")
        opener = build_opener(ProxyHandler({}))

        def request(op=None, **kwargs):
            body = json.dumps({"op": op, **kwargs}).encode() if op else None
            headers = {"X-Motion-Session": token, "Content-Type": "application/json"}
            req = Request(
                root + "api/" + ("action" if op else "status"), data=body, headers=headers
            )
            with opener.open(req, timeout=30) as reply:
                return json.load(reply)

        def wait_for(condition, seconds=45):
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                status = request()
                if condition(status):
                    return status
                time.sleep(0.15)
            raise TimeoutError("The packaged engine did not reach the expected state")

        status = request()
        runtime = status["runtime"]
        if (
            not status["simulated"]
            or len(status["inventory"]["devices"]) != 4
            or not all(runtime[k] for k in ("desktop", "native", "codecs", "cpu"))
        ):
            raise RuntimeError("Expected packaged codecs, CPU runtime and four virtual cameras")
        print(
            edition, runtime["version"], "video", runtime["ffmpeg"], "ORT", runtime["onnxruntime"]
        )
        if cache:
            for group in ("basic", "anatomy", "demo"):
                request("components", operation="prepare", group=group, directory=str(cache))
                result = wait_for(lambda s: not s["job"], 120)
                if result["runtime"]["modules"][group] != "verified":
                    raise RuntimeError(f"Offline import failed for {group}")
            request("components", operation="verify", device="cpu", anatomy=True)
            result = wait_for(lambda s: not s["job"], 120)
            if (result["runtime"]["probe"] or {}).get("provider") != "CPUExecutionProvider":
                raise RuntimeError("CPU probe failed")

        mapping = {
            slot["slot"]: camera["id"]
            for slot, camera in zip(status["inventory"]["slots"], status["inventory"]["devices"])
        }
        request("connect", bindings=mapping)
        wait_for(lambda s: s["ready"])
        request("start", stage="intrinsics", square_mm=45)
        wait_for(
            lambda s: (
                len(s["sweep"]) == 4
                and all(d["views"] >= 12 and (d["tilt"] or 0) >= 15 for d in s["sweep"].values())
            )
        )
        request("stop")
        result = wait_for(lambda s: not s["job"])
        if not result["calibration"]["lens"] or not all(
            r["cached_samples"] > 0 for r in result["calibration"]["reports"].values()
        ):
            raise RuntimeError("Packaged ChArUco fit failed")
        original = result["lens_takes"][0]
        request("start", stage="intrinsics", square_mm=45, supplement="cam02")
        wait_for(lambda s: min(v["recorded"] for v in s["views"].values()) > 35)
        request("stop")
        result = wait_for(lambda s: not s["job"])
        if len(result["calibration"]["sources"]) != 2 or not result["calibration"]["lens"]:
            raise RuntimeError("Packaged lens supplement failed")
        request("load-lens-take", name=original, square_mm=45)
        result = wait_for(lambda s: not s["job"])
        if result["calibration"]["sources"] != [original] or not result["calibration"]["lens"]:
            raise RuntimeError("Packaged lens history failed")
        request("start", stage="floor", square_mm=90, auto_floor=True)
        result = wait_for(lambda s: not s["recording"] and not s["job"])
        if not result["calibration"]["floor"]:
            raise RuntimeError("Packaged floor fit failed")
        request("save-rig")
        request("start", stage="motion", trial="Smoke")
        wait_for(lambda s: min(v["recorded"] for v in s["views"].values()) > 15)
        send("close")
        if expect_event("confirm").get("kind") != "recording":
            raise RuntimeError("Expected recording close confirmation")
        if request()["recording"] != "motion":
            raise RuntimeError("A declined close must leave recording active")
        request("stop")
        result = wait_for(lambda s: not s["job"])
        if not result["motion_rig"] or result["sync"]["method"] != "host":
            raise RuntimeError("The verified motion take lost calibration or timing")
        take = request("start", stage="motion", trial="Interrupted")["current"]["id"]
        send("close")
        expect_event("confirm")
        send("shutdown")
        expect_event("closing")
        if proc.wait(30) != 0:
            raise RuntimeError("Engine failed on shutdown")
        root = work / ".local/studio-simulated/captures" / take
        if not (root / "usb.incomplete.json").is_file() or (root / "usb.capture.json").exists():
            raise RuntimeError("An interrupted take cannot be published as verified")
        print("PASS · simulation, calibration, recording, close confirmation and cleanup")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(10)
        proc.stdin.close()
        proc.stdout.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", type=Path)
    parser.add_argument("--edition", choices=("cpu", "gpu"), required=True)
    parser.add_argument("--cache", type=Path, help="Optional directory with models/ and demo/")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="MotionCapture-") as scratch:
        check(
            args.engine.resolve(),
            Path(scratch),
            args.edition,
            cache=args.cache.resolve() if args.cache else None,
        )
