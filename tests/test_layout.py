import json
import subprocess
import sys

import numpy as np


def test_usb_floor_plan_and_cable_order():
    result = subprocess.run(
        [sys.executable, "-m", "motioncapture", "plan"],
        check=True, capture_output=True, encoding="utf-8",
    )
    plan = json.loads(result.stdout)
    assert plan["model"] == "HBVCAM-NB2104F V33 FF 90°"
    assert plan["size"] == [1920, 1080] and plan["fps"] == 30
    slots = plan["cameras"]
    assert [s["name"] for s in slots] == ["cam01", "cam02", "cam03", "cam04"]
    np.testing.assert_allclose([s["center_m"] for s in slots], [
        [-1.721, 2.457, 1.20], [1.721, 2.457, 1.20], [-2.457, -1.721, 1.50], [2.457, -1.721, 1.50],
    ], atol=0.001)
    np.testing.assert_allclose([s["extension_needed_m"] for s in slots],
                               [4.013,4.013,9.228,9.228], atol=0.001)
    assert [s["extension_m"] for s in slots] == [5, 5, 10, 10]
    assert [s["sku"] for s in slots] == ["10319","10319","10321","10321"]
    # Planning output is not a measured rig.
    assert all("K" not in s and "R" not in s for s in slots)
