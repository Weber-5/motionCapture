"""Run isolated checks. Exit 0 on pass, 1 on failure and 2 on unmet prerequisites."""

import argparse
import importlib.metadata as md
import json
import os
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from harness import (
    APP,
    BASE,
    HERE,
    ROOT,
    TOOLS,
    Blocked,
    Run,
    cleanup,
    digest,
    dump,
    lease,
    require,
    revision,
    sources,
)

TESTS = {
    "01": ["test_layout.py", "test_devices.py"],
    "02": ["test_rig.py", "test_devices.py", "test_studio.py", "test_phone.py", "test_rng_lens.py"],
    "03": ["test_recording.py", "test_rig.py", "test_storage.py"],
    "04": [
        "test_calibration_resume.py",
        "test_floor_tiles.py",
        "test_usb_calibration.py",
        "test_sweep.py",
        "test_placement.py",
        "test_pipeline.py::test_floor_coherent_units_and_world_axes",
        "test_pipeline.py::test_targets_and_help",
    ],
    "05": [
        "test_sync.py",
        "test_usb_timing.py",
        "test_host_timing.py",
        "test_motion_sync.py",
        "test_pipeline.py::test_event_offset_drift_and_mixed_rate",
        "test_pipeline.py::test_skips_dropped_frame_gaps_and_endpoints",
    ],
    "06": [
        "test_geometry.py",
        "test_reconstruction.py",
        "test_pose.py",
        "test_initialization.py",
        "test_runtime.py",
        "test_desktop_setup.py",
        "test_pipeline.py",
        "test_full_body.py",
        "test_workflow.py",
    ],
    "07": [
        "test_pipeline.py::test_offline_player_and_marker_export",
        "test_full_body.py",
        "test_studio.py",
        "test_updates.py",
        "test_blender.py",
    ],
}


def assets():
    from motioncapture.assets import MODELS, SAMPLE_SHA

    seeds = {f"models/{name}": values[-1] for name, values in MODELS.items()}
    seeds["models/synthpose.onnx"] = (
        "2fba1d2175ab9fb5d8bfd679b65f52f7e8d1a314f5c69c78661b075ab1b2a238"
    )
    seeds.update({f"demo/{name}": sha for name, sha in SAMPLE_SHA.items()})
    return seeds


def inspect_seeds():
    wrong = []
    for name, sha in assets().items():
        path = ROOT / ".local" / name
        if not path.is_file() or digest(path) != sha:
            wrong.append(name)
    if wrong:
        raise Blocked(
            "Missing or mismatched pinned inputs: "
            + ", ".join(wrong)
            + ". Inspect mismatches. Use setup -Fetch to obtain missing assets."
        )
    return len(assets())


def seed(run, fetch=False):
    """Stage just the public fixtures. Never mirror user sessions or use symlinks."""
    if not fetch:
        inspect_seeds()
    staged = run.work / ".local"
    missing = []
    for name, sha in assets().items():
        src = ROOT / ".local" / name
        dst = staged / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.exists():
            require(digest(src) == sha, f"Hash mismatch in {name}. Original left intact.")
            shutil.copyfile(src, dst)
        else:
            missing.append(name)
    run.cli("fetch", "fetch", "--demo", "--anatomy", online=bool(missing and fetch), timeout=1200)
    for name, sha in assets().items():
        require(digest(staged / name) == sha, f"Invalid staged asset {name}")
    for name in missing:
        target = ROOT / ".local" / name
        target.parent.mkdir(exist_ok=True, parents=True)
        # On Windows rename refuses to overwrite. Only publish verified missing files.
        (staged / name).rename(target)
    dump(run.out / "assets.json", assets())
    return {"verified": len(assets()), "downloaded": missing}


