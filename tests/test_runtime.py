import io
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pytest

from motioncapture import assets, cuda_runtime, runtime
from motioncapture.studio import Station


def test_model_import_and_online_repair_validate_before_replacing(scratch, monkeypatch):
    good = b"pinned model"
    digest = sha256(good).hexdigest()
    monkeypatch.setattr(assets, "MODEL_DIR", scratch / "cache" / "models")
    monkeypatch.setattr(assets, "ANATOMY_SHA", digest)
    source = scratch / "offline"
    source.mkdir()
    file = source / "synthpose.onnx"
    file.write_bytes(b"incorrect")
    target = assets.MODEL_DIR / file.name
    with pytest.raises(ValueError, match="Hash mismatch"):
        runtime.prepare("anatomy", str(source), print)
    assert not target.exists()
    file.write_bytes(good)
    runtime.prepare("anatomy", str(source), print)
    assert target.read_bytes() == good and file.read_bytes() == good
    target.write_bytes(b"keep")
    monkeypatch.setattr(assets, "urlopen", lambda *a, **kw: io.BytesIO(b"wrong"))
    with pytest.raises(ValueError, match="Hash mismatch"):
        runtime.prepare("anatomy", None, print)
    assert target.read_bytes() == b"keep"
    monkeypatch.setattr(assets, "urlopen", lambda *a, **kw: io.BytesIO(good))
    runtime.prepare("anatomy", None, print)
    assert runtime._inspect("anatomy", True) == "verified"
    assert target.read_bytes() == good
    assert next(target.parent.glob("*.invalid-*")).read_bytes() == b"keep"


def test_gpu_import_verifies_archive_and_each_allowed_file(scratch, monkeypatch):
    monkeypatch.setattr(cuda_runtime, "RUNTIME", scratch / "managed" / "cuda")
    pinned = b"example"
    archive = scratch / "example.whl"
    with ZipFile(archive, "x") as z:
        z.writestr("nvidia/lib/bin/demo.dll", pinned)
        z.writestr("../not-selected.txt", b"omit")
    spec = {
        "filename": archive.name,
        "name": "test-package",
        "sha256": sha256(archive.read_bytes()).hexdigest(),
        "size": archive.stat().st_size,
        "files": {
            "nvidia/lib/bin/demo.dll": {"sha256": sha256(pinned).hexdigest(), "bytes": len(pinned)}
        },
    }
    monkeypatch.setattr(cuda_runtime, "PACKAGES", [spec])
    cuda_runtime.prepare_gpu(scratch, print)
    assert list(cuda_runtime.checked_directory().iterdir()) == [
        (cuda_runtime.RUNTIME / "demo.dll").resolve()
    ]
    assert not list(scratch.rglob("not-selected.txt"))
    (cuda_runtime.RUNTIME / "demo.dll").write_bytes(b"damaged")
    with pytest.raises(ValueError, match="校验"):
        cuda_runtime.checked_directory()
    archive.write_bytes(b"wrong")
    with pytest.raises(ValueError, match="校验"):
        cuda_runtime.prepare_gpu(scratch, print)
    assert (cuda_runtime.RUNTIME / "demo.dll").read_bytes() == b"damaged"


def test_env_check_is_offline_and_download_requires_explicit_selection(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    monkeypatch.setattr(assets, "urlopen", lambda *a, **kw: pytest.fail("unexpected download"))
    station = Station(Path("studio-simulated"), simulate=True)
    try:
        assert station.snapshot()["runtime"]["modules"]["basic"] == "missing"
        with pytest.raises(ValueError, match="明确"):
            station.action({"op": "components", "operation": "prepare", "group": "basic"})
        with pytest.raises(ValueError, match="不适用"):
            station.action(
                {"op": "components", "operation": "prepare", "group": "custom", "download": True}
            )
        station.action({"op": "components", "operation": "verify", "device": "cpu"})
        station.thread.join(10)
        assert station.job is None
        assert "基础模型" in station.snapshot()["runtime"]["probe"]["error"]
    finally:
        station.close()


def test_download_limits_and_failed_import_preserve_previous_copy(scratch):
    destination = scratch / "model"
    destination.write_bytes(b"old")
    with pytest.raises(OSError):
        assets.install_verified(scratch / "missing", destination)
    assert destination.read_bytes() == b"old"
    with pytest.raises(ValueError, match="大小"):
        assets.transfer(io.BytesIO(b"too big"), io.BytesIO(), limit=3)
