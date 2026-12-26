"""First-run setup in a disposable application cache, never the installed user's profile."""

import sys
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from motioncapture import assets, cuda_runtime, runtime
from motioncapture.studio import Station


@pytest.fixture()
def desktop(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(cuda_runtime, "hardware", lambda: (12070, "Test NVIDIA adapter"))
    monkeypatch.setattr(cuda_runtime, "_install_roots", lambda *_: ())
    monkeypatch.setattr(cuda_runtime, "toolkits", lambda: {scratch / "toolkit": "12.6"})
    providers = ["CPUExecutionProvider", "CUDAExecutionProvider"]
    ort = SimpleNamespace(__version__="test", get_available_providers=lambda: providers)
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    return providers


def test_detected_gpu_and_toolkit_do_not_imply_available_inference(desktop, monkeypatch):
    result = runtime.inventory()
    assert result["adapter"] == "Test NVIDIA adapter"
    assert result["driver"] == 12070 and result["toolkit"] == "12.6"
    assert result["cuda_build"] and not result["cuda"]
    assert result["modules"]["gpu"] == "missing" and result["gpu_source"] is None
    monkeypatch.setattr(cuda_runtime, "valid_runtime", lambda **kw: True)
    ready = runtime.inventory(verify=True)
    assert ready["cuda"] and ready["gpu_source"] == "managed"
    assert ready["modules"]["gpu"] == "verified"
    monkeypatch.setattr(cuda_runtime, "hardware", lambda: (11080, "Test NVIDIA adapter"))
    assert not runtime.inventory()["cuda"]
    desktop.remove("CUDAExecutionProvider")
    cpu = runtime.inventory()
    assert cpu["adapter"] and not cpu["cuda_build"] and not cpu["cuda"]
    assert "gpu" not in cpu["modules"]


def test_toolkit_detection_does_not_execute_nvcc(scratch, monkeypatch):
    base = scratch / "v12.6"
    (base / "bin").mkdir(parents=True)
    (base / "bin/nvcc.exe").write_bytes(b"not an executable")
    (base / "version.json").write_text('{"cuda":{"version":"12.6.3"}}')
    monkeypatch.setattr(cuda_runtime, "_install_roots", lambda *_: [base])
    assert cuda_runtime.toolkits() == {base / "bin": "12.6"}


def test_reuse_only_a_complete_pinned_system_runtime(desktop, scratch, monkeypatch):
    toolkit = scratch / "toolkit"
    dnn = scratch / "cuDNN/bin"
    toolkit.mkdir()
    dnn.mkdir(parents=True)
    expected = {"bytes": 4, "sha256": sha256(b"good").hexdigest()}
    monkeypatch.setattr(
        cuda_runtime,
        "PACKAGES",
        [
            {
                "name": "test",
                "files": {
                    "lib/cudart64_12.dll": expected,
                    "lib/cudnn64_9.dll": expected,
                    "License.txt": expected,
                },
            }
        ],
    )
    monkeypatch.setattr(cuda_runtime, "_install_roots", lambda *_: [dnn.parent])
    (toolkit / "cudart64_12.dll").write_bytes(b"good")
    assert not runtime.inventory()["cuda"]
    (dnn / "cudnn64_9.dll").write_bytes(b"good")
    info = runtime.inventory(verify=True)
    assert info["cuda"] and info["gpu_source"] == "system"
    assert cuda_runtime.checked_directories() == [toolkit.resolve(), dnn.resolve()]
    (dnn / "cudnn64_9.dll").write_bytes(b"evil")
    assert not runtime.inventory()["cuda"]
    with pytest.raises(ValueError, match="校验"):
        cuda_runtime.checked_directories()


def test_import_recognizes_complete_groups_without_download(desktop, monkeypatch, scratch):
    offline = scratch / "离线包"
    (offline / "models").mkdir(parents=True)
    (offline / "demo/videos").mkdir(parents=True)
    digest = sha256(b"ok").hexdigest()
    monkeypatch.setattr(assets, "MODELS", {k: ("", "", digest) for k in ("det.onnx", "pose.onnx")})
    monkeypatch.setattr(assets, "ANATOMY_SHA", digest)
    monkeypatch.setattr(assets, "SAMPLE_SHA", {"videos/cam01.mp4": digest})
    monkeypatch.setattr(assets, "urlopen", lambda *a, **kw: pytest.fail("unexpected download"))
    monkeypatch.setattr(
        cuda_runtime, "urlopen", lambda *a, **kw: pytest.fail("unexpected download")
    )

    def load():
        return runtime.manage("prepare", "bundle", str(offline), "cpu", False, lambda _: None)

    (offline / "models/det.onnx").write_bytes(b"ok")
    with pytest.raises(ValueError, match="未找到完整组件"):
        load()
    assert not assets.MODEL_DIR.exists()
    (offline / "models/pose.onnx").write_bytes(b"ok")
    (offline / "models/synthpose.onnx").write_bytes(b"ok")
    (offline / "demo/videos/cam01.mp4").write_bytes(b"ok")
    report = load()
    assert set(report["imported"]) == {"basic", "anatomy", "demo"}
    assert report["modules"] == {
        "basic": "verified",
        "anatomy": "verified",
        "demo": "verified",
        "gpu": "missing",
    }
    monkeypatch.setattr(runtime, "prepare", lambda *_: pytest.fail("rewrote a verified group"))
    assert load()["modules"] == report["modules"]


def test_bundle_is_local_only_and_failed_import_is_reported_in_its_own_panel(desktop, scratch):
    app = Station(scratch / "studio", True)
    try:
        op = {"op": "components", "operation": "prepare", "group": "bundle"}
        with pytest.raises(ValueError, match="离线包"):
            app.action(dict(op, download=True))
        app.action(dict(op, directory=str(scratch)))
        app.thread.join(10)
        notice = app.snapshot()["feedback"]
        assert notice["kind"] == "components" and notice["failed"]
        assert "未找到完整组件" in notice["message"]
        app.action({"op": "archive", "directory": str(scratch / "archive")})
        app.thread.join(10)
        assert app.snapshot()["feedback"]["kind"] == "archive"
        assert app.snapshot()["feedback"]["failed"]
    finally:
        app.close()


@pytest.mark.parametrize(
    ("gpu", "driver", "message"),
    [
        (False, 12070, "NVIDIA 版"),
        (True, None, "驱动"),
        (True, 11040, "驱动"),
        (True, 12070, "运行库"),
    ],
)
def test_self_test_distinguishes_edition_driver_and_runtime(
    desktop, monkeypatch, gpu, driver, message
):
    if not gpu:
        desktop.remove("CUDAExecutionProvider")
    monkeypatch.setattr(cuda_runtime, "hardware", lambda: (driver, None))
    monkeypatch.setattr(runtime, "_inspect", lambda *args: "verified")
    monkeypatch.setattr(runtime, "probe", lambda *_: pytest.fail("Unexpected GPU session"))
    report = runtime.manage("verify", None, None, "cuda", False, lambda _: None)
    assert message in report["probe"]["error"]
    assert report["probe"]["device"] == "cuda" and not report["probe"]["anatomy"]


def test_automatic_discovery_does_not_open_or_create_any_capture(desktop, scratch):
    app = Station(Path("station"), True)
    try:
        assert app.snapshot()["runtime"]["adapter"] == "Test NVIDIA adapter"
        assert not app.rig.views and not list(app.takes.iterdir())
        assert not (scratch / ".local/updates.json").exists()
    finally:
        app.close()


def test_missing_demo_has_gui_recovery_and_no_storage_warning(desktop, scratch):
    app = Station(scratch / "studio-simulated", True)
    try:
        app.action({"op": "solve", "demo": True, "device": "cpu"})
        app.thread.join(10)
        info = app.snapshot()
        assert info["feedback"] is None and not info["job"]
        assert "公开样例" in info["notice"] and "环境与模型" in info["notice"]
        assert "python" not in info["notice"]
        assert not list(app.library.results.iterdir())
    finally:
        app.close()