def doctor(device):
    """Read-only, no video sources, network, browser processes, or evidence writes."""
    import onnxruntime

    from motioncapture.__main__ import parser
    from motioncapture.review import SKELETONS

    require(Path(sys.executable).resolve() == APP.resolve(), "Wrong project Python")
    require(sys.version_info[:2] in ((3, 11), (3, 12)), "Expected Python 3.11 or 3.12")
    print("project", ROOT, "revision", revision()[:12])
    print("python", sys.version.split()[0], sys.executable)
    packages = ["av", "numpy", "opencv-python-headless", "pytest", "ruff"]
    for package in packages:
        print(package, md.version(package))
    for pin in (HERE / "requirements.txt").read_text("utf-8").splitlines():
        if not pin or pin.startswith("#"):
            continue
        name, expected = pin.split("==")
        versions = [p.version for p in md.distributions(path=[str(TOOLS)], name=name)]
        if versions != [expected]:
            raise Blocked(f"Run setup. Expected verifier package {pin}, found {versions}")
    browsers = json.loads((TOOLS / "playwright/driver/package/browsers.json").read_text("utf-8"))
    rev = next(
        b["revision"] for b in browsers["browsers"] if b["name"] == "chromium-headless-shell"
    )
    cache = Path(
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        or Path(os.environ["LOCALAPPDATA"]) / "ms-playwright"
    )
    shell = (
        cache
        / f"chromium_headless_shell-{rev}"
        / "chrome-headless-shell-win64"
        / "chrome-headless-shell.exe"
    )
    if not shell.is_file():
        raise Blocked("Chromium absent. Run setup")
    print("browser", shell.name, rev)
    print("providers", onnxruntime.get_available_providers())
    provider = "CUDAExecutionProvider" if device == "cuda" else "CPUExecutionProvider"
    if provider not in onnxruntime.get_available_providers():
        raise Blocked(f"Requested {provider} is unavailable")
    for command in (
        "plan",
        "devices",
        "studio",
        "board",
        "fetch",
        "calibrate",
        "calibrate-usb",
        "sync",
        "solve",
        "demo",
    ):
        require(command in parser().format_help(), f"Missing CLI command {command}")
    print("public assets", inspect_seeds(), "SHA-256 verified")
    for count, model in SKELETONS.items():
        require(model.is_file() and model.read_bytes()[:4] == b"glTF", f"Missing GLB: {model.name}")
        source = ROOT / "assets/blender" / (model.stem + ".blend")
        require(
            source.is_file() and source.stat().st_size > 0, f"Missing Blender source: {source.name}"
        )
        print("Blender", count, model.name, digest(model)[:12])
    print("native worker", "present" if (ROOT / ".local/native/uvc.exe").is_file() else "not built")
    print("free space GiB", round(shutil.disk_usage(ROOT).free / 2**30, 2))
    print("READY for", device, "verification. Stage 06 exercises the actual inference provider.")


def pytest_check(run, stage):
    selected = [str(ROOT / "tests" / node) for node in TESTS.get(stage, ())] or [
        str(ROOT / "tests")
    ]
    report = run.out / "tests.xml"
    code = run.process(
        "pytest",
        [
            APP,
            "-B",
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "--tb=short",
            "-q",
            "--color=no",
            "--basetemp",
            run.work / "pytest-tmp",
            "--junitxml",
            report,
            *selected,
        ],
        timeout=600,
    )
    require(report.is_file(), "pytest did not produce tests.xml. See pytest logs")
    cases = ET.parse(report).findall(".//testcase")
    failed = [
        c.get("name") for c in cases if c.find("failure") is not None or c.find("error") is not None
    ]
    skipped = [c.get("name") for c in cases if c.find("skipped") is not None]
    summary = {"total": len(cases), "failed": failed, "skipped": skipped, "exit": code}
    dump(run.out / "pytest" / "counts.json", summary)
    print("pytest", len(cases), "cases,", len(failed), "failed,", len(skipped), "skipped")
    require(cases and not failed and code == 0, f"pytest exit {code}. {', '.join(failed[:5])}")
    if skipped:
        raise Blocked("Tests skipped: " + ", ".join(skipped[:4]))
    return summary


