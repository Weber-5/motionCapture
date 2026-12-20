"""Package a committed MotionCapture version on Windows x64. No development venv is used."""

import argparse
import hashlib
import json
import mmap
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PYTHON = "3.12.16"
BUILDER = (
    "pyinstaller==6.22.3",
    "pyinstaller-hooks-contrib==2026.11",
    "cython==3.2.4",
    "setuptools==80.10.2",
    "wheel==0.46.3",
    "zstandard==0.25.0",
)


def run(*args, cwd=PROJECT, env=None):
    subprocess.run(list(map(str, args)), cwd=cwd, env=env, check=True)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def audit(folder):
    """Check both staging and extracted installations. Never print matched private values."""
    fingerprints = {str(Path.home()), str(PROJECT)}
    needles = [
        s.encode(enc)
        for plain in fingerprints
        for s in (plain, plain.replace("\\", "/"))
        for enc in ("utf-8", "utf-16le")
    ]
    for f in folder.rglob("*"):
        if f.is_symlink() or f.resolve() != f.absolute():
            raise ValueError(f"Unexpected redirect: {f.name}")
        if not f.is_file():
            continue
        if (
            f.suffix.lower()
            in {
                ".mkv",
                ".mp4",
                ".onnx",
                ".npz",
                ".npy",
                ".pth",
                ".avi",
                ".pdb",
                ".csv",
                ".whl",
                ".blend",
            }
            or f.name.endswith((".rig.json", ".bindings.json", ".capture.json", ".views.json"))
            or f.name.lower().startswith(
                (
                    "opencv_videoio_ffmpeg",
                    "libx264",
                    "libx265",
                    "cudnn",
                    "cublas",
                    "cudart",
                    "cufft",
                )
            )
        ):
            raise ValueError(f"Excluded release file: {f.name}")
        if f.stat().st_size:
            with (
                f.open("rb") as handle,
                mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data,
            ):
                if any(data.find(needle) != -1 for needle in needles):
                    raise ValueError(f"Private build path detected in {f.name}")


def checkout(work, revision):
    app = work / "app"
    snapshot = work / "source.zip"
    run(
        "git",
        "archive",
        "--format=zip",
        "-o",
        snapshot,
        revision,
        "motioncapture",
        "native",
        "src-tauri",
        "desktop",
        "pyproject.toml",
        "uv.lock",
        "LICENSE",
        "THIRD_PARTY.md",
    )
    with zipfile.ZipFile(snapshot) as z:
        z.extractall(app)
    return app


def setup(work):
    run("uv", "pip", "install", "--target", work / "uv", "--no-deps", "uv==0.14.0")
    uv = work / "uv/bin/uv.exe"
    run(uv, "python", "install", "--no-bin", "--install-dir", work / "python", PYTHON)
    base = work / "python" / f"cpython-{PYTHON}-windows-x86_64-none" / "python.exe"
    locator = (
        Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    )
    vs = subprocess.check_output(
        [
            locator,
            "-latest",
            "-products",
            "*",
            "-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
            "-property",
            "installationPath",
        ],
        text=True,
    ).strip()
    crt = max(Path(vs).glob("VC/Redist/MSVC/*/x64/Microsoft.VC*.CRT"))
    return uv, base, crt


def environment(app, work, uv, base, edition):
    venv = work / edition
    run(
        uv,
        "sync",
        "--locked",
        "--python",
        base,
        "--no-dev",
        "--extra",
        "cpu",
        cwd=app,
        env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(venv)},
    )
    python = venv / "Scripts/python.exe"
    run(uv, "pip", "install", "--python", python, *BUILDER, cwd=app)
    return python


def use_video(uv, python, base, video):
    (wheel,) = (video / "av-16.1.0/dist").glob("av-*.whl")
    for dll in (video / "ffmpeg-sdk/bin").glob("*.dll"):
        shutil.copyfile(dll, base.parent / dll.name)
    run(uv, "pip", "install", "--python", python, "--no-deps", "--reinstall", wheel)


def switch_to_gpu(uv, python, app, wheels):
    packages = tomllib.loads((app / "uv.lock").read_text("utf-8"))["package"]
    (wheel,) = (
        file
        for p in packages
        if p["name"] == "onnxruntime-gpu"
        for file in p["wheels"]
        if file["url"].endswith("cp312-cp312-win_amd64.whl")
    )
    sha = wheel["hash"].split(":")[1]
    package = wheel["url"] + "#sha256=" + sha
    if wheels:
        path = wheels / wheel["url"].rsplit("/", 1)[-1]
        if digest(path) != sha:
            raise ValueError("Invalid ONNX Runtime GPU wheel")
        package = path
    run(uv, "pip", "uninstall", "--python", python, "onnxruntime")
    run(uv, "pip", "install", "--python", python, "--no-deps", package)


def freeze(app, work, python, crt, video, edition, cache):
    sdk = video / "ffmpeg-sdk"
    out = work / ("frozen-" + edition)
    env = {
        **os.environ,
        "MOTION_FFMPEG_SDK": str(sdk),
        "MOTION_CRT": str(crt),
        "PYINSTALLER_CONFIG_DIR": str(work / "pyinstaller-cache"),
        "PATH": os.pathsep.join(
            map(
                str,
                [
                    crt,
                    sdk / "bin",
                    Path(os.environ["SystemRoot"]) / "System32",
                    os.environ["SystemRoot"],
                ],
            )
        ),
    }
    run(
        python,
        "-I",
        "-B",
        "-m",
        "PyInstaller",
        "--distpath",
        out,
        "--workpath",
        work / ("hooks-" + edition),
        "desktop/engine.spec",
        cwd=app,
        env=env,
    )
    engine = out / "motion-engine"
    run(
        python,
        "-I",
        "-B",
        "-X",
        "utf8",
        "desktop/check_engine.py",
        engine / "motion-engine.exe",
        "--edition",
        edition,
        *(["--cache", cache] if cache else []),
        cwd=app,
    )
    audit(engine)
    return engine


