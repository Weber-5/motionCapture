"""Build either of the two measured-point MotionCapture rigs in Blender.

Run this as a Blender --background --factory-startup Python script. It creates
a new scene, exports one rigged GLB and reimports that file in an empty scene.
No camera, recording, subject geometry or network access is involved.
"""

import argparse
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from rig_points import add_face, anatomical_pose, hierarchy

from motioncapture.landmarks import point_catalog


def options():
    p = argparse.ArgumentParser()
    p.add_argument("--anatomy", action="store_true")
    p.add_argument("--reference", type=Path, default=ROOT / ".local/bio-source/myofullbody.npz")
    p.add_argument("--output", type=Path)
    p.add_argument("--blend", type=Path)
    args = p.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
    name = "skeleton-anatomy" if args.anatomy else "skeleton"
    args.output = args.output or ROOT / "motioncapture/viewer" / (name + ".glb")
    args.blend = args.blend or ROOT / "assets/blender" / (name + ".blend")
    return args


def rest_pose():
    """Metres, +Z up, facing +Y. Left/right are the subject's anatomical sides."""
    pts = {
        "pelvis_center": (0, 0, 0.953),
        "shoulder_center": (0, 0, 1.486),
        "head": (0, 0.016, 1.66),
    }
    for i, sign in enumerate((-1, 1)):
        pts.update(
            {
                5 + i: (sign * 0.19, 0, 1.486),
                7 + i: (sign * 0.354, 0.009, 1.226),
                9 + i: (sign * 0.492, 0.030, 1.005),
                11 + i: (sign * 0.117, 0, 0.953),
                13 + i: (sign * 0.146, 0.026, 0.514),
                15 + i: (sign * 0.155, 0, 0.089),
                17 + 3 * i: (sign * 0.148, 0.195, 0.029),
                18 + 3 * i: (sign * 0.233, 0.164, 0.031),
                19 + 3 * i: (sign * 0.154, -0.056, 0.042),
            }
        )
        base = 91 + 21 * i
        wrist = Vector(pts[9 + i])
        pts[base] = wrist + Vector((0.006 * sign, 0.002, -0.011))
        for finger, length in enumerate((0.113, 0.157, 0.17, 0.157, 0.133)):
            forward = (0.77, 0.32, 0.08, -0.16, -0.38)[finger]
            direction = Vector((0.51 * sign, forward, -0.86)).normalized()
            for j, t in enumerate((0.39, 0.66, 0.85, 1.0)):
                pts[base + 4 * finger + j + 1] = Vector(pts[base]) + direction * length * t
    add_face(pts, pts["head"])
    return {key: Vector(value) for key, value in pts.items()}


def material(name, rgb, metallic, roughness):
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    mat.diffuse_color = (*rgb, 1)
    node = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    node.inputs["Base Color"].default_value = (*rgb, 1)
    node.inputs["Metallic"].default_value = metallic
    node.inputs["Roughness"].default_value = roughness
    return mat


