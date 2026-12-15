"""Explicit, offline USB simulator. Generated intrinsics never substitute for calibration."""

import time

import cv2
import numpy as np

from .calibration import BOARD
from .devices import STANDARD_MODE, VIRTUAL, validate_setting
from .geometry import Camera
from .layout import AIM, FPS, SIZE, plan
from .mannequin import backdrop, phase, render

DEVICES = VIRTUAL
PERIOD = 1.0 / FPS
LED_PIXELS = ((315, 240), (1610, 250), (380, 325), (1540, 320))
TARGET = BOARD.generateImage((1440, 1080))
SOURCE = np.float32([[0, 0], [1440, 0], [1440, 1080], [0, 1080]])
CORNERS = np.array([[-0.18, -0.135, 0], [0.18, -0.135, 0], [0.18, 0.135, 0], [-0.18, 0.135, 0]])


def virtual_camera(index):
    slot = plan()["cameras"][index]
    center = np.array(slot["center_m"])
    front = AIM - center
    front /= np.linalg.norm(front)
    right = np.cross(front, [0, 0, 1])
    right /= np.linalg.norm(right)
    r = np.stack((right, np.cross(front, right), front))
    f = 1140 + index * 12
    k = [[f, 0, 960], [0, f, 540], [0, 0, 1]]
    return Camera(slot["name"], SIZE, k, np.zeros(5), r, -r @ center)


def lens_frame(camera, pose):
    # A repeatable, tilted sweep across the sensor, independent of the floor extrinsics.
    i = pose % 32
    rng = np.random.default_rng(294 + i)
    rot = rng.uniform([-0.57, -0.55, -0.30], [0.57, 0.55, 0.30])
    r = cv2.Rodrigues(rot)[0]
    depth = rng.uniform(0.79, 1.06)
    x, y = [-0.49, 0.15, 0.50, -0.16][i % 4], [-0.22, 0.20, -0.06, 0.04][(i // 4 + i) % 4]
    t = np.array([x * depth, y * depth, depth])
    uv = cv2.projectPoints(CORNERS, r, t, camera.K, camera.distortion)[0]
    return board_frame(uv.reshape(-1, 2))


def board_frame(pixels):
    warp = cv2.getPerspectiveTransform(SOURCE, np.float32(pixels))
    gray = cv2.warpPerspective(TARGET, warp, SIZE, borderValue=220)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


class SimulatedCamera:
    warning = ""
    mode = STANDARD_MODE
    revision = 0

    def __init__(self, device):
        self.native = [STANDARD_MODE]
        self.index = DEVICES.index(device)
        self.camera = virtual_camera(self.index)
        self.controls = {
            name: {
                "min": a,
                "max": b,
                "step": s,
                "value": v,
                "auto": auto,
                "can_auto": auto,
                "can_manual": True,
            }
            for name, a, b, s, v, auto in [
                ("exposure", -12, -2, 1, -8, True),
                ("gain", 0, 255, 1, 42, False),
                ("white_balance", 2800, 6500, 100, 4500, True),
            ]
        }
        self.origin = time.perf_counter()
        self.start_time = self.origin
        self.number = 0
        self.floor = board_frame(self.camera.project(CORNERS * [2, -2, 2]))
        self.stage = "floor"
        self.pulse = -1.0
        self.first_pulse = None
        self.background = backdrop(self.camera)
        self.packets = {}

    def set(self, name, value):
        validate_setting(self.controls, name, value)
        self.controls[name]["auto"] = value == "auto"
        if value != "auto":
            self.controls[name]["value"] = value
        self.revision += 1

    def send(self, command):
        self.revision += 1

    def read(self):
        instant = self.origin + self.number * PERIOD
        time.sleep(max(0, instant - time.perf_counter()))
        stage = self.stage
        pose = int(max(0, instant - self.start_time) * 2) % 32 if stage == "intrinsics" else None
        lit = stage == "motion" and 0 <= instant - self.pulse < 0.30
        if stage == "motion":
            pose = phase(instant - (self.first_pulse or instant))
        key = (stage, pose, lit)
        if key not in self.packets:
            if stage == "motion":
                image = render(self.camera, self.background, pose)
                center = LED_PIXELS[self.index]
                cv2.circle(image, center, 26, (38, 45, 55), -1)
                cv2.circle(image, center, 15, (255, 255, 255) if lit else (15, 20, 30), -1)
            else:
                image = self.floor if pose is None else lens_frame(self.camera, pose)
            self.packets[key] = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])[
                1
            ].tobytes()
        self.number += 1
        return round((instant - self.origin) * 1e9), round(instant * 1e9), self.packets[key]

    def close(self):
        pass