def package(app, work, engine, python, video, edition, version, revision, output):
    binaries = app / "src-tauri/binaries"
    binaries.mkdir()
    shutil.copyfile(
        engine / "motion-engine.exe", binaries / "motion-engine-x86_64-pc-windows-msvc.exe"
    )
    shutil.copytree(engine / "runtime", binaries / "runtime")
    run(
        python,
        "-I",
        "-B",
        "-X",
        "utf8",
        "desktop/notices.py",
        binaries / "notices",
        video,
        work / "notice-cache",
        cwd=app,
    )
    (binaries / "notices/build.json").write_text(
        json.dumps({"version": version, "edition": edition, "revision": revision}, indent=2),
        encoding="utf-8",
    )
    audit(binaries)
    target = work / "target"
    flags = "\x1f".join(
        [
            f"--remap-path-prefix={Path.home()}=/build-home",
            f"--remap-path-prefix={app}=/motioncapture",
            f"--remap-path-prefix={work}=/build",
            "-C",
            "link-arg=/PDBALTPATH:%_PDB%",
        ]
    )
    config = {
        **os.environ,
        "CARGO_TARGET_DIR": str(target),
        "CARGO_ENCODED_RUSTFLAGS": flags,
        "CARGO_BUILD_JOBS": "6",
    }
    run(
        app / "desktop/node_modules/.bin/tauri.cmd",
        "build",
        "--ci",
        "--config",
        "desktop/bundle.json",
        "--bundles",
        "nsis",
        "--",
        "--locked",
        cwd=app,
        env=config,
    )
    host = target / "release/MotionCapture.exe"
    shutil.copyfile(host, engine / host.name)
    audit(engine)
    (setup,) = (target / "release/bundle/nsis").glob("*-setup.exe")
    label = "NVIDIA" if edition == "gpu" else "CPU"
    artifact = output / f"MotionCapture-{version}-Windows-x64-{label}-setup.exe"
    if artifact.exists():
        raise FileExistsError(artifact)
    shutil.copyfile(setup, artifact)
    binaries.rename(work / ("staged-" + edition))
    print(artifact.name, artifact.stat().st_size, digest(artifact), flush=True)
    return artifact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--work", type=Path, required=True, help="Short local build root with no spaces"
    )
    parser.add_argument("--edition", choices=("cpu", "gpu", "both"), default="both")
    parser.add_argument("--video", type=Path, help="Reuse an SDK built by desktop/video.py")
    parser.add_argument("--wheels", type=Path, help="Already downloaded and pinned GPU ORT wheel")
    parser.add_argument("--cache", type=Path, help="Optional public demo + model cache for checks")
    parser.add_argument("--output", type=Path, default=PROJECT / ".local/releases")
    args = parser.parse_args()
    if os.name != "nt" or sys.version_info < (3, 11):
        parser.error("Use Windows x64 and Python 3.11 or newer")
    root = args.work.resolve()
    if root.is_relative_to(Path.home()) or not str(root).isascii() or " " in str(root):
        parser.error("Use a short ASCII directory outside the user profile, e.g. D:\\MCBuild")
    root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="mc-", dir=root))
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, cwd=PROJECT).strip()
    print(f"Building {revision} in {work}", flush=True)
    app = checkout(work, revision)
    version = tomllib.loads((app / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    if (
        json.loads((app / "src-tauri/tauri.conf.json").read_text("utf-8"))["version"] != version
        or tomllib.loads((app / "src-tauri/Cargo.toml").read_text("utf-8"))["package"]["version"]
        != version
    ):
        raise ValueError("Desktop and Python versions differ")
    output = args.output.resolve() / ("v" + version)
    output.mkdir(exist_ok=True, parents=True)
    editions = ["cpu", "gpu"] if args.edition == "both" else [args.edition]
    video = args.video.resolve() if args.video else work / "video"
    uv, base, crt = setup(work)
    run("pwsh", "-NoProfile", "-File", "native/build.ps1", cwd=app)
    run(
        "npm.cmd",
        "ci",
        "--prefix",
        "desktop",
        "--ignore-scripts",
        "--no-audit",
        "--no-fund",
        cwd=app,
    )
    artifacts = []
    for i, edition in enumerate(editions):
        python = environment(app, work, uv, base, edition)
        if not i:
            if not args.video:
                run(python, "-I", "-X", "utf8", "desktop/video.py", video, cwd=app)
            sources = output / f"MotionCapture-{version}-video-sources.zip"
            run(
                python, "-I", "-X", "utf8", "desktop/video.py", video, "--sources", sources, cwd=app
            )
            artifacts.append(sources)
        use_video(uv, python, base, video)
        if edition == "gpu":
            switch_to_gpu(uv, python, app, args.wheels.resolve() if args.wheels else None)
        binary = freeze(
            app, work, python, crt, video, edition, args.cache.resolve() if args.cache else None
        )
        artifacts.append(
            package(app, work, binary, python, video, edition, version, revision, output)
        )
    with (output / "SHA256SUMS.txt").open("x", encoding="ascii", newline="\n") as hashes:
        for file in artifacts:
            print(f"{digest(file)}  {file.name}", file=hashes)
    print(f"Release files: {output}", flush=True)


if __name__ == "__main__":
    main()
