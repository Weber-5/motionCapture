"""Contract between the checked-in Blender GLB, player, and per-take local exports."""

import base64
import json
import struct
from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pytest

from motioncapture.analysis import Capture
from motioncapture.geometry import Reconstruction
from motioncapture.landmarks import point_catalog
from motioncapture.library import Library
from motioncapture.review import SKELETON, read_payload, write_review
from motioncapture.simulation import virtual_camera


def test_glb_skin_has_one_rigid_binding_per_vertex_and_both_hands():
    data = SKELETON.read_bytes()
    magic, version, total, n, kind = struct.unpack_from("<4s4I", data)
    assert magic == b"glTF" and version == 2 and total == len(data) and kind == 0x4E4F534A
    doc = json.loads(data[20 : 20 + n])
    assert "Blender" in doc["asset"]["generator"]
    assert len(doc["buffers"]) == 1 and "uri" not in doc["buffers"][0]
    (node,) = [node for node in doc["nodes"] if "mesh" in node]
    bindings = json.loads(node["extras"]["mc_bindings"])
    skin = doc["skins"][node["skin"]]
    joints = [doc["nodes"][i]["name"] for i in skin["joints"]]
    assert len(joints) == len(bindings) == 121
    assert set(joints) == set(bindings)
    ids = {entry["id"] for entry in point_catalog()} | {"head", None}
    assert all(b["from"] in ids and b["to"] in ids for b in bindings.values())
    assert bindings["UpperArm.L"]["from"] == 5 and bindings["UpperArm.R"]["from"] == 6
    assert bindings["Index.04.R"]["to"] == 120 and bindings["Foot.L"]["from"] == 19
    assert all(f"Joint.{i}" in bindings for i in [*range(5, 17), *range(91, 133)])

    def read(idx, dtype, columns):
        acc = doc["accessors"][idx]
        bb = doc["bufferViews"][acc["bufferView"]]
        assert "byteStride" not in bb
        offset = 28 + n + bb.get("byteOffset", 0) + acc.get("byteOffset", 0)
        return np.frombuffer(
            data, dtype=dtype, count=columns * acc["count"], offset=offset
        ).reshape(-1, columns)

    used = set()
    for prim in doc["meshes"][node["mesh"]]["primitives"]:
        a = prim["attributes"]
        weights = read(a["WEIGHTS_0"], "<f4", 4)
        indices = read(a["JOINTS_0"], "u1", 4)
        assert np.all(weights[:, 0] == 1.0) and np.all(weights[:, 1:] == 0.0)
        assert indices[:, 0].max() < len(joints)
        used.update(indices[:, 0].tolist())
        assert np.isfinite(read(a["POSITION"], "<f4", 3)).all()
        triangles = read(prim["indices"], "<u2", 1).ravel().reshape(-1, 3)
        # A triangle never straddles two rigid parts, including at an occlusion.
        assert np.all(np.ptp(indices[triangles, 0], axis=1) == 0)
    assert used == set(range(len(joints)))


def test_offline_payload_embeds_the_glb_and_zip_includes_no_raw_media(scratch):
    lib = Library(scratch, True)
    folder = lib.results / "simulation"
    cameras = [virtual_camera(i) for i in range(4)]
    geometry = Reconstruction(
        np.ones((2, 133, 3)),
        np.ones((4, 2, 133), bool),
        np.zeros((2, 133)),
        np.full((2, 133), 45.0),
    )
    capture = Capture(np.array([3.0, 3.1]), np.ones((4, 2, 133, 3)), cameras, geometry, {})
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
    assert base64.b64decode(raw, validate=True) == SKELETON.read_bytes()
    assert all(
        "http" not in line
        for line in html.read_text("utf-8").splitlines()
        if "src=" in line and "<script " in line
    )
    (folder / "metrics.json").write_text('{"source":"simulated","anatomy":false}', encoding="utf-8")
    (folder / "timing.json").write_text("{}", encoding="utf-8")
    (folder / "do-not-share.mkv").write_bytes(b"private")
    (folder / "markers.csv").write_bytes(b"unrelated")
    lib.refresh()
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
        }
        assert all(bundle.read(n) == (folder / n).read_bytes() for n in bundle.namelist())
    with pytest.raises(ValueError, match="已完成"):
        lib.archive("../missing", BytesIO())