class Skeleton:
    def __init__(self, source=None):
        self.anatomy = source is not None
        self.points = anatomical_pose(source) if self.anatomy else rest_pose()
        self.catalog = [p for p in point_catalog(self.anatomy) if p["index"] is not None]
        self.ids = [p["id"] for p in self.catalog]
        assert set(self.points) == set(self.ids) | {"head", "pelvis_center", "shoulder_center"}
        if self.anatomy:
            for name in ("ASIS", "PSIS"):
                self.points[name.lower() + "_center"] = self.points["synthpose:l_" + name].lerp(
                    self.points["synthpose:r_" + name], 0.5
                )
        self.source = source
        self.vertices = []
        self.faces = []
        self.materials = []
        self.groups = {key: [] for key in self.ids}
        self.bindings = {}
        self.segments = {}
        self.parts = []
        for key, (parent, target) in hierarchy(self.ids).items():
            start = self.points[key]
            end = self.points[target] if target is not None else start + Vector((0, 0, 0.007))
            self.bindings["Joint." + str(key)] = {
                "from": key,
                "to": target,
                "kind": "joint",
                "parent": None if parent is None else "Joint." + str(parent),
                "start": list(start),
                "end": list(end),
            }

    def segment(self, name, a, b, *, owner=None, refs=(), fallback=None, rigid=False):
        """Bind a surface to measured frames, without adding any tracking bones.

        A reference pair sets the roll about a->b. Each optional fallback uses
        its own rest frame, so a change in reference does not rotate the bind pose.
        """
        if owner is None:
            owner = {"pelvis_center": 11, "shoulder_center": 5, "head": 0}.get(a, a)
        assert owner in self.groups and name not in self.segments
        poses = [(a, b, refs)] + ([fallback] if fallback else [])
        drivers = []
        for first, second, pairs in poses:
            drivers.append(
                {
                    "from": first,
                    "to": second,
                    "start": list(self.points[first]),
                    "end": list(self.points[second]),
                    "refs": [
                        {"pair": [u, v], "rest": list(self.points[v] - self.points[u])}
                        for u, v in pairs
                    ],
                }
            )
        self.segments[name] = {
            "name": name,
            "owner": owner,
            "drivers": drivers,
            "rigid": rigid,
            "index": len(self.segments) + 1,
        }
        return self.points[a], self.points[b]

    def assign(self, name, first):
        if name in self.segments:
            segment = self.segments[name]
            key, part = segment["owner"], segment["index"]
        else:
            key, part = name, 0
        self.groups[key].extend(range(first, len(self.vertices)))
        self.parts.extend([part] * (len(self.vertices) - first))

    def lathe(self, name, start, end, profile, material_id, steps=16):
        """Sweep a smoothly varying elliptical cross-section along a local bone."""
        axis = (end - start).normalized()
        up = Vector((0, 0, 1)) if abs(axis.z) < 0.9 else Vector((0, 1, 0))
        right = axis.cross(up).normalized()
        normal = right.cross(axis).normalized()
        first = len(self.vertices)
        for along, rx, ry, offset in profile:
            center = start.lerp(end, along) + normal * offset
            for j in range(steps):
                angle = math.tau * j / steps
                point = center + rx * math.cos(angle) * right + ry * math.sin(angle) * normal
                self.vertices.append(tuple(point))
        self.assign(name, first)
        begin = len(self.faces)
        for i in range(len(profile) - 1):
            for j in range(steps):
                u = first + i * steps + j
                v = first + i * steps + (j + 1) % steps
                self.faces.append((u, u + steps, v + steps, v))
        last = len(self.vertices) - steps
        self.faces.append(tuple(range(first, first + steps)))
        self.faces.append(tuple(reversed(range(last, last + steps))))
        self.materials.extend([material_id] * (len(self.faces) - begin))

    def link(self, name, a, b, r0, r1, rings=16):
        start, end = self.segment(name, a, b)
        profile = []
        for t, f in (
            (0, 0.62),
            (0.025, 0.9),
            (0.07, 1),
            (0.20, 1),
            (0.53, 0.97),
            (0.86, 0.97),
            (0.94, 1),
            (0.985, 0.88),
            (1, 0.64),
        ):
            radius = (r0 * (1 - t) + r1 * t) * f
            profile.append((t, radius, radius, 0))
        self.lathe(name, start, end, profile, 0, rings)

    def joint(self, key, radius, *, small=False, mat=1):
        center = self.points[key]
        axis = Vector((0, 0, radius))
        rings = 6 if small else 12
        profile = []
        for i in range(rings + 1):
            theta = math.pi * (i + 0.03) / (rings + 0.06)
            width = radius * math.sin(theta)
            profile.append(((1 - math.cos(theta)) / 2, width, width, 0))
        self.lathe(key, center - axis, center + axis, profile, mat, 10 if small else 20)

    def foot(self, side, ankle, heel, toe):
        name = "Foot." + side
        self.segment(name, heel, toe, refs=[(heel, ankle)])
        # The sole follows the heel-to-toe vector. Its arch sits beneath the ankle.
        profile = [
            (-0.09, 0.008, 0.008, 0.004),
            (-0.065, 0.026, 0.025, 0.009),
            (0, 0.038, 0.04, 0.014),
            (0.16, 0.041, 0.058, 0.026),
            (0.27, 0.042, 0.061, 0.028),
            (0.43, 0.041, 0.042, 0.016),
            (0.60, 0.045, 0.029, 0.003),
            (0.83, 0.049, 0.025, -0.001),
            (0.97, 0.041, 0.023, -0.004),
            (1.04, 0.026, 0.017, -0.006),
            (1.075, 0.006, 0.006, -0.008),
        ]
        self.lathe(name, self.points[heel], self.points[toe], profile, 2, 24)
        self.link("Talus." + side, ankle, heel, 0.025, 0.024)

    def build(self):
        for key in self.ids:
            if isinstance(key, str):
                self.joint(key, 0.009, small=True, mat=3)
            elif self.anatomy or key < 5 or 17 <= key < 91:
                radius = 0.003 if 23 <= key < 91 else 0.004 if key >= 91 else 0.008
                self.joint(key, radius, small=True, mat=2)
        if self.anatomy:
            from anatomy import build_anatomy

            build_anatomy(self, self.source)
            return
        self.link("Spine", "pelvis_center", "shoulder_center", 0.024, 0.019)
        self.link("Neck", "shoulder_center", "head", 0.033, 0.027)
        center, _ = self.segment(
            "Head",
            "head",
            0,
            refs=[(3, 4), (1, 2)],
            rigid=True,
            fallback=("head", "shoulder_center", [(3, 4), (1, 2), (5, 6)]),
        )
        self.lathe(
            "Head",
            center - Vector((0, 0, 0.128)),
            center + Vector((0, 0, 0.125)),
            [
                (0, 0.011, 0.016, 0.034),
                (0.045, 0.038, 0.04, 0.032),
                (0.13, 0.061, 0.064, 0.022),
                (0.24, 0.079, 0.081, 0.012),
                (0.40, 0.091, 0.097, 0.002),
                (0.59, 0.096, 0.103, -0.004),
                (0.72, 0.092, 0.098, -0.006),
                (0.82, 0.083, 0.089, -0.008),
                (0.90, 0.067, 0.071, -0.009),
                (0.965, 0.044, 0.046, -0.008),
                (0.99, 0.024, 0.025, -0.007),
                (1, 0.007, 0.007, -0.006),
            ],
            2,
            36,
        )
        for i, side in enumerate(("L", "R")):
            shoulder, elbow, wrist, hip, knee, ankle = [n + i for n in (5, 7, 9, 11, 13, 15)]
            toe, little, heel = [n + 3 * i for n in (17, 18, 19)]
            self.link("Clavicle." + side, "shoulder_center", shoulder, 0.029, 0.031)
            self.link("Pelvis." + side, "pelvis_center", hip, 0.042, 0.047)
            self.link("Trunk." + side, hip, shoulder, 0.032, 0.029)
            self.link("UpperArm." + side, shoulder, elbow, 0.034, 0.028)
            self.link("Forearm." + side, elbow, wrist, 0.030, 0.019)
            self.link("Thigh." + side, hip, knee, 0.051, 0.042)
            self.link("Shank." + side, knee, ankle, 0.042, 0.027)
            self.foot(side, ankle, heel, toe)
            self.link("Forefoot." + side, toe, little, 0.016, 0.012)
            for point, radius in zip(
                (shoulder, elbow, wrist, hip, knee, ankle),
                (0.048, 0.042, 0.032, 0.059, 0.056, 0.038),
            ):
                self.joint(point, radius)
            base = 91 + 21 * i
            self.link("Wrist." + side, wrist, base, 0.022, 0.018, rings=12)
            self.joint(base, 0.018, small=True)
            for finger, label in enumerate(("Thumb", "Index", "Middle", "Ring", "Little")):
                previous = base
                for j in range(4):
                    point = base + 4 * finger + j + 1
                    width = (0.009, 0.0075, 0.0065, 0.0055)[j]
                    name = f"{label}.{j + 1:02}.{side}"
                    self.link(name, previous, point, width, width * 0.86, rings=10)
                    self.joint(point, width * 1.25, small=True)
                    previous = point

    def realize(self):
        scene = bpy.context.scene
        title = "RTMW-L + SynthPose-B" if self.anatomy else "RTMW-L"
        armature = bpy.data.armatures.new(title)
        rig = bpy.data.objects.new(f"{title} · {len(self.ids)}", armature)
        armature.display_type = "STICK"
        scene.collection.objects.link(rig)
        rig.select_set(True)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for name, spec in self.bindings.items():
            bone = armature.edit_bones.new(name)
            bone.head = spec["start"]
            bone.tail = spec["end"]
        for name, spec in self.bindings.items():
            if spec["parent"]:
                armature.edit_bones[name].parent = armature.edit_bones[spec["parent"]]
        bpy.ops.object.mode_set(mode="OBJECT")
        for point in self.catalog:
            group = "SynthPose" if point["source"] == "SynthPose" else point["group"]
            coll = armature.collections.get(group) or armature.collections.new(group)
            bone = armature.bones["Joint." + str(point["id"])]
            bone["mc_id"] = point["id"]
            bone["label"] = point["label"]
            coll.assign(bone)
        mesh = bpy.data.meshes.new("MotionCapture surface")
        mesh.from_pydata(self.vertices, [], self.faces)
        if mesh.validate(verbose=True):
            raise ValueError("Invalid surface topology in source mesh")
        mesh.update()
        # Part 0 is the measured point itself. A positive part number indexes
        # a segment frame shared by all three corners of a surface triangle.
        attr = mesh.attributes.new("_MC_SEGMENT", "FLOAT", "POINT")
        attr.data.foreach_set("value", np.asarray(self.parts, dtype=np.float32))
        if self.anatomy:
            palette = (
                material("Ivory", (0.88, 0.815, 0.697), 0.06, 0.43),
                material("Articular bone", (0.655, 0.72, 0.82), 0.12, 0.37),
                material("RTMW-L", (0.023, 0.42, 0.74), 0.18, 0.3),
                material("SynthPose-B", (1, 0.31, 0.024), 0.16, 0.31),
            )
        else:
            palette = (
                material("Satin titanium", (0.40, 0.49, 0.65), 0.32, 0.39),
                material("Pearl ceramic", (0.82, 0.87, 0.98), 0.09, 0.28),
                material("Porcelain", (0.64, 0.71, 0.87), 0.15, 0.38),
            )
        for mat in palette:
            mesh.materials.append(mat)
        for face, index in zip(mesh.polygons, self.materials, strict=True):
            face.material_index = index
            face.use_smooth = True
        obj = bpy.data.objects.new("Articulated body", mesh)
        scene.collection.objects.link(obj)
        obj.parent = rig
        for key, indices in self.groups.items():
            assert indices
            obj.vertex_groups.new(name="Joint." + str(key)).add(indices, 1.0, "REPLACE")
        obj.modifiers.new("MotionCapture", "ARMATURE").object = rig
        obj["mc_bindings"] = json.dumps(self.bindings, separators=(",", ":"))
        obj["mc_segments"] = json.dumps(list(self.segments.values()), separators=(",", ":"))
        obj["mc_point_ids"] = json.dumps(self.ids, separators=(",", ":"))
        obj["mc_profile"] = title
        if self.anatomy:
            notice = ROOT / "motioncapture/viewer/MyoSim-LICENSE.txt"
            obj["mc_attribution"] = notice.read_text(encoding="utf-8")
        obj["mc_coordinates"] = "Blender metres, +Z up, facing +Y. glTF stores +Y up."
        index = bpy.data.texts.new("MotionCapture - point index.txt")
        index.write(f"{title} / {len(self.ids)} observation controls\n")
        index.write("Neutral display rig in metres. Segment frames are solved by the player.\n\n")
        for p in self.catalog:
            index.write(f"{p['index']:3}    Joint.{p['id']}    {p['label']}    {p['source']}\n")
        index.use_fake_user = True
        rig.select_set(False)
        rig.show_in_front = False
        # Open the editable file facing the body, with the rig and mesh intact.
        for area in bpy.context.screen.areas:
            if area.type == "VIEW_3D":
                view = area.spaces.active
                view.region_3d.view_location = (0, 0, 0.87)
                view.region_3d.view_rotation = Vector((0.1, -1, -0.06)).to_track_quat("-Z", "Y")
                view.region_3d.view_distance = 2.5
                view.region_3d.view_perspective = "ORTHO"
                view.shading.color_type = "MATERIAL"
                view.shading.show_cavity = True
                view.overlay.show_floor = False
                view.overlay.show_cursor = False
        return len(armature.bones), len(mesh.vertices)


