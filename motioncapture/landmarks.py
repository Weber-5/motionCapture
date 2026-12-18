"""One anatomical ID catalogue and unsigned geometry for export and playback."""

import numpy as np

from .markers import NAMES

# Ordered as in COCO-WholeBody / MMPose. Sides always belong to the subject.
BODY = (
    "鼻",
    "左眼",
    "右眼",
    "左耳",
    "右耳",
    "左肩",
    "右肩",
    "左肘",
    "右肘",
    "左腕",
    "右腕",
    "左髋",
    "右髋",
    "左膝",
    "右膝",
    "左踝",
    "右踝",
    "左大脚趾",
    "左小脚趾",
    "左足跟",
    "右大脚趾",
    "右小脚趾",
    "右足跟",
)
GROUPS = ("头颈", "躯干", "上肢", "下肢", "手部", "足部")
MIDPOINTS = {"shoulder_center": (5, 6), "pelvis_center": (11, 12)}
# The stable machine IDs are kept separately from these searchable UI labels.
MARKER_LABELS = {
    "shoulder": "肩标志点",
    "lelbow": "肘外侧",
    "melbow": "肘内侧",
    "lwrist": "腕外侧",
    "mwrist": "腕内侧",
    "ASIS": "髂前上棘",
    "PSIS": "髂后上棘",
    "knee": "膝外侧",
    "mknee": "膝内侧",
    "ankle": "外踝",
    "mankle": "内踝",
    "5meta": "第五跖骨",
    "toe": "足趾标志点",
    "big_toe": "大脚趾标志点",
    "calc": "跟骨标志点",
}
JOINTS = {
    "left_elbow": (5, 7, 9),
    "right_elbow": (6, 8, 10),
    "left_knee": (11, 13, 15),
    "right_knee": (12, 14, 16),
}
# Preserve the legacy CSV column order. Each pair is a directed segment.
ANGLES = {
    **{name + "_bend_deg": (b, (a, b), (b, c)) for name, (a, b, c) in JOINTS.items()},
    "left_shoulder_angle_deg": (5, (5, 11), (5, 7)),
    "right_shoulder_angle_deg": (6, (6, 12), (6, 8)),
    "left_hip_angle_deg": (11, (5, 11), (11, 13)),
    "right_hip_angle_deg": (12, (6, 12), (12, 14)),
}
ANGLE_NAMES = (
    "左肘弯曲角",
    "右肘弯曲角",
    "左膝弯曲角",
    "右膝弯曲角",
    "左肩夹角",
    "右肩夹角",
    "左髋 · 躯干与大腿夹角",
    "右髋 · 躯干与大腿夹角",
)


def geometry_angle(xyz, u, v):
    """Angle of two directed segments in degrees. Degenerate or missing vectors stay NaN."""
    first = xyz[:, u[1]] - xyz[:, u[0]]
    second = xyz[:, v[1]] - xyz[:, v[0]]
    valid = (np.linalg.norm(first, axis=1) >= 1e-6) & (np.linalg.norm(second, axis=1) >= 1e-6)
    cross = np.linalg.norm(np.cross(first, second), axis=1)
    result = np.degrees(np.arctan2(cross, (first * second).sum(axis=1)))
    return np.where(valid & np.isfinite(result), result, np.nan)


def derived_points(xyz):
    # A midpoint has no independent inlier observations or reprojection measurement.
    mid = np.stack([(xyz[:, a] + xyz[:, b]) / 2 for a, b in MIDPOINTS.values()], axis=1)
    mid[~np.isfinite(mid).all(axis=-1)] = np.nan
    return mid


def angle_catalog():
    return [
        {"column": name, "id": point, "label": label, "vectors": [list(u), list(v)], "unit": "deg"}
        for label, (name, (point, u, v)) in zip(ANGLE_NAMES, ANGLES.items())
    ]


def point_catalog(anatomy=False):
    points = []

    def add(label, group, *, detail=False, source="COCO-WholeBody", side=None, **other):
        index = len(points)
        points.append(
            {
                "id": index,
                "index": index,
                "label": label,
                "group": group,
                "side": side
                or (
                    "left"
                    if label.startswith("左")
                    else "right"
                    if label.startswith("右")
                    else "center"
                ),
                "source": source,
                "detail": detail,
                **other,
            }
        )

    for i, label in enumerate(BODY):
        group = "头颈" if i < 5 else "上肢" if i < 11 else "下肢" if i < 17 else "足部"
        add(label, group)
    right = {*range(8), *range(17, 22), 31, 32, *range(36, 42), 48, 49, 50, 58, 59, 60, 61, 67}
    center = {8, 27, 28, 29, 30, 33, 51, 57, 62, 66}
    for i in range(68):
        side = "center" if i in center else "right" if i in right else "left"
        prefix = {"left": "左", "right": "右", "center": ""}[side]
        add(f"{prefix}面部点 {i:02d}", "头颈", detail=True, side=side, aliases=[f"face-{i}"])
    for side in ("左", "右"):
        add(side + "手根", "手部", aliases=[side + "手腕根"])
        for finger in ("拇指", "食指", "中指", "无名指", "小指"):
            for joint in ("第 1 点", "第 2 点", "第 3 点", "指尖"):
                add(
                    side + "手" + finger + joint,
                    "手部",
                    detail=True,
                    aliases=[side + finger + joint],
                )
    if anatomy:
        for marker in NAMES:
            label = {
                "sternum": "胸骨",
                "C7": "颈椎 C7",
                "T6": "胸椎 T6",
                "T11": "胸椎 T11",
                "L2": "腰椎 L2",
            }.get(marker)
            side = (
                "left"
                if marker.startswith("l")
                else "right"
                if marker.startswith("r")
                else "center"
            )
            group = (
                "躯干"
                if label or "SIS" in marker
                else "上肢"
                if any(s in marker for s in ("elbow", "wrist", "shoulder"))
                else "足部"
                if any(s in marker for s in ("meta", "toe", "calc"))
                else "下肢"
            )
            prefix = "左" if side == "left" else "右"
            add(
                label or prefix + MARKER_LABELS[marker[1:].lstrip("_")],
                group,
                id="synthpose:" + marker,
                source="SynthPose",
                side=side,
                detail=not label,
                aliases=[marker],
            )
    for key, (a, b) in MIDPOINTS.items():
        shoulder = key == "shoulder_center"
        add(
            "肩带中心" if shoulder else "骨盆中心",
            "躯干",
            id=key,
            index=None,
            aliases=["颈根参考点"] if shoulder else [],
            source="derived",
            inputs=[a, b],
            rule=f"({BODY[a]} + {BODY[b]}) / 2",
        )
    return points


def catalog(anatomy=False):
    return {
        "groups": list(GROUPS),
        "points": point_catalog(anatomy),
        "angles": angle_catalog(),
        "angle_definition": "atan2(norm(cross(u,v)),dot(u,v)) in degrees; unsigned 3D geometry",
        "units": {"time": "s", "position": "m", "angle": "deg", "reprojection_rms": "px"},
    }
