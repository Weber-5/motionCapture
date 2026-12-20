"""ONNX inference for a single prominent participant. The model files stay local."""

import os
import sys
from pathlib import Path

import cv2
import numpy as np

from .markers import NAMES, decode_markers

MODEL_DIR = Path(".local/models")
# COCO-WholeBody order: 17 body, 6 foot, 68 face, two sets of 21 hand points.
_FACE_MIRROR = [
    *reversed(range(17)),
    *reversed(range(17, 27)),
    27,
    28,
    29,
    30,
    35,
    34,
    33,
    32,
    31,
    45,
    44,
    43,
    42,
    47,
    46,
    39,
    38,
    37,
    36,
    41,
    40,
    54,
    53,
    52,
    51,
    50,
    49,
    48,
    59,
    58,
    57,
    56,
    55,
    64,
    63,
    62,
    61,
    60,
    67,
    66,
    65,
]
MIRROR = np.array(
    [
        0,
        2,
        1,
        4,
        3,
        6,
        5,
        8,
        7,
        10,
        9,
        12,
        11,
        14,
        13,
        16,
        15,
        20,
        21,
        22,
        17,
        18,
        19,
        *(23 + i for i in _FACE_MIRROR),
        *range(112, 133),
        *range(91, 112),
    ]
)
_MEAN = np.array([123.675, 116.28, 103.53], dtype=np.float32)
_STD = np.array([58.395, 57.12, 57.375], dtype=np.float32)


def _cuda_on_windows():
    if getattr(sys, "frozen", False):
        from .cuda_runtime import checked_directory

        directory = checked_directory()
        os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")
        return [os.add_dll_directory(str(directory))]
    # Process-local only. The CUDA 12 toolkit supplies cudart and cuFFT.
    root = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    paths = [root / lib / "bin" for lib in ("cudnn", "cublas")]
    if os.getenv("CUDA_PATH"):
        paths.append(Path(os.environ["CUDA_PATH"]) / "bin")
    os.environ["PATH"] = os.pathsep.join(
        [str(p) for p in paths if p.is_dir()] + [os.environ["PATH"]]
    )
    return [os.add_dll_directory(str(p)) for p in paths if p.is_dir()]


def _crop(image, box, *, anatomy=False):
    x1, y1, x2, y2 = box
    center = np.array([(x1 + x2) / 2, (y1 + y2) / 2])
    size = np.array([192, 256] if anatomy else [288, 384])
    factor = 1.25 * max((x2 - x1) / size[0], (y2 - y1) / size[1])
    span = factor * size
    origin = center - span / 2
    transform = np.column_stack((np.eye(2), -origin))
    transform *= ((size - int(anatomy)) / span)[:, None]
    patch = cv2.warpAffine(image, transform, tuple(size), flags=cv2.INTER_LINEAR)
    tensor = (patch[:, :, ::-1].astype(np.float32) - _MEAN) / _STD
    return tensor.transpose(2, 0, 1), origin, span


def _peak(logits):
    """Sub-bin parabola plus a bounded concentration weight, not visibility."""
    integer = logits.argmax(axis=-1)
    i = np.clip(integer, 1, logits.shape[-1] - 2)
    neighbors = np.take_along_axis(logits, i[..., None] + np.arange(-1, 2), axis=-1)
    a, b, c = np.moveaxis(neighbors, -1, 0)
    correction = (c - a) / np.maximum(2 * (2 * b - a - c), 1e-6)
    location = integer + np.where(i == integer, np.clip(correction, -0.5, 0.5), 0)
    # Raw peak logits can exceed one. Measure softmax mass within six input pixels.
    p = np.exp(logits - logits.max(axis=-1, keepdims=True))
    window = integer[..., None] + np.arange(-12, 13)
    valid = (window >= 0) & (window < p.shape[-1])
    local = np.take_along_axis(p, window.clip(0, p.shape[-1] - 1), axis=-1)
    weight = (local * valid).sum(axis=-1) / p.sum(axis=-1)
    return location / 2.0, np.clip(weight, 0, 1)


