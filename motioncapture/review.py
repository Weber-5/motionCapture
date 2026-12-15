"""Package an offline, self-contained player for this capture. No video is embedded."""

import json
from pathlib import Path

import numpy as np

from .analysis import bend

UI = Path(__file__).parent / "viewer"
BENDS = [(11, 13, 15), (12, 14, 16), (5, 7, 9), (6, 8, 10)]


def _numbers(array, scale=1):
    values = np.rint(array * scale)
    return np.where(np.isfinite(values), values, -999999).astype(int).ravel().tolist()


def review_data(capture):
    geom = capture.geometry
    cams = capture.cameras
    # Omit the dense face contour. Retain head, hands, feet and optional anatomical markers.
    indices = [*range(23), *range(91, geom.xyz.shape[1])]
    angles = np.column_stack([bend(geom.xyz, triplet) for triplet in BENDS])
    count = geom.inliers[:, :, :23].sum(axis=0)
    for k, instant in enumerate(capture.time):
        yield {
            "t": round(float(instant - capture.time[0]), 6),
            "p": _numbers(geom.xyz[k, indices], 1000),
            "a": _numbers(angles[k], 10),
            "n": count[k].tolist(),
            "e": _numbers(geom.rms_px[k, :23], 10),
            "uv": [_numbers(view[k, :23, :2]) for view in capture.observations],
            "used": [geom.inliers[j, k, :23].astype(int).tolist() for j in range(len(cams))],
        }


def write_review(capture, output: Path, *, demo=False, fragment=False):
    meta = {
        "source": "Pose2Sim" if demo else "本地采集",
        "anatomy": capture.geometry.xyz.shape[1] > 133,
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
    script = (UI / "player.js").read_text(encoding="utf-8")
    with output.open("x", encoding="utf-8") as f:
        if not fragment:
            f.write(
                '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
                "connect-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'\">"
                "<title>Motion Capture</title><style>html{color-scheme:light dark}"
                "body{margin:0;padding:clamp(6px,3vw,48px);background:light-dark(#eff1f5,#101114)}"
                "#mc-player{max-width:1180px;margin:auto}</style></head><body>"
            )
        f.write(markup)
        f.write("<style>" + css + "</style>")
        f.write('<script id="mc-payload" type="application/json">')
        f.write(json.dumps(meta, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")[:-1])
        f.write(',"frames":[')
        for i, frame in enumerate(review_data(capture)):
            if i:
                f.write(",")
            json.dump(frame, f, separators=(",", ":"), allow_nan=False)
        f.write("]}</script>")
        f.write("<script>" + script + "</script>")
        if not fragment:
            f.write("</body></html>")