def start(run):
    out, _ = run.cli("help", "--help")
    require(
        all(k in out for k in ("plan", "board", "fetch", "calibrate", "demo", "solve")),
        "Expected MotionCapture CLI commands",
    )
    values = json.loads(run.cli("plan", "plan")[0])
    cams = values["cameras"]
    require([c["name"] for c in cams] == ["cam01", "cam02", "cam03", "cam04"], "Wrong slot order")
    require([c["extension_m"] for c in cams] == [5, 5, 10, 10], "Wrong extension lengths")
    require(
        values["kind"] == "installation"
        and values["size"] == [1920, 1080]
        and values["fps"] == 30
        and values["format"] == "MJPEG"
        and not values["audio"],
        "Unexpected camera plan",
    )
    require(
        "NB2104F V33" in values["model"] and values["sensor"] == "OV2720", "Wrong device family"
    )
    dump(run.out / "plan.json", values)
    return values["model"]


def drive(run, args):
    stage = args.stage
    if stage == "setup":
        run.check("public-fixtures", lambda: seed(run, args.fetch))
        run.check("doctor", lambda: doctor(args.device))
    run.check("cli-plan", lambda: start(run))
    if stage in ("setup", "launch"):
        return
    from journeys import boards, calibration, field, led, native, simulated

    if stage == "smoke":
        run.check("cli-boards", lambda: boards(run))
        run.check("preview-and-record", lambda: simulated(run))
        run.check("led-events", lambda: led(run))
        return
    complete = stage in ("all", "08")
    run.check("pytest", lambda: pytest_check(run, stage))
    if args.native:
        run.check("native-build-list", lambda: native(run))
    if complete or stage in ("02", "03"):
        run.check("preview-and-record", lambda: simulated(run))
    if complete or stage == "02":
        from wifi_checks import wifi_sources

        run.check("wifi-sources", lambda: wifi_sources(run))
    if complete or stage == "04":
        run.check("cli-boards", lambda: boards(run))
        run.check("cli-calibration", lambda: calibration(run))
    if complete or stage == "05":
        run.check("led-events", lambda: led(run))
    if complete or stage in ("06", "07"):
        from playback import reference

        def inference():
            with lease(BASE / "inference.lock"):
                seed(run)
                return reference(run, imports=stage != "07", both=stage != "06")

        run.check("demo-and-exports", inference)
    if complete or stage == "07":
        from playback import player

        run.check("offline-player", lambda: player(run, False))
    if stage == "08" or args.acceptance:
        run.check("v1-interface", lambda: player(run, True))
        from studio_checks import studio

        run.check("studio-interface", lambda: studio(run))
    if stage == "08" or args.take:
        run.check("field-recording", lambda: field(run, args.take))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage", choices=["setup", "doctor", "launch", "cleanup", "smoke", "all", *TESTS, "08"]
    )
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--acceptance", action="store_true")
    parser.add_argument("--take", type=Path)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    for active, allowed, flag in (
        (args.fetch, ("setup",), "-Fetch"),
        (args.native, ("01", "all", "08"), "-Native"),
        (args.take, ("03", "08", "all"), "-Take"),
        (args.acceptance, ("07", "all", "08"), "-Acceptance"),
        (args.run_id, ("cleanup",), "-RunId"),
    ):
        if active and args.stage not in allowed:
            parser.error(f"{flag} requires one of {allowed}")
    if args.stage == "doctor":
        doctor(args.device)
        return 0
    if args.stage == "cleanup":
        cleanup(args.run_id)
        print("Scratch removed or already absent. Evidence kept:", BASE / "runs" / args.run_id)
        return 0
    run = Run(args.stage, args.device)
    print("Run:", run.id, "stage", args.stage, flush=True)
    try:
        with run.workspace():
            drive(run, args)
    finally:
        cleanup(run.id)
        run.info["cleaned"] = True
        run.info["head_unchanged"] = revision() == run.info["head"]
        run.info["sources_unchanged"] = sources() == run.info["files"]
        run.save()
        print("Evidence:", run.out, flush=True)
    status = {x["status"] for x in run.results}
    if not run.info["head_unchanged"] or not run.info["sources_unchanged"]:
        print("Source changed during run. Repeat before claiming a result.")
        status.add("BLOCKED")
    code = 1 if "FAIL" in status else 2 if "BLOCKED" in status else 0
    run.info["exit"] = code
    run.save()
    print(("PASS", "FAIL", "BLOCKED")[code], "for selected checks only")
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Blocked, ImportError, OSError, ValueError, AssertionError) as exc:
        print("NOT READY:", exc, file=sys.stderr)
        sys.exit(2)
