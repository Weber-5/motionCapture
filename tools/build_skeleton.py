"""Build the neutral, articulated MotionCapture display skeleton in Blender.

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
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]


def options():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, default=ROOT / "motioncapture/viewer/skeleton.glb")
    p.add_argument("--blend", type=Path, default=ROOT / ".local/blender/MotionCapture.blend")
    return p.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])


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
    def __init__(self):
        self.points = rest_pose()
        self.vertices = []
        self.faces = []
        self.materials = []
        self.groups = {}
        self.bindings = {}

    def bone(self, name, a, b, parent=None, kind="link"):
        start = self.points[a]
        end = self.points[b] if b is not None else start + Vector((0, 0, 0.022))
        self.bindings[name] = {
            "from": a,
            "to": b,
            "kind": kind,
            "parent": parent,
            "start": [round(v, 7) for v in start],
            "end": [round(v, 7) for v in end],
        }
        self.groups[name] = []
        return start, end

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
        self.groups[name].extend(range(first, len(self.vertices)))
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

    def link(self, name, a, b, r0, r1, parent=None, kind="link", rings=16):
        start, end = self.bone(name, a, b, parent, kind)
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
        return name

    def joint(self, key, radius, parent, *, small=False):
        name = "Joint." + str(key)
        center, _ = self.bone(name, key, None, parent, "joint")
        axis = Vector((0, 0, radius))
        rings = 6 if small else 12
        profile = []
        for i in range(rings + 1):
            theta = math.pi * (i + 0.03) / (rings + 0.06)
            width = radius * math.sin(theta)
            profile.append(((1 - math.cos(theta)) / 2, width, width, 0))
        self.lathe(name, center - axis, center + axis, profile, 1, 10 if small else 20)

    def foot(self, side, ankle, heel, toe, parent):
        name = "Foot." + side
        self.bone(name, heel, toe, parent, "foot")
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
        self.link("Talus." + side, ankle, heel, 0.025, 0.024, parent)

    def build(self):
        trunk = self.link("Spine", "pelvis_center", "shoulder_center", 0.024, 0.019)
        neck = self.link("Neck", "shoulder_center", "head", 0.033, 0.027, trunk)
        self.joint("pelvis_center", 0.034, trunk)
        self.joint("shoulder_center", 0.031, trunk)
        center, _ = self.bone("Head", "head", None, neck, "head")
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
            clavicle = self.link(
                "Clavicle." + side, "shoulder_center", shoulder, 0.029, 0.031, trunk
            )
            pelvis = self.link("Pelvis." + side, "pelvis_center", hip, 0.042, 0.047, trunk)
            self.link("Trunk." + side, hip, shoulder, 0.032, 0.029, trunk)
            upper = self.link("UpperArm." + side, shoulder, elbow, 0.034, 0.028, clavicle)
            forearm = self.link("Forearm." + side, elbow, wrist, 0.030, 0.019, upper)
            thigh = self.link("Thigh." + side, hip, knee, 0.051, 0.042, pelvis)
            shank = self.link("Shank." + side, knee, ankle, 0.042, 0.027, thigh)
            self.foot(side, ankle, heel, toe, shank)
            self.link("Forefoot." + side, toe, little, 0.016, 0.012, "Foot." + side)
            for point, radius, parent in (
                (shoulder, 0.048, clavicle),
                (elbow, 0.042, upper),
                (wrist, 0.032, forearm),
                (hip, 0.059, pelvis),
                (knee, 0.056, thigh),
                (ankle, 0.038, shank),
            ):
                self.joint(point, radius, parent)
            base = 91 + 21 * i
            palm = self.link("Wrist." + side, wrist, base, 0.022, 0.018, forearm, rings=12)
            self.joint(base, 0.018, palm, small=True)
            for finger, label in enumerate(("Thumb", "Index", "Middle", "Ring", "Little")):
                previous, prior = base, palm
                for j in range(4):
                    point = base + 4 * finger + j + 1
                    width = (0.009, 0.0075, 0.0065, 0.0055)[j]
                    name = f"{label}.{j + 1:02}.{side}"
                    prior = self.link(name, previous, point, width, width * 0.86, prior, rings=10)
                    self.joint(point, width * 1.25, prior, small=True)
                    previous = point

    def realize(self):
        scene = bpy.context.scene
        armature = bpy.data.armatures.new("MotionCapture")
        rig = bpy.data.objects.new("MotionCapture Skeleton", armature)
        scene.collection.objects.link(rig)
        rig.select_set(True)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for name, spec in self.bindings.items():
            bone = armature.edit_bones.new(name)
            bone.head = spec["start"]
            bone.tail = spec["end"]
            if spec["parent"]:
                bone.parent = armature.edit_bones[spec["parent"]]
        bpy.ops.object.mode_set(mode="OBJECT")
        mesh = bpy.data.meshes.new("MotionCapture surface")
        mesh.from_pydata(self.vertices, [], self.faces)
        mesh.validate(verbose=True)
        mesh.update()
        for mat in (
            material("Satin titanium", (0.40, 0.49, 0.65), 0.32, 0.39),
            material("Pearl ceramic", (0.82, 0.87, 0.98), 0.09, 0.28),
            material("Porcelain", (0.64, 0.71, 0.87), 0.15, 0.38),
        ):
            mesh.materials.append(mat)
        for face, index in zip(mesh.polygons, self.materials, strict=True):
            face.material_index = index
            face.use_smooth = True
        obj = bpy.data.objects.new("Articulated body", mesh)
        scene.collection.objects.link(obj)
        obj.parent = rig
        for name, indices in self.groups.items():
            obj.vertex_groups.new(name=name).add(indices, 1.0, "REPLACE")
        obj.modifiers.new("MotionCapture", "ARMATURE").object = rig
        obj["mc_bindings"] = json.dumps(self.bindings, separators=(",", ":"))
        obj["mc_coordinates"] = "Blender metres, +Z up, facing +Y. glTF stores +Y up."
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        rig.show_in_front = False
        return len(armature.bones), len(mesh.vertices)


def main():
    if not bpy.app.background:
        raise RuntimeError("Run in a separate background Blender process.")
    args = options()
    for path in (args.output, args.blend):
        path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    model = Skeleton()
    model.build()
    bones, vertices = model.realize()
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(args.blend.resolve()), compress=True)
    status = bpy.ops.export_scene.gltf(
        filepath=str(args.output.resolve()),
        export_format="GLB",
        export_extras=True,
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
    assert len(body.vertex_groups) == bones and len(body.data.materials) == 3
    assert json.loads(body["mc_bindings"]) == model.bindings
    print(
        f"Verified Blender GLB round trip: {bones} bones, {vertices} vertices, "
        f"{len(body.data.polygons)} triangles, {len(body.data.materials)} materials."
    )


if __name__ == "__main__":
    main()
