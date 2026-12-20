"""Run with python -m motioncapture --help from the project directory."""

import argparse
import json
from datetime import datetime
from pathlib import Path
from time import perf_counter

from .analysis import METHODS
from .assets import fetch
from .calibration import board_svg, calibrate, calibrate_usb, save_rig
from .devices import VIRTUAL, discover, inventory, probe, read_bindings, resolve, save_bindings
from .layout import plan
from .recording import load_clip
from .sync import correct_events, parse_events, review_host, review_take
from .workflow import legacy_clocks, local_inputs, process, public_inputs


def parser():
    p = argparse.ArgumentParser(
        prog="motioncapture", description="Offline, single-person 3D capture"
    )
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "plan", help="print the USB installation layout and cable lengths in metres"
    )
    studio = commands.add_parser("studio", help="open the private local operator interface")
    studio.add_argument("--simulate", action="store_true", help="use four virtual USB endpoints")
    studio.add_argument("--no-browser", action="store_true", help="print the local session URL")
    devices = commands.add_parser("devices", help="list local camera IDs without opening video")
    devices.add_argument("--simulate", action="store_true", help="use four virtual devices")
    devices.add_argument("--bind", nargs="+", metavar="CAM=ID", help="replace saved slot choices")
    devices.add_argument("--probe", action="store_true", help="verify modes on selected slots")
    download = commands.add_parser("fetch", help="download and verify YOLOX-tiny and RTMW-L")
    download.add_argument("--demo", action="store_true", help="also fetch the Pose2Sim clip")
    board = commands.add_parser("board", help="generate a ChArUco target, print at 100%%")
    board.add_argument("output", type=Path, nargs="?")
    board.add_argument("--floor", action="store_true", help="large A1 floor target, default is A3")
    cal = commands.add_parser(
        "calibrate", help="use one folder per camera with intrinsics and floor videos"
    )
    cal.add_argument(
        "folders", nargs="+", type=Path, help="camera folders, e.g. data/cam1 data/cam2"
    )
    cal.add_argument("--rig", type=Path, default=Path(".local/session.rig.json"))
    cal.add_argument(
        "--floor-square-mm",
        type=float,
        required=True,
        help="measured side of one printed floor square (nominal A1 90 mm, A3 45 mm)",
    )
    usb = commands.add_parser("calibrate-usb", help="calibrate verified lens and floor takes")
    usb.add_argument("intrinsics", type=Path)
    usb.add_argument("floor", type=Path)
    usb.add_argument("--rig", type=Path, required=True, help="new calibration file")
    usb.add_argument("--floor-square-mm", type=float, required=True)
    usb.add_argument("--lens-square-mm", type=float, default=45)
    usb.add_argument("--legacy-scan", action="store_true", help="compare original serial scan")
    demo = commands.add_parser(
        "demo", help="run the verified 4-view Pose2Sim demo, fetch if missing"
    )
    demo.add_argument(
        "--compare-views",
        action="store_true",
        help="count complete frames in all 2, 3 and 4 camera subsets",
    )
    scan = commands.add_parser("sync", help="review host, LED or manual timing for a verified take")
    scan.add_argument("folder", type=Path)
    scan_mode = scan.add_mutually_exclusive_group()
    scan_mode.add_argument("--events", nargs="+", metavar="CAM=FIRST,LAST")
    scan_mode.add_argument(
        "--host-time", action="store_true", help="use unverified host arrival time"
    )
    scan.add_argument("--output", type=Path, help="new file for the timing evidence")
    motion = commands.add_parser(
        "solve", help="process one motion.mp4, .mov or .mkv per camera folder"
    )
    motion.add_argument("folder", type=Path, help="parent of the camera folders")
    motion.add_argument("--rig", type=Path, default=Path(".local/session.rig.json"))
    sync = motion.add_mutually_exclusive_group(required=True)
    sync.add_argument("--led", action="store_true", help="align USB videos by their marked LED")
    sync.add_argument(
        "--motion-sync",
        action="store_true",
        help="test pose-based corrections to measured host timestamps during reconstruction",
    )
    sync.add_argument(
        "--host-time",
        action="store_true",
        help="roughly align a recorded take by host timestamps without LED",
    )
    sync.add_argument(
        "--events",
        metavar="CAM=FIRST,LAST",
        nargs="+",
        help="two shared events per view in seconds since first frame",
    )
    sync.add_argument(
        "--synced", action="store_true", help="videos already have a common start and rate"
    )
    for mode in (download, demo, motion):
        mode.add_argument("--anatomy", action="store_true", help="include 35 SynthPose landmarks")
    for mode in (demo, motion):
        mode.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
        mode.add_argument("--flip", action="store_true", help="also run mirrored pose crops")
        mode.add_argument(
            "--reconstruction",
            choices=METHODS,
            default="joint",
            help="joint: robust views + bone and time constraints (default). robust: per-frame refinement. classic: original DLT",
        )
        mode.add_argument(
            "--refine-frames",
            type=int,
            default=0,
            help="optional initial calibration frames for small rotations (3+ cameras)",
        )
        mode.add_argument("--output", type=Path, help="new directory for the player, NPZ and CSV")
    return p


