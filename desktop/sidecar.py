"""Private pipe protocol used only by MotionCapture's Windows host."""

import json
import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

logger = logging.getLogger("motioncapture.desktop")


def command_line():
    data = bytearray()
    while len(data) < 64:
        char = os.read(sys.stdin.fileno(), 1)
        if not char or char == b"\n":
            break
        data.extend(char)
    return data.strip().decode("ascii")


def desktop(simulate):
    import cv2

    from motioncapture.studio import OperatorServer, Station

    cv2.setNumThreads(1)
    # Only protocol events use the inherited output pipe. The capability is
    # handed to our parent once. No URL, trial or device identifier is logged.
    pipe = sys.stdout
    sys.stdout = sys.stderr
    lock = threading.Lock()
    closing = threading.Event()

    def event(name, **values):
        with lock:
            print(json.dumps({"event": name, **values}), file=pipe, flush=True)

    root = Path(".local") / ("studio-simulated" if simulate else "studio")
    station = Station(root, simulate)
    with OperatorServer(station, check_updates=True) as server:

        def monitor():
            while not closing.is_set():
                command = command_line()
                if command == "close":
                    with station.lock:
                        kind = "recording" if station.rig.clip else (station.job or {}).get("kind")
                    if kind:
                        event("confirm", kind=kind)
                        continue
                elif command not in ("shutdown", ""):
                    continue
                server.shutdown()
                return

        event("ready", url=f"{server.origin}/#{server.token}", cuda=station.runtime["cuda_build"])
        threading.Thread(target=monitor, name="Desktop control", daemon=True).start()
        server.serve_forever(poll_interval=0.1)
        closing.set()
        try:
            event("closing")
        except (BrokenPipeError, OSError):
            pass


def main():
    if "--desktop" not in sys.argv or command_line() != "start":
        return 2
    log_dir = Path(".local/logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_dir / "engine.log", encoding="utf-8", maxBytes=256_000, backupCount=2
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.info("Starting local engine")
    try:
        desktop("--simulate" in sys.argv)
    except Exception as error:  # noqa: BLE001 - log only class and source locations, never data
        import traceback

        lines = traceback.extract_tb(error.__traceback__)
        source = " ".join(f"{Path(frame.filename).name}:{frame.lineno}" for frame in lines)
        logger.error("Engine stopped: %s %s", type(error).__name__, source)
        return 1
    logger.info("Stopped local engine")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
