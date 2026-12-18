"""Map the 102 neutral MyoSim surfaces onto the observed 168-point rig."""

from rig_points import marker


def build_anatomy(rig, source):
    remaining = {key[2:] for key in source if key.startswith("v_")}

    def surface(name, meshes, a, b, *, mat=0, **binding):
        rig.segment(name, a, b, **binding)
        rig.segments[name]["surfaces"] = meshes
        for key in meshes:
            remaining.remove(key)
            first = len(rig.vertices)
            vertices = source["v_" + key]
            faces = source["f_" + key]
            rig.vertices.extend(vertices.tolist())
            rig.faces.extend((faces + first).tolist())
            rig.materials.extend([mat] * len(faces))
            rig.assign(name, first)

    c7, l2, t11, t6, sternum = [
        "synthpose:" + name for name in ("C7", "L2", "T11", "T6", "sternum")
    ]
    spine = ("pelvis_center", "shoulder_center", [(5, 6), (11, 12)])
    forward = [(t6, sternum), (5, 6), (11, 12)]
    pelvis = ["sacrum_geom_1_sacrum", "r_pelvis", "l_pelvis"]
    surface(
        "Pelvis",
        pelvis,
        11,
        12,
        refs=[("psis_center", "asis_center"), ("pelvis_center", "shoulder_center")],
    )

    # Partition the spine only where we have a landmark. No per-vertebra
    # flexion is inferred from the two intervening thoracic observations.
    def lumbar(i):
        return f"lumbar{i}_geom_1_lumbar{i}"

    def thorax(i):
        return f"torso_geom_{13 - i}_thoracic{i}_s"

    surface(
        "Lumbar.L5-L3",
        [lumbar(j) for j in (5, 4, 3)],
        "psis_center",
        l2,
        owner=11,
        refs=[(11, 12)],
        fallback=spine,
    )
    surface(
        "Spine.L2-T12", [lumbar(2), lumbar(1), thorax(12)], l2, t11, refs=forward, fallback=spine
    )
    surface(
        "Spine.T11-T7", [thorax(j) for j in range(11, 6, -1)], t11, t6, refs=forward, fallback=spine
    )
    surface(
        "Spine.T6-T1", [thorax(j) for j in range(6, 0, -1)], t6, c7, refs=forward, fallback=spine
    )
    surface(
        "Ribcage", ["torso_geom_13_ribcage_s"], t11, c7, owner=sternum, refs=forward, fallback=spine
    )
    surface(
        "Neck",
        ["hat_cervical"],
        c7,
        "head",
        refs=[(5, 6), (3, 4)],
        fallback=("shoulder_center", "head", [(5, 6)]),
    )
    surface(
        "Head",
        ["hat_skull", "hat_jaw"],
        "head",
        0,
        refs=[(3, 4), (1, 2)],
        rigid=True,
        fallback=("head", "shoulder_center", [(3, 4), (1, 2), (5, 6)]),
    )

    for i, side in enumerate(("L", "R")):
        suffix = "." + side
        lr = side.lower()

        def m(key, side=side):
            return marker(side, key)

        def arm(*names, lr=lr):
            return [key + "_" + lr for key in names]

        def leg(*names, lr=lr):
            return [lr + "_" + key for key in names]

        shoulder, elbow, wrist, hip, knee, ankle = [k + i for k in (5, 7, 9, 11, 13, 15)]
        big, little, heel = [k + 3 * i for k in (17, 18, 19)]
        wrist_axis = (m("mwrist"), m("lwrist"))
        elbow_axis = (m("melbow"), m("lelbow"))
        knee_axis = (m("mknee"), m("knee"))
        ankle_axis = (m("mankle"), m("ankle"))
        palm = 91 + 21 * i
        hand_axis = (palm + 17, palm + 5)
        surface(
            "Girdle" + suffix,
            arm("scapula", "clavicle"),
            shoulder,
            c7,
            owner=m("shoulder"),
            refs=[(t6, m("shoulder")), (t6, c7), (11, 5)],
            fallback=(shoulder, "shoulder_center", [(11, 5)]),
        )
        surface("Humerus" + suffix, arm("humerus"), shoulder, elbow, refs=[elbow_axis, (5, 6)])
        surface(
            "Forearm" + suffix,
            arm("radius", "ulna"),
            elbow,
            wrist,
            refs=[wrist_axis, elbow_axis, hand_axis],
        )
        surface(
            "Carpus" + suffix,
            arm(
                "lunate",
                "scaphoid",
                "pisiform",
                "triquetrum",
                "capitate",
                "trapezium",
                "trapezoid",
                "hamate",
            ),
            wrist,
            palm + 9,
            owner=palm,
            refs=[(palm, palm + 5), hand_axis, wrist_axis],
            fallback=(elbow, wrist, [wrist_axis, elbow_axis]),
            rigid=True,
            mat=1,
        )
        for finger, label in enumerate(("Thumb", "Index", "Middle", "Ring", "Little")):
            keys = [wrist] + [palm + 4 * finger + j for j in (1, 2, 3, 4)]
            parts = (
                ("1mc", "thumbprox", "thumbdist")
                if finger == 0
                else tuple(str(finger + 1) + s for s in ("mc", "proxph", "midph", "distph"))
            )
            # The thumb has only three bony segments. Its first observation
            # lies at the CMC joint. Keep the wrist as a separate hand root.
            for j, key in enumerate(parts, start=int(finger == 0)):
                surface(
                    f"{label}.{j + 1:02}" + suffix,
                    arm(key),
                    keys[j],
                    keys[j + 1],
                    refs=[hand_axis, wrist_axis],
                )
        surface("Femur" + suffix, leg("femur"), hip, knee, refs=[knee_axis, (11, 12)])
        surface(
            "Patella" + suffix,
            leg("patella"),
            knee,
            hip,
            refs=[knee_axis, (11, 12)],
            rigid=True,
            mat=1,
        )
        surface(
            "Shank" + suffix,
            leg("tibia", "fibula"),
            knee,
            ankle,
            refs=[ankle_axis, knee_axis, (11, 12)],
        )
        surface(
            "Talus" + suffix,
            leg("talus"),
            ankle,
            m("calc"),
            refs=[ankle_axis, (heel, big)],
            fallback=(ankle, heel, [(heel, big)]),
            rigid=True,
            mat=1,
        )
        shoe = (heel, big, [(heel, ankle), (big, little)])
        across = [(m("big_toe"), m("5meta")), (big, little), ankle_axis]
        surface(
            "Hindfoot" + suffix,
            leg("foot"),
            ankle,
            m("toe"),
            refs=[(m("calc"), ankle), *across],
            fallback=shoe,
        )
        surface(
            "Forefoot" + suffix,
            leg("bofoot"),
            m("toe"),
            m("big_toe"),
            refs=across,
            fallback=shoe,
            mat=1,
        )
    if remaining:
        raise ValueError(f"Unassigned anatomical surfaces: {remaining}")
