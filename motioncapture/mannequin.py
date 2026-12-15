"""Projected, clothed virtual subject for testing the real image-to-pose pipeline.

The pose solver receives JPEG pixels only. These drawing coordinates are never
observations, calibrated camera parameters or labels for reconstruction.
"""

import math

import cv2
import numpy as np

from .layout import SIZE


def phase(seconds):
    """A finite repeating set of poses keeps the virtual UVC workload bounded."""
    if seconds < 3:
        return "standing", 0
    if seconds < 3.75:
        return "spread", int((seconds - 3) * 30)
    if seconds < 6:
        return "spread", 23
    if seconds < 15:
        return "squat", int((seconds - 6) * 30) % 90
    return "step", int((seconds - 15) * 30) % 60


def _pose(scene, frame):
    squat = (1 - math.cos(math.tau * frame / 90)) * 0.5 if scene == "squat" else 0
    wave = math.sin(math.tau * frame / 60) if scene == "step" else 0
    spread = frame / 23 if scene == "spread" else (1 - squat) if scene == "squat" else 0
    shin = math.radians(29) * squat
    thigh = math.radians(64) * squat
    lean = math.radians(28) * squat
    pelvis = np.array(
        [
            0.025 * wave,
            0.435 * (math.sin(shin) - math.sin(thigh)),
            0.092 + 0.435 * (math.cos(shin) + math.cos(thigh)),
        ]
    )
    torso = np.array([0, math.sin(lean), math.cos(lean)])
    neck = pelvis + 0.55 * torso
    head = neck + [0, 0.025, 0.146]
    sides = []
    for side in (-1, 1):
        hip = pelvis + [side * 0.105, 0, 0]
        knee = hip + [side * 0.047, 0.435 * math.sin(thigh), -0.435 * math.cos(thigh)]
        ankle = np.array([0.17 * side, 0, 0.092])
        step = max(0, side * wave)
        if step:
            knee = hip + [
                side * 0.047,
                0.435 * math.sin(0.84 * step),
                -0.435 * math.cos(0.84 * step),
            ]
            ankle = knee + [
                side * 0.018,
                -0.435 * math.sin(0.48 * step),
                -0.435 * math.cos(0.48 * step),
            ]
        toe = ankle + [side * 0.024, 0.17, -0.04]
        shoulder = neck + [side * 0.202, 0, -0.032]
        abduction = math.radians(6 + 32 * spread)
        forward = math.radians(88) * squat - 0.39 * wave * side

        def arm(angle, side=side, abduction=abduction):
            return np.array(
                [
                    side * math.sin(abduction),
                    math.cos(abduction) * math.sin(angle),
                    -math.cos(abduction) * math.cos(angle),
                ]
            )

        elbow = shoulder + 0.304 * arm(forward - 0.04)
        wrist = elbow + 0.257 * arm(forward + 0.07)
        hand = wrist + 0.09 * arm(forward + 0.07)
        sides.append((hip, knee, ankle, toe, shoulder, elbow, wrist, hand))
    return pelvis, neck, head, sides


def backdrop(camera):
    w, h = SIZE
    room = np.empty((h, w, 3), np.uint8)
    ramp = np.linspace(212, 166, h).astype(np.uint8)
    room[:] = ramp[:, None, None]
    edge = round(camera.project([[0, 0, 0]])[0, 1]) - 215
    room[edge:, :, :] = np.linspace(148, 194, h - edge, dtype=np.uint8)[:, None, None]
    cv2.line(room, (0, edge), (w, edge), (125, 126, 125), 6)
    for i in range(-4, 5):
        cv2.line(room, (960 + 240 * i, edge), (960 + 580 * i, h), (163, 163, 163), 2)
    for i in (40, 112, 230):
        cv2.line(room, (0, edge + i), (w, edge + i), (164, 164, 164), 2)
    anchor = tuple(np.int32(camera.project([[0, 0, 0]])[0]))
    for r in range(10):
        c = 154 - 4 * r
        cv2.ellipse(room, anchor, (182 - r * 10, 36 - r * 2), 0, 0, 360, (c, c, c), -1, cv2.LINE_AA)
    return room