def decode_simcc(x, y, flip):
    if flip:
        # Combine original and mirrored distributions before finding the peak.
        n = len(x) // 2
        x = (x[:n] + x[n:, MIRROR, ::-1]) * 0.5
        y = (y[:n] + y[n:, MIRROR]) * 0.5
    u, wx = _peak(x)
    v, wy = _peak(y)
    return np.stack((u, v), axis=-1), np.minimum(wx, wy)


class WholeBody:
    def __init__(self, device="cuda", *, flip=False, anatomy=False, directory=MODEL_DIR):
        if device not in ("cpu", "cuda"):
            raise ValueError("Choose cpu or cuda")
        self.flip = flip
        self.dlls = _cuda_on_windows() if device == "cuda" and os.name == "nt" else []
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError(
                f"Install inference dependencies with uv sync --extra {device}"
            ) from exc
        provider = "CUDAExecutionProvider" if device == "cuda" else "CPUExecutionProvider"
        self.provider = provider
        options = ort.SessionOptions()
        options.log_severity_level = 3
        options.intra_op_num_threads = 4
        if provider not in ort.get_available_providers():
            raise RuntimeError(f"{provider} is unavailable. Use uv sync --extra {device}.")

        def load(filename):
            path = directory / filename
            if not path.is_file():
                extra = " --anatomy" if anatomy else ""
                raise FileNotFoundError(f"Missing {path}. Run python -m motioncapture fetch{extra}")
            session = ort.InferenceSession(str(path), options, providers=[provider])
            if session.get_providers()[0] != provider:
                raise RuntimeError(
                    f"Failed to activate {provider} for {filename}. Check CUDA/cuDNN."
                )
            session.disable_fallback()
            return session

        self.detector = load("det.onnx")
        self.pose = load("pose.onnx")
        self.anatomy = load("synthpose.onnx") if anatomy else None

    def _box(self, image):
        h, w = image.shape[:2]
        r = 416 / max(w, h)
        width, height = max(1, round(w * r)), max(1, round(h * r))
        padded = np.full((416, 416, 3), 114, dtype=np.float32)
        padded[:height, :width] = cv2.resize(image, (width, height))
        data = np.ascontiguousarray(padded.transpose(2, 0, 1)[None])
        boxes, labels = self.detector.run(None, {"input": data})
        found = boxes[0, (labels[0] == 0) & (boxes[0, :, 4] >= 0.4)]
        if not len(found):
            return None
        area = np.prod(np.maximum(found[:, 2:4] - found[:, :2], 0), axis=1)
        choice = np.argmax(found[:, 4] * area)
        if area[choice] <= 0:
            return None
        return found[choice, :4] * np.array([w / width, h / height] * 2)

    def __call__(self, images):
        count = 133 + (len(NAMES) if self.anatomy else 0)
        result = np.full((len(images), count, 3), np.nan, dtype=np.float32)
        crops, indices, marker_crops = [], [], []
        for index, image in enumerate(images):
            box = self._box(image)
            if box is not None:
                indices.append(index)
                crops.append(_crop(image, box))
                if self.anatomy:
                    marker_crops.append(_crop(image, box, anatomy=True))
        if not crops:
            return result
        tensors, origins, spans = zip(*crops)
        batch = np.ascontiguousarray(tensors, dtype=np.float32)
        if self.flip:
            batch = np.concatenate([batch, batch[..., ::-1]])
        x, y = self.pose.run(["simcc_x", "simcc_y"], {"input": batch})
        xy, scores = decode_simcc(x, y, self.flip)
        result[indices, :133, :2] = (
            xy * (np.array(spans)[:, None, :] / [288, 384]) + np.array(origins)[:, None]
        )
        result[indices, :133, 2] = scores
        if self.anatomy:
            crops, origins, spans = zip(*marker_crops)
            inputs = {"pixel_values": np.ascontiguousarray(crops, dtype=np.float32)}
            (maps,) = self.anatomy.run(["heatmaps"], inputs)
            result[indices, 133:] = decode_markers(maps, origins, spans)
        return result
