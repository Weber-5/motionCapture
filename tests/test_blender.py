"""Contract between the checked-in Blender GLB, player, and per-take local exports."""

import base64
import json
import struct
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
import pytest

from motioncapture.analysis import Capture
from motioncapture.geometry import Reconstruction
from motioncapture.landmarks import point_catalog
from motioncapture.library import Library
from motioncapture.markers import NAMES
from motioncapture.review import SKELETONS, read_payload, write_review
from motioncapture.simulation import virtual_camera


@pytest.mark.parametrize("count", [133, 168])
def test_glb_skin_has_one_rigid_binding_per_vertex_and_both_hands(count):
    data = SKELETONS[count].read_bytes()
    magic, version, total, n, kind = struct.unpack_from("<4s4I", data)
    assert magic == b"glTF" and version == 2 and total == len(data) and kind == 0x4E4F534A
    doc = json.loads(data[20 : 20 + n])
    assert "Blender" in doc["asset"]["generator"]
    assert len(doc["buffers"]) == 1 and "uri" not in doc["buffers"][0]
    (node,) = [node for node in doc["nodes"] if "mesh" in node]
    bindings = json.loads(node["extras"]["mc_bindings"])
    skin = doc["skins"][node["skin"]]
    joints = [doc["nodes"][i]["name"] for i in skin["joints"]]
    assert len(joints) == len(bindings) == count
    ids = [entry["id"] for entry in point_catalog(count == 168) if entry["index"] is not None]
    assert ids == json.loads(node["extras"]["mc_point_ids"])
    assert set(joints) == set(bindings) == {f"Joint.{i}" for i in ids}
    for key in ids:
        spec = bindings[f"Joint.{key}"]
        assert spec["from"] == key and (spec["to"] is None or spec["to"] in ids)
        assert spec["parent"] is None or spec["parent"] in bindings
        assert np.linalg.norm(np.subtract(spec["end"], spec["start"])) > 1e-6
    assert bindings["Joint.5"]["to"] == 7 and bindings["Joint.6"]["to"] == 8
    assert bindings["Joint.119"]["to"] == 120 and bindings["Joint.19"]["to"] == 17
    segments = json.loads(node["extras"]["mc_segments"])
    assert [s["index"] for s in segments] == list(range(1, len(segments) + 1))
    assert len({s["name"] for s in segments}) == len(segments)
    sources = set()
    for segment in segments:
        assert segment["owner"] in ids and segment["drivers"]
        for driver in segment["drivers"]:
            sources.update([driver["from"], driver["to"]])
            for ref in driver["refs"]:
                sources.update(ref["pair"])
    assert sources <= set(ids) | {
        "shoulder_center",
        "pelvis_center",
        "head",
        "psis_center",
        "asis_center",
    }
    if count == 168:
        meshes = [name for s in segments for name in s["surfaces"]]
        assert len(meshes) == len(set(meshes)) == 102
        assert {"r_femur", "l_patella", "hat_skull", "l_tibia", "r_fibula", "l_bofoot"} <= set(
            meshes
        )
        assert {"psis_center", "asis_center"} <= sources
        assert {"synthpose:" + n for n in NAMES if "SIS" not in n} <= sources
        assert "MyoHub/myo_sim" in node["extras"]["mc_attribution"]
    else:
        assert all("surfaces" not in s for s in segments)

    def read(idx, dtype, columns):
        acc = doc["accessors"][idx]
        bb = doc["bufferViews"][acc["bufferView"]]
        assert "byteStride" not in bb
        offset = 28 + n + bb.get("byteOffset", 0) + acc.get("byteOffset", 0)
        return np.frombuffer(
            data, dtype=dtype, count=columns * acc["count"], offset=offset
        ).reshape(-1, columns)

    markers, used = set(), set()
    for prim in doc["meshes"][node["mesh"]]["primitives"]:
        a = prim["attributes"]
        weights = read(a["WEIGHTS_0"], "<f4", 4)
        indices = read(a["JOINTS_0"], "u1", 4)
        parts = read(a["_MC_SEGMENT"], "<f4", 1).ravel()
        assert (parts == np.rint(parts)).all()
        assert parts.min() >= 0 and parts.max() <= len(segments)
        assert np.all(weights[:, 0] == 1.0) and np.all(weights[:, 1:] == 0.0)
        assert indices[:, 0].max() < len(joints)
        markers.update(indices[parts == 0, 0].tolist())
        used.update(parts.tolist())
        for part in np.unique(parts[parts > 0]):
            owner = segments[int(part) - 1]["owner"]
            assert np.all(indices[parts == part, 0] == joints.index(f"Joint.{owner}"))
        assert np.isfinite(read(a["POSITION"], "<f4", 3)).all()
        triangles = read(prim["indices"], "<u2", 1).ravel().reshape(-1, 3)
        # A triangle never straddles two rigid parts, including at an occlusion.
        assert np.all(np.ptp(indices[triangles, 0], axis=1) == 0)
        assert np.all(np.ptp(parts[triangles], axis=1) == 0)
    assert markers == set(range(count))
    assert used == set(range(len(segments) + 1))