def render(camera, background, pose):
    """Depth-ordered tapered limbs, clothing, face and shoes in each calibrated view."""
    pelvis, neck, head, sides = _pose(*pose)
    front = camera.center[1] > 0
    if camera.center[0] < 0:
        sides.reverse()
    image = background.copy()
    scale = camera.K[0, 0] / (camera.R[2] @ pelvis + camera.t[2])
    skin = (126, 164, 201)
    shirt = (139, 96, 48)
    pants = (60, 50, 46)
    shoe = (237, 236, 231)
    hair = (37, 36, 43)

    def xy(p):
        return tuple(np.rint(camera.project([p])[0]).astype(int).tolist())

    def radius(m):
        return max(1, round(scale * m))

    def oval(c, a, b, color, angle=0):
        cv2.ellipse(image, xy(c), (radius(a), radius(b)), angle, 0, 360, color, -1, cv2.LINE_AA)

    def piece(a, b, r1, r2, color):
        start, end = xy(a), xy(b)
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = max(0.001, math.hypot(dx, dy))
        # Light falls across the visible width of the projected body segment.
        for f, shift, light in (
            (1, 0, 0.71),
            (0.87, -0.06, 0.87),
            (0.7, -0.12, 1),
            (0.42, -0.2, 1.055),
        ):
            shade = tuple(min(255, round(ch * light)) for ch in color)

            def offset(p, r, s):
                return (
                    round(p[0] - dy / length * scale * r * s),
                    round(p[1] + dx / length * scale * r * s),
                )

            poly = np.array(
                [
                    offset(start, r1, shift + f),
                    offset(end, r2, shift + f),
                    offset(end, r2, shift - f),
                    offset(start, r1, shift - f),
                ],
                np.int32,
            )
            cv2.fillConvexPoly(image, poly, shade, cv2.LINE_AA)
            for point, r in ((start, r1), (end, r2)):
                cv2.circle(image, offset(point, r, shift), radius(f * r), shade, -1, cv2.LINE_AA)

    def leg(side):
        hip, knee, ankle, toe = side[:4]
        heel = ankle + [0, -0.045, -0.045]
        piece(heel, toe, 0.054, 0.044, shoe)
        piece(heel - [0, 0, 0.034], toe - [0, 0, 0.023], 0.018, 0.018, (95, 92, 88))
        piece(ankle, ankle + [0, 0, 0.055], 0.043, 0.048, shoe)
        piece(ankle + [0, 0, 0.048], knee, 0.047, 0.064, pants)
        piece(knee, hip, 0.067, 0.095, pants)
        piece(hip, hip * 0.40 + knee * 0.60, 0.101, 0.084, (80, 66, 57))

    def arm(side):
        shoulder, elbow, wrist, hand = side[4:]
        piece(wrist, hand, 0.031, 0.039, skin)
        piece(elbow, wrist, 0.049, 0.031, skin)
        piece(shoulder, elbow, 0.068, 0.05, skin)
        piece(shoulder, 0.46 * shoulder + 0.54 * elbow, 0.077, 0.065, shirt)
        oval(hand, 0.033, 0.051, skin)

    arm(sides[0])
    leg(sides[0])
    leg(sides[1])
    # Torso surface runs between hip and shoulder widths, with a collar above it.
    piece(pelvis, neck - [0, 0, 0.116], 0.172, 0.197, shirt)
    piece(sides[0][4], sides[1][4], 0.071, 0.071, shirt)
    piece(neck - [0, 0, 0.008], head - [0, 0, 0.07], 0.063, 0.06, skin)
    arm(sides[1])
    oval(head, 0.096, 0.132, skin if front else hair)
    oval(head + [0, -0.022, 0.052], 0.102, 0.094, hair)
    if front:
        for s in (-1, 1):
            oval(head + [0.039 * s, 0.089, 0.002], 0.011, 0.006, hair)
        oval(head + [0, 0.104, -0.049], 0.023, 0.005, (70, 78, 128))
        oval(head + [0, 0.109, -0.022], 0.013, 0.016, (108, 143, 179))
    else:
        oval(head + [0, -0.029, -0.029], 0.091, 0.079, hair)
    oval(head + [0.094 * math.copysign(1, camera.center[0]), 0, -0.009], 0.022, 0.033, skin)
    return image
