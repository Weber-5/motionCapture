"""Loopback-only rng-lens v1 test peers; no phones, broadcasts or device drivers."""

import json
import select
import socket
import struct
import threading
import time
from contextlib import ExitStack, contextmanager
from fractions import Fraction
from functools import lru_cache
from unittest.mock import patch

import av
import cv2
import numpy as np

from motioncapture import rng_lens
from motioncapture.rng_lens import Phone


def message(kind, body):
    if isinstance(body, dict):
        body = json.dumps(body).encode()
    return struct.pack("<BI", kind, len(body)) + body


def exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            raise ConnectionError("receiver closed")
        buf.extend(part)
    return buf


def control(sock):
    kind, n = struct.unpack("<BI", exact(sock, 5))
    assert kind == 16 and n < 8192
    return json.loads(exact(sock, n))


def encode(images, codec=0):
    """Produce independent codec configuration and actual Annex-B access units."""
    enc = av.CodecContext.create(("libx264", "libx265")[codec], "w")
    enc.width, enc.height = 1920, 1080
    enc.pix_fmt = "yuv420p"
    enc.time_base = Fraction(1, 30)
    enc.thread_count = 1
    enc.flags |= av.codec.context.Flags.global_header
    enc.options = {
        "preset": "ultrafast",
        "tune": "zerolatency",
        "x265-params": "pools=none:frame-threads=1:log-level=error",
    }
    enc.open()
    frames = []
    for i, image in enumerate(images):
        frame = av.VideoFrame.from_ndarray(image, format="bgr24")
        frame.pts = i
        (packet,) = enc.encode(frame)
        frames.append((int(packet.is_keyframe), bytes(packet)))
    return message(2, struct.pack("<BHH", codec, 1920, 1080) + enc.extradata), frames


@lru_cache(maxsize=8)
def video(index, codec):
    def images():
        for i in range(6):
            im = np.full((1080, 1920, 3), 45 + index * 30, np.uint8)
            im[30:300, 30:400] = (10, 30, 240)
            im[780:1050, 1520:1890] = (240, 40, 12)
            cv2.putText(
                im,
                f"Wi-Fi 0{index + 1}",
                (540, 585),
                cv2.FONT_HERSHEY_SIMPLEX,
                5,
                (244, 244, 244),
                10,
                cv2.LINE_AA,
            )
            cv2.circle(im, (550 + 160 * i, 740), 42, (255, 255, 255), -1)
            yield im

    return encode(images(), codec)


class Peer:
    """A separate accepting socket, clock and connection lifecycle per camera."""

    def __init__(self, index):
        self.index = index
        self.phone = Phone.at(f"192.168.45.{index + 10}", "Android")
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.address = self.server.getsockname()
        self.server.listen()
        self.server.settimeout(0.15)
        self.exit = threading.Event()
        self.drop = threading.Event()
        self.silent = threading.Event()
        self.connected = threading.Event()
        self.commands = []
        self.errors = []
        self.starts = 0
        self.disrupt = None
        self.thread = threading.Thread(target=self.serve, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.exit.set()
        self.server.close()
        self.thread.join(4)
        assert not self.thread.is_alive()
        assert not self.errors, self.errors

    def serve(self):
        while not self.exit.is_set():
            try:
                client, _ = self.server.accept()
                with client:
                    client.settimeout(2)
                    self.starts += 1
                    self.session(client)
            except OSError:
                continue
            except Exception as e:  # noqa: BLE001 - report sender failures on the test thread
                self.errors.append(repr(e))
                return
            finally:
                self.connected.clear()

    def session(self, client):
        hello = message(
            1,
            {
                "proto": 1,
                "device": "same phone model",
                "hevc": True,
                "cameras": [
                    {"id": "1", "facing": "front", "sizes": [[1920, 1080, 30]]},
                    {
                        "id": "0",
                        "facing": "back",
                        "sizes": [[1920, 1080, 60]],
                        "sensorOrientation": 90,
                    },
                    {"id": "2", "facing": "back", "sizes": [[1280, 720, 60]]},
                ],
            },
        )
        for part in (hello[:2], hello[2:7], hello[7:]):
            client.sendall(part)
        state = control(client)
        self.commands.append(state.copy())
        if "camera" not in state:
            return
        assert state["audio"] is False and state["stab"] is False
        assert (state["width"], state["height"], state["fps"]) == (1920, 1080, 30)
        codec = state["codec"]
        config, encoded = video(self.index, codec)
        state.update(
            streamWidth=1920,
            streamHeight=1080,
            streamFps=30,
            streamBitrate=6500000,
            thermal={"throttled": False},
            tempC=32.5,
            dropped=0,
            battery=84,
        )
        # CONFIG can arrive before the response to CONTROL. Audio arriving
        # before the Android handler executes CONTROL must be discarded.
        client.sendall(message(5, b"unused") + message(6, b"unused") + config + message(4, state))
        self.connected.set()
        start = time.monotonic()
        i = 0
        while not self.exit.is_set():
            if self.drop.is_set():
                self.drop.clear()
                return
            if select.select([client], [], [], 0)[0]:
                update = control(client)
                self.commands.append(update)
                state.update(update)
                client.sendall(message(4, state))
            if self.disrupt is not None:
                client.sendall(self.disrupt)
                self.disrupt = None
            if not self.silent.is_set():
                pts = (self.index + 1) * 1_000_000_000 + round(i * 1e6 / 30)
                key, packet = encoded[i % len(encoded)]
                client.sendall(message(3, struct.pack("<QB", pts, key) + packet))
            i += 1
            self.exit.wait(max(0, start + i / 30 - time.monotonic()))


@contextmanager
def phones(count=4):
    """Only substitute transport endpoints and external USB enumeration."""
    with ExitStack() as stack:
        peers = [stack.enter_context(Peer(i)) for i in range(count)]
        routes = {p.phone.host: p.address for p in peers}
        stack.enter_context(patch.object(rng_lens, "_endpoint", lambda host: routes[host]))
        stack.enter_context(patch("motioncapture.rig.discover", return_value=[]))
        stack.enter_context(
            patch("motioncapture.studio.discover_phones", return_value=[p.phone for p in peers])
        )
        yield peers
