"""Installation dimensions for the four USB modules. Never used as measured extrinsics."""

import math

MODEL = "HBVCAM-NB2104F V33 FF 90°"
SIZE = (1920, 1080)
FPS = 30
NAMES = ("cam01", "cam02", "cam03", "cam04")
POSITIONS = dict(zip(NAMES, ("01 左前", "02 右前", "03 左后", "04 右后")))
AZIMUTHS = (-35, 35, -125, 125)
HEIGHTS = (1.20, 1.20, 1.50, 1.50)
AIM = (0.0, 0.0, 1.05)
RADIUS = 3.0
PC = (0.0, 2.70, 0.75)
ROOM = (6.0, 6.0)
LEAD = 0.40
SLACK = 0.50
# USB 2.0 Type-A extension, one cable per camera. US121 has an active repeater.
CABLES = ((3, "10317"), (5, "10319"), (10, "10321"), (15, "10323"))


def plan():
    """Room centre = A1 centre. Positive Y is forward, positive X points right on the board."""
    slots = []
    for name, azimuth, z in zip(NAMES, AZIMUTHS, HEIGHTS):
        a = math.radians(azimuth)
        x, y = RADIUS * math.sin(a), RADIUS * math.cos(a)
        # Down the desk, along the front, then along the side and up the stand.
        perimeter = abs(PC[0] - x) + abs(PC[1] - y)
        run = PC[2] + perimeter + z + SLACK - LEAD
        length, sku = next((m, sku) for m, sku in CABLES if m >= run)
        slots.append(
            {
                "name": name,
                "label": POSITIONS[name],
                "center_m": [round(x, 5), round(y, 5), z],
                "azimuth_deg": azimuth,
                "tilt_down_deg": round(math.degrees(math.atan2(z - AIM[2], RADIUS)), 2),
                "floor_path_m": [[PC[0], PC[1]], [round(x, 5), PC[1]], [round(x, 5), round(y, 5)]],
                "extension_needed_m": round(run, 4),
                "extension_m": length,
                "sku": sku,
            }
        )
    return {
        "kind": "installation",
        "model": MODEL,
        "sensor": "OV2720",
        "format": "MJPEG",
        "size": SIZE,
        "fps": FPS,
        "audio": False,
        "room_m": ROOM,
        "computer_m": PC,
        "aim_m": AIM,
        "radius_m": RADIUS,
        "lead_m": LEAD,
        "slack_m": SLACK,
        "cameras": slots,
    }
