"""Package an offline, self-contained player for this capture. No video is embedded."""

import base64
import json
from pathlib import Path

import numpy as np

from .landmarks import ANGLES, MIDPOINTS, catalog

UI = Path(__file__).parent / "viewer"
SKELETON = UI / "skeleton.glb"
ANATOMICAL_SKELETON = UI / "skeleton-anatomy.glb"
SKELETONS = {133: SKELETON, 168: ANATOMICAL_SKELETON}
PAYLOAD_OPEN = '<script id="mc-payload" type="application/json">'
ANGLE_ORDER = [2, 3, 0, 1, 4, 5, 6, 7]  # Retain the original player knee/elbow order.


def _numbers(array, scale=1):
    values = np.asarray(array) * scale
    if scale == 1:
        return np.where(np.isfinite(values), np.rint(values), -999999).astype(int).ravel().tolist()
    return np.where(np.isfinite(values), values, -999999).round(10).ravel().tolist()


def player_script():
    return "\n".join(
        (UI / file).read_text(encoding="utf-8")
        for file in ("skeleton.js", "scene.js", "curve.js", "export.js", "player.js")
    )


def read_payload(path):
    """Serve only recorded JSON. Never execute scripts or markup from a result directory."""
    content = Path(path).read_bytes()
    start = content.find(PAYLOAD_OPEN.encode())
    if start < 0:
        raise ValueError("无法读取回放数据，请重新导出。")
    start += len(PAYLOAD_OPEN)
    end = content.find(b"</script>", start)
    if end < 0:
        raise ValueError("回放数据不完整")
    return content[start:end]


def review_data(capture):
    geom = capture.geometry
    cams = capture.cameras
    # Keep the compact body array compatible. The face and midpoints have their own IDs.
    indices = [*range(23), *range(91, geom.xyz.shape[1])]
    angles = np.column_stack(list(capture.angles.values()))[:, ANGLE_ORDER]
    count = geom.inliers.sum(axis=0)
    derived = capture.derived
    for k, instant in enumerate(capture.time):
        yield {
            "t": round(float(instant - capture.time[0]), 6),
            "source_s": float(instant),
            "p": _numbers(geom.xyz[k, indices], 1000),
            "face": _numbers(geom.xyz[k, 23:91], 1000),
            "d": _numbers(derived[k], 1000),
            "a": _numbers(angles[k], 10),
            "n": count[k].tolist(),
            "e": _numbers(geom.rms_px[k], 10),
            "ray": _numbers(geom.angle_deg[k], 10),
            "uv": [_numbers(view[k, :23, :2]) for view in capture.observations],
            "used": [geom.inliers[j, k].astype(int).tolist() for j in range(len(cams))],
        }


def write_review(
    capture,
    output: Path,
    *,
    demo=False,
    fragment=False,
    simulated=False,
    trial=None,
    timing_warning=None,
    check=None,
):
    count = capture.geometry.xyz.shape[1]
    if count not in SKELETONS:
        raise ValueError(f"没有适配 {count} 点的 Blender 骨架，请使用 133 或 168 点解析。")
    anatomy = count == 168
    mapping = catalog(anatomy)
    ids = [point["id"] for point in mapping["points"] if point["index"] is not None]
    meta = {
        "schema": 2,
        "catalog": mapping,
        "point_ids": {
            "p": ids[:23] + ids[91:],
            "face": ids[23:91],
            "d": list(MIDPOINTS),
            "quality": ids,
            "uv": ids[:23],
        },
        "angle_columns": [list(ANGLES)[i] for i in ANGLE_ORDER],
        "source": "Pose2Sim" if demo else "模拟采集" if simulated else "本地采集",
        "trial": trial,
        "reconstruction": capture.optimization.get("method"),
        "timing_warning": timing_warning,
        "time_origin_s": float(capture.time[0]),
        "anatomy": anatomy,
        "skeleton": SKELETONS[count].name,
        "cameras": [
            {
                "name": c.name,
                "size": list(map(int, c.size)),
                "center": c.center.round(5).tolist(),
                "dir": c.R[2].round(6).tolist(),
                "halfAngle": float(np.arctan(c.size[0] / (2 * c.K[0, 0]))),
            }
            for c in capture.cameras
        ],
    }
    markup = (UI / "player.html").read_text(encoding="utf-8")
    css = (UI / "player.css").read_text(encoding="utf-8")
    script = player_script()
    with output.open("x", encoding="utf-8") as f:
        if not fragment:
            f.write(
                '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
                "connect-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'\">"
                "<title>Motion Capture</title><style>html{color-scheme:light dark}"
                "body{margin:0}</style></head><body>"
            )
        f.write(markup)
        f.write("<style>" + css + "</style>")
        f.write('<script id="mc-glb" type="application/octet-stream">')
        f.write(base64.b64encode(SKELETONS[count].read_bytes()).decode("ascii"))
        f.write("</script>")
        f.write(PAYLOAD_OPEN)
        f.write(json.dumps(meta, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")[:-1])
        f.write(',"frames":[')
        for i, frame in enumerate(review_data(capture)):
            if check and i % 64 == 0:
                check()
            if i:
                f.write(",")
            f.write(json.dumps(frame, separators=(",", ":"), allow_nan=False))
        f.write("]}</script>")
        f.write("<script>" + script + "</script>")
        if not fragment:
            f.write("</body></html>")
