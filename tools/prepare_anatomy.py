"""Build the anatomical reference for Blender, offline from a pinned MyoSim checkout.

This is a developer-only conversion. No MuJoCo or MyoSim installation is needed
to run MotionCapture. See tools/ANATOMY.md for provenance and exact commands.
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

REVISION = "5cd36ee4d823bced6cbd7c02424458ed0fefb2b2"
CACHE = Path(__file__).resolve().parents[1] / ".local" / "bio-source"


def extract(output):
    import fast_simplification
    import mujoco
    import myo_sim

    model, data = myo_sim.load("myofullbody")
    # Forward kinematics alone does not enforce joint equality constraints.
    # At the reference pose the independent coordinate displacement is zero,
    # so the constant term positions each dependent joint (notably the patella).
    for eq in np.flatnonzero(model.eq_type == mujoco.mjtEq.mjEQ_JOINT):
        if model.eq_active0[eq]:
            index = model.jnt_qposadr[model.eq_obj1id[eq]]
            data.qpos[index] = model.qpos0[index] + model.eq_data[eq, 0]
    mujoco.mj_forward(model, data)
    # The model faces -Y. Our floor board defines +Y as the forward direction.
    turn = np.diag([-1.0, -1.0, 1.0])
    origin = (data.body("femur_r").xpos + data.body("femur_l").xpos) / 2
    origin[2] = 0
    meshes = {}
    bottom = np.inf
    for i, index in enumerate(model.geom_dataid):
        if model.geom_type[i] != mujoco.mjtGeom.mjGEOM_MESH:
            continue
        name = model.mesh(index).name
        a = model.mesh_vertadr[index]
        f = model.mesh_faceadr[index]
        vertices = model.mesh_vert[a : a + model.mesh_vertnum[index]]
        vertices = (
            vertices @ data.geom_xmat[i].reshape(3, 3).T + data.geom_xpos[i] - origin
        ) @ turn
        if name.endswith(("_foot", "_bofoot")):
            bottom = min(bottom, vertices[:, 2].min())
        if name in meshes:
            raise ValueError(f"Ambiguous mesh name {name}")
        meshes[name] = (vertices, model.mesh_face[f : f + model.mesh_facenum[index]])
    assert np.isfinite(bottom)
    origin[2] = bottom
    arrays = {"revision": np.array(REVISION)}
    for name, (v, f) in meshes.items():
        v[:, 2] -= bottom
        # The carpal and finger meshes account for most of the source triangles.
        # Simplify each separately to keep all surfaces and rigid boundaries.
        if name.endswith(("_l", "_r")) and len(v) > 1000:
            v, f = fast_simplification.simplify(v.copy(), f.copy(), target_count=520)
        # STL may contain duplicate faces, sometimes wound in opposite directions.
        # Filter before assigning materials, preserving winding and the first face.
        _, first = np.unique(np.sort(f, axis=1), axis=0, return_index=True)
        used, indices = np.unique(f[np.sort(first)], return_inverse=True)
        arrays["v_" + name] = v[used].astype(np.float32)
        arrays["f_" + name] = indices.reshape(-1, 3).astype(np.int32)
    for i in range(1, model.nbody):
        name = model.body(i).name
        arrays["joint_" + name] = ((data.xpos[i] - origin) @ turn).astype(np.float32)
    np.savez_compressed(output, **arrays)
    print(f"Prepared {len(meshes)} rigid surfaces in metres")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, nargs="?", default=CACHE / "myo_sim")
    parser.add_argument("--output", type=Path, default=CACHE / "myofullbody.npz")
    args = parser.parse_args()
    checkout = args.checkout.resolve()
    revision = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
    ).strip()
    if revision != REVISION:
        raise ValueError(f"Rebuild from MyoSim commit {REVISION}")
    target = args.output.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    # Windows MuJoCo loaders may fail to open non-ASCII absolute STL paths.
    with TemporaryDirectory(prefix="mocap-body-") as temp:
        shutil.copytree(
            checkout / "myo_sim",
            Path(temp) / "myo_sim",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        prev = Path.cwd()
        try:
            os.chdir(temp)
            sys.path.insert(0, temp)
            extract(target)
        finally:
            os.chdir(prev)
            sys.path.pop(0)


if __name__ == "__main__":
    main()
