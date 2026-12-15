import csv
import json

import numpy as np
import pytest

from motioncapture.analysis import Capture, reconstruct
from motioncapture.geometry import Reconstruction
from motioncapture.landmarks import ANGLES, JOINTS, MIDPOINTS, point_catalog
from motioncapture.review import write_review
from motioncapture.simulation import virtual_camera
from motioncapture.video import Track


def poses():
    xyz = np.full((5, 133, 3), np.nan)
    for i, side in enumerate((-1, 1)):
        xyz[:, 5 + i] = [0.2 * side, 0, 1.5]
        xyz[:, 7 + i] = [0.2 * side, 0, 1.2]
        xyz[:, 9 + i] = [0.2 * side, 0, 0.9]
        xyz[:, 11 + i] = [0.2 * side, 0, 1.0]
        xyz[:, 13 + i] = [0.2 * side, 0, 0.55]
        xyz[:, 15 + i] = [0.2 * side, 0, 0.1]
        xyz[:, 91 + 21 * i] = [0.2 * side, 0, 0.87]
    xyz[:, 17] = [-0.2, 0.12, 0.05]
    xyz[1, 7] = [-0.5, 0, 1.5]
    xyz[1, 9] = [-0.8, 0, 1.5]
    xyz[2, 7] = [-0.2, 0, 1.8]
    xyz[2, 9] = [-0.2, 0, 2.1]
    xyz[1, 13] = [-0.2, 0.45, 1.0]
    xyz[1, 15] = [-0.2, 0.45, 0.55]
    xyz[3, 7] = np.nan
    xyz[4, 11] = np.nan
    return xyz


def test_independent_shoulder_and_hip_metrics_do_not_hide_present_points():
    xyz = poses()
    valid = np.isfinite(xyz).all(axis=2)
    geometry = Reconstruction(
        xyz, np.stack([valid, valid]), np.zeros_like(valid), np.zeros_like(valid)
    )
    cap = Capture(np.arange(len(xyz)) / 30, None, [], geometry, {})
    values = cap.angles
    assert list(values)[:4] == [n + "_bend_deg" for n in JOINTS]
    np.testing.assert_allclose(
        values["left_shoulder_angle_deg"], [0, 90, 180, np.nan, np.nan], equal_nan=True
    )
    np.testing.assert_allclose(values["right_shoulder_angle_deg"], np.zeros(5))
    np.testing.assert_allclose(values["left_knee_bend_deg"], [0, 90, 0, 0, np.nan], equal_nan=True)
    np.testing.assert_allclose(values["left_hip_angle_deg"], [0, 90, 0, 0, np.nan], equal_nan=True)
    np.testing.assert_allclose(values["right_hip_angle_deg"], np.zeros(5))
    assert np.isfinite(xyz[3, 5]).all() and np.isnan(cap.derived[4, 1]).all()
    xyz[0, 5] = xyz[0, 7]
    assert np.isnan(cap.angles["left_shoulder_angle_deg"][0])


@pytest.mark.parametrize("anatomy", [True, False])
def test_catalog_is_a_stable_bijection_and_midpoints_have_no_measured_quality(anatomy):
    catalog = point_catalog(anatomy)
    points = {item["id"]: item for item in catalog}
    assert len(points) == len(catalog) == 135 + 35 * anatomy
    assert all(points[i]["index"] == i for i in range(133))
    assert points[9]["label"] == "左腕" and points[91]["label"] == "左手根"
    assert points[112]["label"] == "右手根" and points[120]["label"] == "右手食指指尖"
    assert points[19]["label"] == "左足跟" and points[22]["label"] == "右足跟"
    assert points[5]["side"] == "left" and points[6]["side"] == "right"
    assert points["shoulder_center"]["aliases"] == ["颈根参考点"]
    for key, inputs in MIDPOINTS.items():
        assert points[key]["index"] is None and points[key]["inputs"] == list(inputs)
    assert {p["group"] for p in catalog} == {"头颈", "躯干", "上肢", "下肢", "手部", "足部"}
    assert {code for code, (i, _, _) in ANGLES.items() if i in (19, 91, 112, 120)} == set()
    if anatomy:
        assert points["synthpose:sternum"]["index"] == 133
        assert points["synthpose:C7"]["group"] == "躯干"


def test_full_export_crosswalk_includes_original_times_and_missing_angles(scratch):
    truth = poses()
    timestamps = 3 + np.arange(5) / 30
    cameras = [virtual_camera(i) for i in range(4)]
    tracks = []
    for i, c in enumerate(cameras):
        p = np.ones_like(truth)
        p[:, :, :2] = c.project(truth).reshape(5, 133, 2)
        tracks.append(Track(c, timestamps + i * 0.001, p))
    cap = reconstruct(tracks, [(1, i * 0.001) for i in range(4)])
    folder = scratch / "run"
    cap.save(folder)
    write_review(cap, folder / "review.html", simulated=True, trial="motion </script>")
    html = (folder / "review.html").read_text("utf-8")
    data = json.loads(
        html.split('<script id="mc-payload" type="application/json">')[1].split("</script>")[0]
    )
    assert "motion </script>" not in html
    assert data["source"] == "模拟采集" and data["time_origin_s"] == 3
    assert data["frames"][0]["t"] == 0 and data["frames"][0]["source_s"] == 3
    assert not (folder / "markers.csv").exists()
    assert data["catalog"] == json.loads((folder / "points.json").read_text("utf-8"))
    with (folder / "landmarks.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    with (folder / "angles.csv").open(encoding="utf-8") as f:
        angles = list(csv.DictReader(f))
    assert list(angles[0]) == ["time_s", *ANGLES]
    assert (
        len(rows) == 5 * 133
        and angles[3]["left_shoulder_angle_deg"] == ""
        and rows[3 * 133 + 5]["x_m"]
    )
    with np.load(folder / "capture.npz", allow_pickle=False) as z:
        np.testing.assert_allclose(z["source_time_s_2"], timestamps + 0.002)
        np.testing.assert_allclose(z["derived_xyz_m"], cap.derived, equal_nan=True)
        assert not z["derived_valid"][4, 1]
        for k, frame in enumerate(data["frames"]):
            for i in (5, 7, 9, 11, 13, 15, 17, 23, 91, 112, 120):
                field = "face" if 23 <= i < 91 else "p"
                index = data["point_ids"][field].index(i)
                xyz = frame[field][3 * index : 3 * index + 3]
                row = rows[133 * k + i]
                assert int(row["coco_wholebody_id"]) == i
                assert int(row["views"]) == frame["n"][i] == sum(z["inliers"][:, k, i])
                if z["valid"][k, i]:
                    np.testing.assert_allclose(np.array(xyz) / 1000, z["xyz_m"][k, i], atol=0.00051)
                    assert float(row["x_m"]) == pytest.approx(z["xyz_m"][k, i, 0])
                else:
                    assert xyz == [-999999] * 3 and not row["x_m"] and row["ray_angle_deg"] == ""
            for j, column in enumerate(data["angle_columns"]):
                angle = frame["a"][j]
                if angles[k][column]:
                    assert angle / 10 == pytest.approx(float(angles[k][column]), abs=0.051)
                else:
                    assert angle == -999999
    assert cap.coverage()["main_12"]["incomplete_frames"] == 2