def main():
    if not bpy.app.background:
        raise RuntimeError("Run in a separate background Blender process.")
    args = options()
    for path in (args.output, args.blend):
        path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    source = None
    if args.anatomy:
        from prepare_anatomy import REVISION

        with np.load(args.reference, allow_pickle=False) as data:
            assert data["revision"].item() == REVISION
            source = dict(data)
    model = Skeleton(source)
    model.build()
    bones, vertices = model.realize()
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(args.blend.resolve()), compress=True)
    status = bpy.ops.export_scene.gltf(
        filepath=str(args.output.resolve()),
        export_format="GLB",
        export_extras=True,
        export_attributes=True,
        export_yup=True,
        export_animations=False,
        export_skins=True,
        export_cameras=False,
        export_lights=False,
        export_normals=True,
        export_texcoords=False,
    )
    if "FINISHED" not in status:
        raise RuntimeError("glTF export failed")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(args.output.resolve()), disable_bone_shape=True)
    (rig,) = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    (body,) = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    assert set(rig.data.bones.keys()) == set(model.bindings)
    assert len(body.data.vertices) >= vertices and body.find_armature() == rig
    assert len(body.vertex_groups) == bones == len(model.ids)
    assert len(body.data.materials) == (4 if args.anatomy else 3)
    assert json.loads(body["mc_bindings"]) == model.bindings
    assert json.loads(body["mc_point_ids"]) == model.ids
    assert json.loads(body["mc_segments"]) == list(model.segments.values())
    assert "_MC_SEGMENT" in body.data.attributes
    print(
        f"Verified Blender GLB round trip: {bones} bones, {vertices} vertices, "
        f"{len(body.data.polygons)} triangles, {len(body.data.materials)} materials."
    )


if __name__ == "__main__":
    main()