def list_devices(args):
    devices = VIRTUAL if args.simulate else discover()
    if args.bind:
        mapping = dict(item.split("=", 1) for item in args.bind)
        if len(mapping) != len(args.bind):
            raise ValueError("Duplicate camera slot")
    else:
        mapping = read_bindings(args.simulate)
    report = inventory(devices, mapping, args.simulate)
    if args.probe:
        report["modes"] = {}
        for name, device in resolve(mapping, devices).items():
            try:
                report["modes"][name] = probe(device)
            except RuntimeError as exc:
                raise RuntimeError(f"{name}: {exc}") from exc
    if args.bind:
        save_bindings(mapping, devices, args.simulate)
    print(json.dumps(report, indent=2))


def _clocks(tracks, events):
    clocks = legacy_clocks([tr.camera for tr in tracks], events)
    if events:
        parsed = parse_events(events)
        for track in tracks:
            if parsed[track.camera.name][1] > track.time[-1] + 1e-8:
                raise ValueError(f"Second event outside {track.camera.name}")
    return clocks


def _review(args, info):
    review = review_host(args.folder, info) if args.host_time else review_take(args.folder, info)
    if args.events:
        review = correct_events(review, info, parse_events(args.events))
    if args.command == "sync":
        text = json.dumps(review, ensure_ascii=False, allow_nan=False, indent=2)
        if args.output:
            with args.output.open("x", encoding="utf-8") as f:
                f.write(text)
        print(text)
    if not review["timing"]:
        raise ValueError(
            f"{review['method']} sync failed: {review['automatic']['errors']}. Use --events or record again."
        )
    return review


def solve(args):
    started = perf_counter()
    destination = args.output or Path("outputs") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if destination.exists():
        raise FileExistsError(f"Choose a new output folder. {destination} already exists.")
    if args.command == "demo":
        fetch(include_demo=True, anatomy=args.anatomy)
        inputs = public_inputs()
    else:
        inputs = local_inputs(
            args.folder,
            args.rig,
            events=args.events,
            synced=args.synced,
            led=args.led,
            host_time=args.host_time or args.motion_sync,
        )
    result = process(
        inputs,
        destination,
        device=args.device,
        flip=args.flip,
        anatomy=args.anatomy,
        reconstruction=args.reconstruction,
        motion_sync=getattr(args, "motion_sync", False),
        refine_frames=args.refine_frames,
        compare_views=getattr(args, "compare_views", False),
        started=started,
        progress=lambda text: print(text, flush=True),
    )
    if "comparison" in result:
        print(json.dumps(result.pop("comparison"), indent=2))
    print(json.dumps({**result, "output": str(destination)}, indent=2))


def main():
    p = parser()
    args = p.parse_args()
    if args.command in ("studio", "calibrate-usb"):
        import cv2

        # Each camera already owns a lane. Avoid a second CPU pool per detection.
        cv2.setNumThreads(1)
    try:
        match args.command:
            case "plan":
                print(json.dumps(plan(), indent=2))
            case "devices":
                list_devices(args)
            case "studio":
                from .studio import launch

                launch(simulate=args.simulate, browser=not args.no_browser)
            case "fetch":
                fetch(args.demo, args.anatomy)
            case "board":
                args.output = args.output or Path(
                    ".local/floor.svg" if args.floor else ".local/board.svg"
                )
                args.output.parent.mkdir(exist_ok=True, parents=True)
                with args.output.open("x", encoding="utf-8") as f:
                    f.write(board_svg(floor=args.floor))
                paper = "A1, square 90 mm" if args.floor else "A3, square 45 mm"
                print(f"{args.output} | print at 100% on {paper}. Measure before use.")
            case "calibrate-usb":
                report = calibrate_usb(
                    args.intrinsics,
                    args.floor,
                    args.rig,
                    args.floor_square_mm,
                    lens_square_mm=args.lens_square_mm,
                    legacy=args.legacy_scan,
                )
                print(json.dumps(report, indent=2))
            case "calibrate":
                if (
                    len({f.name for f in args.folders}) != len(args.folders)
                    or len(args.folders) < 2
                ):
                    p.error("Supply at least two uniquely named camera folders")
                cameras = []
                for folder in args.folders:
                    camera, scores = calibrate(folder, args.floor_square_mm)
                    print(camera.name, scores, "center_m", camera.center.round(4))
                    cameras.append(camera)
                args.rig.parent.mkdir(exist_ok=True, parents=True)
                save_rig(args.rig, cameras)
                print(args.rig)
            case "sync":
                _review(args, load_clip(args.folder, "motion"))
            case "demo" | "solve":
                solve(args)
    except (ValueError, OSError, RuntimeError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
