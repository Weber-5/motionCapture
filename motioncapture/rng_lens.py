"""Local Android rng-lens v1.4.3 sources. Protocol reference in docs/rng-lens.md.

Discovery never connects to a camera. Only a selected LAN address and the fixed
rng-lens port can be dialled; neither phone IP nor HELLO contents go into a take.
"""

import json
import math
import socket
import struct
import time
from dataclasses import dataclass, replace
from fractions import Fraction
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network

import av
import cv2

from .devices import Device
from .layout import SIZE

PORT = 38440
DISCOVERY_PORT = 38441
HELLO, CONFIG, FRAME, STATE, AUDIO_CONFIG, AUDIO = range(1, 7)
CONTROL = 0x10
LIMITS = {
    HELLO: 256 * 1024,
    CONFIG: 256 * 1024,
    FRAME: 8 * 1024 * 1024,
    STATE: 65536,
    AUDIO_CONFIG: 65536,
    AUDIO: 256 * 1024,
}
NETWORKS = tuple(IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
CODECS = ("H264", "HEVC")
LOCKS = {"focus": "af", "exposure": "ae", "white_balance": "awb"}


def lan_ip(value):
    if isinstance(value, str):
        try:
            ip = IPv4Address(value.strip())
            if any(
                ip in net and ip not in (net.network_address, net.broadcast_address)
                for net in NETWORKS
            ):
                return str(ip)
        except ValueError:
            pass
    raise ValueError("请输入手机显示的局域网 IPv4 地址，例如 192.168.1.25，无需端口。")


def _label(value):
    if not isinstance(value, str):
        return ""
    return "".join(c for c in value[:48] if c.isprintable()).strip()


@dataclass(frozen=True)
class Phone(Device):
    host: str
    codec: str = "H264"
    rotation: int = 0
    lens: str = ""
    lenses: tuple = ()

    @classmethod
    def at(cls, ip, name=""):
        host = lan_ip(ip)
        return cls(_label(name) or "Android", f"rng-lens://{host}", host)

    def public(self):
        return {
            **super().public(),
            "phone": {
                "ip": self.host,
                "codec": self.codec,
                "rotation": self.rotation,
                "lens": self.lens,
                "lenses": list(self.lenses),
            },
        }

    def configured(self, codec, rotation, lens):
        if codec not in CODECS or type(rotation) is not int or rotation not in (0, 180):
            raise ValueError("不支持的手机视频设置")
        if lens not in ("", self.lens) and not any(lens == item["id"] for item in self.lenses):
            raise ValueError("请先读取手机的可用镜头")
        return replace(self, codec=codec, rotation=rotation, lens=lens)

    def restore(self, saved):
        # Never restore a network address or initiate traffic from preferences.
        # The selected lens is checked against a fresh HELLO before streaming.
        if not isinstance(saved, dict):
            return self
        try:
            phone = self.configured(saved.get("codec"), saved.get("rotation"), "")
        except ValueError:
            return self
        return replace(phone, lens=_label(saved.get("lens")))


def _object(payload):
    try:
        data = json.loads(payload)
    except (ValueError, RecursionError) as exc:
        raise ValueError("rng-lens 消息损坏") from exc
    if isinstance(data, dict):
        return data
    raise ValueError("rng-lens 消息格式不正确")


def discover_phones(timeout=1.2):
    """Ask for advertised cameras, using unicast replies to our ephemeral port."""
    phones = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", 0))
        sock.sendto(b'{"rnglensProbe":1}', ("255.255.255.255", DISCOVERY_PORT))
        deadline = time.monotonic() + timeout
        while len(phones) < 32:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            sock.settimeout(left)
            try:
                payload, (addr, _) = sock.recvfrom(2048)
                data = _object(payload)
                if data.get("rnglens") == 1 and data.get("port") == PORT:
                    phones[addr] = Phone.at(addr, data.get("name"))
            except TimeoutError:
                break
            except ValueError:
                continue
    return list(phones.values())


def _read_exact(sock, length, deadline):
    buf = bytearray(length)
    view = memoryview(buf)
    while view:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("手机视频超时")
        sock.settimeout(min(3, remaining))
        size = sock.recv_into(view)
        if not size:
            raise ConnectionError("手机已断开")
        view = view[size:]
    return buf


def _receive(sock, deadline):
    kind, length = struct.unpack("<BI", _read_exact(sock, 5, deadline))
    if kind not in LIMITS or not 0 < length <= LIMITS[kind]:
        raise ValueError("无效的 rng-lens 消息类型或长度")
    return kind, _read_exact(sock, length, deadline)


def _control(sock, **params):
    payload = json.dumps(params, separators=(",", ":"), allow_nan=False).encode()
    sock.sendall(struct.pack("<BI", CONTROL, len(payload)) + payload)


def _endpoint(host):
    return lan_ip(host), PORT


def _hello(sock, phone):
    sock.settimeout(3)
    sock.connect(_endpoint(phone.host))
    kind, raw = _receive(sock, time.monotonic() + 4)
    if kind != HELLO:
        raise ValueError("手机未返回 rng-lens 握手")
    hello = _object(raw)
    if hello.get("proto") != 1 or not isinstance(hello.get("cameras"), list):
        raise ValueError("手机协议不兼容，请使用 rng-lens v1.4.3")
    cameras = []
    for c in hello["cameras"][:64]:
        if not isinstance(c, dict) or not _label(c.get("id")):
            continue
        sizes = c.get("sizes")
        if not isinstance(sizes, list) or not any(
            isinstance(s, list)
            and len(s) >= 2
            and s[:2] == list(SIZE)
            and (len(s) == 2 or (type(s[2]) is int and s[2] >= 30))
            for s in sizes
        ):
            continue
        orientation = c.get("sensorOrientation", 0)
        if type(orientation) is not int or orientation not in (0, 90, 180, 270):
            continue
        cameras.append(
            {
                "id": _label(c["id"]),
                "facing": _label(c.get("facing")),
                "orientation": orientation,
            }
        )
    if not cameras:
        raise ValueError("手机未报告可用的 1920 × 1080、30 fps 镜头")
    return _label(hello.get("device")), cameras, hello.get("hevc") is True


def inspect_phone(phone):
    """Explicit query only. Android starts its camera as soon as a PC connects."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        name, cameras, _ = _hello(sock, phone)
        _control(sock, audio=False)
    lens = phone.lens if any(c["id"] == phone.lens for c in cameras) else ""
    return replace(phone, name=name or phone.name, lenses=tuple(cameras), lens=lens)


def _decoder(codec, csd):
    ctx = av.CodecContext.create(codec.lower(), "r")
    ctx.thread_count = 2
    ctx.thread_type = "SLICE"
    ctx.options = {"flags": "+low_delay", "max_pixels": str(2048 * 1152)}
    ctx.extradata = bytes(csd)
    ctx.open()
    return ctx


class PhoneCamera:
    """One independent decoder and clock per phone. The rig owns the reader thread."""

    def __init__(self, phone, previous=None):
        self.phone = phone
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.mode = None
        self.native = []
        self.controls = {}
        self.warning = ""
        self.revision = 0
        self.telemetry = {}
        self.decoder = None
        self.confirmed = False
        self.streaming = False
        self.need_key = True
        self.requested = {k: "auto" for k in LOCKS.values()}
        if previous:
            self.requested.update(previous)

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()

    def _start(self):
        name, lenses, hevc = _hello(self.sock, self.phone)
        if self.phone.codec == "HEVC" and not hevc:
            raise ValueError("该手机未报告 HEVC 编码器，请改选 H.264")
        if self.phone.lens:
            lens = next((c for c in lenses if c["id"] == self.phone.lens), None)
        else:
            lens = next((c for c in lenses if c["facing"] == "back"), None)
        if lens is None:
            raise ValueError("所选后置镜头不可用，请重新读取镜头")
        self.lens = lens["id"]
        profile = sha256(json.dumps([name, lens], sort_keys=True).encode()).hexdigest()[:16]
        self.mode = {
            "format": self.phone.codec,
            "size": list(SIZE),
            "rate": [30, 1],
            "source": "rng-lens",
            "profile": profile,
            "rotation": self.phone.rotation,
        }
        self.native = [self.mode]
        _control(
            self.sock,
            camera=self.lens,
            width=SIZE[0],
            height=SIZE[1],
            fps=30,
            codec=CODECS.index(self.phone.codec),
            audio=False,
            stab=False,
            zoom=1,
            **self.requested,
            ev=0,
            torch=False,
            aeRegion=None,
            keyframe=True,
        )

    def send(self, command):
        if command != "get":
            raise ValueError("未知手机控制指令")
        _control(self.sock, audio=False)

    def set(self, name, value):
        if name not in LOCKS or value not in ("auto", "lock"):
            raise ValueError("手机支持自动或锁定对焦、曝光和白平衡")
        _control(self.sock, **{LOCKS[name]: value})
        self.requested[LOCKS[name]] = value

    def _state(self, s):
        # Ignore pre-control snapshots on initial connect. Android can start
        # the previous camera/codec before it reads our requested profile.
        if s.get("audio") is not False or s.get("stab") is not False or s.get("zoom") != 1:
            if not self.confirmed:
                return
            raise ValueError("手机采集配置发生变化，请重新连接")
        if s.get("camera") != self.lens or s.get("codec") != CODECS.index(self.phone.codec):
            if not self.confirmed:
                return
            raise ValueError("手机镜头或编码已变更，请重新标定")
        if (s.get("streamWidth"), s.get("streamHeight"), s.get("streamFps")) != (*SIZE, 30):
            raise ValueError("手机未保持 1080p 30 fps，请检查镜头能力或手机温度")
        self.confirmed = True
        self.controls = {
            key: {"value": s[k], "auto": s[k] == "auto"}
            for key, k in LOCKS.items()
            if s.get(k) in ("auto", "lock")
        }
        self.revision += 1
        thermal = s.get("thermal")
        self.telemetry = {
            "lens": self.lens,
            "throttled": isinstance(thermal, dict) and thermal.get("throttled") is True,
        }
        for key in ("battery", "tempC", "dropped", "streamBitrate"):
            v = s.get(key)
            if type(v) in (int, float) and -100 <= v <= 1e10 and math.isfinite(v):
                self.telemetry[key] = v
        self.warning = "手机正在温控降码率" if self.telemetry["throttled"] else ""

    def _configure(self, raw):
        if len(raw) <= 5:
            raise ValueError("手机未提供解码配置")
        codec, w, h = struct.unpack_from("<BHH", raw)
        if codec != CODECS.index(self.phone.codec) or (w, h) != SIZE:
            if self.confirmed or self.streaming:
                raise ValueError("手机分辨率或编码已变化，请检查温度后重连")
            self.decoder = None
            return
        self.decoder = _decoder(self.phone.codec, raw[5:])
        self.need_key = True

    def read(self):
        if self.mode is None:
            self._start()
        deadline = time.monotonic() + (2 if self.streaming else 8)
        while True:
            kind, raw = _receive(self.sock, deadline)
            arrival = time.perf_counter_ns()
            if kind == STATE:
                self._state(_object(raw))
            elif kind == CONFIG:
                self._configure(raw)
            elif kind == FRAME:
                if len(raw) <= 9:
                    raise ValueError("手机视频帧不完整")
                pts, flag = struct.unpack_from("<QB", raw)
                if pts > (2**63 - 1) // 1000:
                    raise ValueError("手机视频时间戳越界")
                if self.decoder is None or (self.need_key and not flag & 1):
                    continue
                self.need_key = False
                packet = av.Packet(memoryview(raw)[9:])
                packet.pts = pts
                packet.time_base = Fraction(1, 1000000)
                frames = self.decoder.decode(packet)
                if not frames or not self.confirmed:
                    continue
                frame = frames[0]
                if (
                    len(frames) != 1
                    or frame.is_corrupt
                    or frame.pts is None
                    or (frame.width, frame.height) != SIZE
                ):
                    raise ValueError("手机视频损坏或分辨率改变，请重新连接")
                image = frame.to_ndarray(format="bgr24")
                if self.phone.rotation:
                    image = cv2.rotate(image, cv2.ROTATE_180)
                ok, jpeg = cv2.imencode(
                    ".jpg",
                    image,
                    [
                        cv2.IMWRITE_JPEG_QUALITY,
                        95,
                        cv2.IMWRITE_JPEG_SAMPLING_FACTOR,
                        cv2.IMWRITE_JPEG_SAMPLING_FACTOR_422,
                    ],
                )
                if not ok:
                    raise ValueError("手机视频帧转码失败")
                self.streaming = True
                return frame.pts * 1000, arrival, jpeg.tobytes()
            elif kind not in (AUDIO, AUDIO_CONFIG):
                raise ValueError("手机发送了重复的握手信息")
