"""Compare reconstruction methods on the same aligned observations (no model inference).

From the repository root use python -m tools.check_reconstruction <result-folder>.
Only aggregate errors are printed. Recordings and camera identifiers stay local.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from motioncapture.analysis import METHODS, motion_quality, reconstruct
from motioncapture.geometry import Camera
from motioncapture.video import Track


def load_tracks(folder):
    """Reuse exactly the active exported calibration, time and 2-D inputs."""
    with np.load(Path(folder) / "capture.npz", allow_pickle=False) as data:
        times = data["time_s"]
        uv = data["observations_uv_score"][:, :, :23, :]
        if len(uv) < 3:
            raise ValueError("Leave-one-view-out evaluation requires three or more views")
        return [
            Track(
                Camera(
                    str(name),
                    data["camera_size_wh"][i],
                    data["K"][i],
                    data[f"distortion_{i}"],
                    data["R"][i],
                    data["t_m"][i],
                ),
                times,
                uv[i],
            )
            for i, name in enumerate(data["camera_names"])
        ]


def evaluate(tracks):
    """Refit the lengths and view weights in each fold, excluding the target entirely."""
    report = {}
    errors = {}
    for method in METHODS:

        def solve(active, method=method):
            return reconstruct(active, [(1.0, 0.0)] * len(active), method=method)

        complete = solve(tracks)
        error = np.full((len(tracks), len(complete.time), 12), np.nan)
        for i, tr in enumerate(tracks):
            fit = solve(tracks[:i] + tracks[i + 1 :])
            xyz = fit.geometry.xyz[:, 5:17]
            target = tr.points[:, 5:17]
            ok = (
                tr.camera.usable(target)
                & np.isfinite(xyz).all(2)
                & (xyz @ tr.camera.R[2] + tr.camera.t[2] > 1e-6)
            )
            if ok.any():
                diff = tr.camera.project(xyz[ok]) - target[ok, :2]
                error[i][ok] = np.linalg.norm(diff, axis=1)
        errors[method] = error
        report[method] = {
            "coverage": complete.coverage()["main_12"],
            "motion": motion_quality(complete.time, complete.geometry),
            "held_out_available": int(np.isfinite(error).sum()),
        }
    matched = np.isfinite(np.stack(list(errors.values()))).all(0)
    for method, err in errors.items():
        if matched.any():
            p50, p95 = np.percentile(err[matched], [50, 95])
            report[method].update(median_px=round(float(p50), 4), p95_px=round(float(p95), 4))
    return {"frames": len(tracks[0].time), "matched": int(matched.sum()), "methods": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    args = parser.parse_args()
    result = evaluate(load_tracks(args.result))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    if not result["matched"]:
        parser.error("No common held-out observations across reconstruction methods")


if __name__ == "__main__":
    main()
