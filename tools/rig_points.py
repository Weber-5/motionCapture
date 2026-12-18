"""Neutral control positions for the two Blender rigs. Values are in metres.

Each control starts at one observation. Surface pivots such as the centre of
the hips are calculated separately and never become additional armature bones.
"""

import math

from mathutils import Vector


def add_face(pts, center, scale=1.0):
    """Shared COCO IDs 0–4 and the 68-point face, in anatomical order."""
    c = Vector(center)
    pts["head"] = c

    def local(x, y, z):
        return c + Vector((x, y, z)) * (scale / 1000)

    pts[0] = local(0, 118, 0)
    for i, s in enumerate((-1, 1)):
        pts[1 + i] = local(s * 32, 97, 22)
        pts[3 + i] = local(s * 90, 0, 0)
    # First contour starts at the subject's right temple. Indices run across
    # the eyebrows, down the nose, around each eye and around the two lip loops.
    face = []
    for i in range(17):
        t = i * math.pi / 16
        face.append(local(83 * math.cos(t), 40 + 43 * math.sin(t), 15 - 111 * math.sin(t)))
    for s in (1, -1):
        for i in range(5):
            t = i if s > 0 else 4 - i
            face.append(local(s * (60 - 12 * t), 80 + 5 * t, 35 + 8 * math.sin(t * math.pi / 4)))
    face.extend(local(0, 103 + i * 5, 26 - i * 9) for i in range(4))
    for i in range(-2, 3):
        face.append(local(-i * 9, 112 - 5 * abs(i), -13 + 3 * abs(i)))
    for x, z, rx, rz, n in (
        (32, 22, 16, 6, 6),
        (-32, 22, 16, 6, 6),
        (0, -38, 29, 10, 12),
        (0, -38, 19, 4, 8),
    ):
        for i in range(n):
            t = math.tau * i / n
            dx = x + rx * math.cos(t)
            face.append(local(dx, 102 - dx**2 / 200, z + rz * math.sin(t)))
    assert len(face) == 68
    pts.update(enumerate(face, 23))


def marker(side, name):
    return "synthpose:" + side.lower() + ("" if name == "shoulder" else "_") + name


def anatomical_pose(source):
    """Landmarks placed on the neutral MyoSim surfaces for the bind pose only."""
    p = {}
    add_face(p, (0, -0.052, 1.568), 0.80)
    for i, (side, s) in enumerate((("L", -1), ("R", 1))):

        def joint(key, side=side):
            return Vector(source["joint_" + key + "_" + side.lower()])

        shoulder = p[5 + i] = joint("humerus")
        elbow = p[7 + i] = joint("ulna").lerp(joint("radius"), 0.5)
        wrist = p[9 + i] = joint("lunate") + Vector((0, 0.003, 0.004))
        p[11 + i] = joint("femur")
        knee = p[13 + i] = joint("tibia")
        ankle = p[15 + i] = joint("talus")
        p[17 + 3 * i] = Vector((s * 0.066, 0.194, 0.010))
        p[18 + 3 * i] = Vector((s * 0.134, 0.148, 0.011))
        p[19 + 3 * i] = Vector((s * 0.083, -0.062, 0.024))
        base = 91 + 21 * i
        p[base] = joint("lunate")
        p[base + 1] = joint("firstmc")
        p[base + 2] = joint("proximal_thumb")
        p[base + 3] = joint("distal_thumb")
        p[base + 4] = Vector((s * 0.163, 0.047, 0.769))
        for digit in range(2, 6):
            k = base + 4 * (digit - 1)
            p[k + 1] = joint(f"{digit}proxph")
            p[k + 2] = joint(f"midph{digit}")
            p[k + 3] = joint(f"distph{digit}")
            p[k + 4] = p[k + 3].lerp(p[k + 2], -0.68)
        markers = {
            "shoulder": shoulder + Vector((s * 0.002, 0.002, 0.034)),
            "lelbow": elbow + Vector((s * 0.038, 0, 0)),
            "melbow": elbow - Vector((s * 0.038, 0, 0)),
            "lwrist": wrist + Vector((s * 0.006, 0.027, 0)),
            "mwrist": wrist - Vector((s * 0.006, 0.027, 0)),
            "ASIS": (s * 0.120, 0.054, 0.957),
            "PSIS": (s * 0.042, -0.092, 0.965),
            "knee": knee + Vector((s * 0.047, 0, 0)),
            "mknee": knee - Vector((s * 0.047, 0, 0)),
            "ankle": ankle + Vector((s * 0.034, -0.006, -0.004)),
            "mankle": ankle + Vector((-s * 0.034, 0.006, 0.004)),
            "5meta": (s * 0.132, 0.101, 0.018),
            "toe": (s * 0.094, 0.128, 0.012),
            "big_toe": (s * 0.063, 0.192, 0.014),
            "calc": (s * 0.084, -0.066, 0.022),
        }
        p.update({marker(side, k): Vector(v) for k, v in markers.items()})
    midline = {
        "sternum": (0.064, 1.338),
        "C7": (-0.110, 1.451),
        "L2": (-0.087, 1.116),
        "T11": (-0.131, 1.202),
        "T6": (-0.143, 1.322),
    }
    p.update({"synthpose:" + k: Vector((0, y, z)) for k, (y, z) in midline.items()})
    for name, i in (("pelvis_center", 11), ("shoulder_center", 5)):
        p[name] = p[i].lerp(p[i + 1], 0.5)
    return p


def hierarchy(identifiers):
    """Measured controls only. No fake root, midpoint, or extra facial anchors."""
    parents = {0: 5, 1: 0, 2: 0, 3: 0, 4: 0, 12: 11}
    ends = {}
    parents.update({i: 0 for i in range(23, 91)})
    for i, side in enumerate(("L", "R")):
        shoulder, elbow, wrist, hip, knee, ankle = [k + i for k in (5, 7, 9, 11, 13, 15)]
        big, little, heel = [k + 3 * i for k in (17, 18, 19)]
        palm = 91 + 21 * i
        parents.update(
            {
                shoulder: hip,
                elbow: shoulder,
                wrist: elbow,
                knee: hip,
                ankle: knee,
                heel: ankle,
                big: heel,
                little: big,
                palm: wrist,
            }
        )
        ends.update(
            {
                shoulder: elbow,
                elbow: wrist,
                hip: knee,
                knee: ankle,
                ankle: heel,
                heel: big,
                big: little,
                wrist: palm,
                palm: palm + 9,
            }
        )
        for finger in range(5):
            for j in range(4):
                key = palm + 4 * finger + j + 1
                parents[key] = key - 1 if j else palm
                if j < 3:
                    ends[key] = key + 1
        for owner, names in (
            (shoulder, ("shoulder",)),
            (elbow, ("lelbow", "melbow")),
            (wrist, ("lwrist", "mwrist")),
            (hip, ("ASIS", "PSIS")),
            (knee, ("knee", "mknee")),
            (ankle, ("ankle", "mankle")),
            (heel, ("calc",)),
            (big, ("big_toe", "toe")),
            (little, ("5meta",)),
        ):
            parents.update({marker(side, name): owner for name in names})
    parents.update(
        {
            "synthpose:" + name: owner
            for name, owner in (("C7", 5), ("sternum", 5), ("L2", 11), ("T11", 11), ("T6", 5))
        }
    )
    return {key: (parents.get(key), ends.get(key)) for key in identifiers}
