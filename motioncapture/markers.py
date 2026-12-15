"""Optional SynthPose anatomical landmarks, separate from the RTMW landmark set."""

import numpy as np

# Order per stanfordmimi/synthpose-vitpose-base-hf config, excluding shared COCO IDs 0:17.
NAMES = (
    "sternum",
    "rshoulder",
    "lshoulder",
    "r_lelbow",
    "l_lelbow",
    "r_melbow",
    "l_melbow",
    "r_lwrist",
    "l_lwrist",
    "r_mwrist",
    "l_mwrist",
    "r_ASIS",
    "l_ASIS",
    "r_PSIS",
    "l_PSIS",
    "r_knee",
    "l_knee",
    "r_mknee",
    "l_mknee",
    "r_ankle",
    "l_ankle",
    "r_mankle",
    "l_mankle",
    "r_5meta",
    "l_5meta",
    "r_toe",
    "l_toe",
    "r_big_toe",
    "l_big_toe",
    "l_calc",
    "r_calc",
    "C7",
    "L2",
    "T11",
    "T6",
)


def decode_markers(heatmaps, origins, spans):
    """Decode the 35 additional heatmaps and invert endpoint-aligned (UDP) crops."""
    n, count, height, width = heatmaps.shape
    if count != 52:
        raise ValueError("Expected SynthPose's 52 heatmaps")
    maps = heatmaps[:, 17:].reshape(-1, height, width)
    index = np.arange(len(maps))
    y, x = np.unravel_index(maps.reshape(len(maps), -1).argmax(axis=-1), (height, width))
    peak = maps[index, y, x]

    def offset(a, b, c):
        # Fit a local quadratic to log intensity along each heatmap axis.
        aa, bb, cc = np.log(np.maximum([a, b, c], 1e-8))
        return ((cc - aa) / np.maximum(2 * (2 * bb - aa - cc), 1e-6)).clip(-0.5, 0.5)

    dx = offset(maps[index, y, (x - 1).clip(0)], peak, maps[index, y, (x + 1).clip(max=width - 1)])
    dy = offset(maps[index, (y - 1).clip(0), x], peak, maps[index, (y + 1).clip(max=height - 1), x])
    inside = (x > 0) & (x < width - 1) & (y > 0) & (y < height - 1)
    uv = np.stack((x + dx, y + dy), axis=-1).reshape(n, -1, 2) / [width - 1, height - 1]
    pixels = uv * np.asarray(spans)[:, None, :] + np.asarray(origins)[:, None, :]
    weights = np.where(inside, peak.clip(0, 1), 0).reshape(n, -1, 1)
    return np.concatenate((pixels, weights), axis=-1)