@pytest.mark.parametrize("count", [132, 134, 167, 169])
def test_unsupported_point_count_never_writes_a_mislabeled_player(scratch, count):
    capture = SimpleNamespace(geometry=SimpleNamespace(xyz=np.empty((1, count, 3))))
    html = scratch / "review.html"
    with pytest.raises(ValueError, match=str(count)):
        write_review(capture, html)
    assert not html.exists()


@pytest.mark.parametrize("count", [133, 168])
def test_offline_payload_embeds_the_glb_and_zip_includes_no_raw_media(scratch, count):
    lib = Library(scratch, True)
    folder = lib.results / "simulation"
    cameras = [virtual_camera(i) for i in range(4)]
    geometry = Reconstruction(
        np.ones((2, count, 3)),
        np.ones((4, 2, count), bool),
        np.zeros((2, count)),
        np.full((2, count), 45.0),
    )
    capture = Capture(np.array([3.0, 3.1]), np.ones((4, 2, count, 3)), cameras, geometry, {})
    capture.save(folder)
    html = folder / "review.html"
    write_review(capture, html, simulated=True)
    payload = json.loads(read_payload(html))
    assert payload["time_origin_s"] == 3.0 and payload["point_ids"]["p"][23] == 91
    raw = (
        html.read_text("utf-8")
        .split('<script id="mc-glb" type="application/octet-stream">')[1]
        .split("</script>")[0]
    )
    assert base64.b64decode(raw, validate=True) == SKELETONS[count].read_bytes()
    assert len(payload["point_ids"]["quality"]) == count
    assert payload["skeleton"] == SKELETONS[count].name
    assert all(
        "http" not in line
        for line in html.read_text("utf-8").splitlines()
        if "src=" in line and "<script " in line
    )
    (folder / "metrics.json").write_text(
        json.dumps({"source": "simulated", "anatomy": count == 168}), encoding="utf-8"
    )
    (folder / "timing.json").write_text("{}", encoding="utf-8")
    (folder / "do-not-share.mkv").write_bytes(b"private")
    if count == 133:
        (folder / "markers.csv").write_bytes(b"unrelated")
    lib.refresh()
    assert lib.exports["simulation"]["anatomy"] == (count == 168)
    assert json.loads(lib.payload("simulation")) == payload
    buf = BytesIO()
    lib.archive("simulation", buf)
    with ZipFile(buf) as bundle:
        assert set(bundle.namelist()) == {
            "capture.npz",
            "review.html",
            "angles.csv",
            "landmarks.csv",
            "points.json",
            "metrics.json",
            "derived.csv",
            "timing.json",
        } | ({"markers.csv"} if count == 168 else set())
        assert all(bundle.read(n) == (folder / n).read_bytes() for n in bundle.namelist())
    with pytest.raises(ValueError, match="已完成"):
        lib.archive("../missing", BytesIO())
