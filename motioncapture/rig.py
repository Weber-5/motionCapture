"""Shared camera lifecycle for the Windows worker, preview and packet recording."""

import threading
import time
from collections import deque
from copy import deepcopy

import cv2
import numpy as np

from .devices import VIRTUAL, LiveCamera, discover, resolve, supported
from .layout import NAMES, SIZE
from .recording import Clip, storage
from .rng_lens import Phone, PhoneCamera
from .sync import led_signal

START_TIMEOUT = 12
FRAME_TIMEOUT = 2


class _View:
    def __init__(self, device, source):
        self.device = device
        self.source = source
        self.jpeg = None
        self.last_change = None
        self.wifi = isinstance(device, Phone)
        self.retries = 0
        self.profile = None
        self.times = deque(maxlen=60)
        self.sizes = deque(maxlen=60)
        self.error = ""
        self.last = time.monotonic()
        self.pending = None
        self.warning = ""

    def timed_out(self, now):
        return now - self.last > (FRAME_TIMEOUT if self.times else START_TIMEOUT)

    def check_readback(self):
        if not self.pending:
            return
        key, value, revision, sent = self.pending
        if self.source.revision == revision:
            if time.monotonic() - sent > FRAME_TIMEOUT:
                self.warning = f"{key} 回读超时，请刷新参数"
                self.pending = None
            return
        self.pending = None
        if key == "refresh":
            return
        actual = self.source.controls.get(key)
        if (
            not actual
            or actual["auto"] != (value == "auto")
            or (value != "auto" and actual["value"] != value)
        ):
            received = "不可用" if not actual else "auto" if actual["auto"] else actual["value"]
            self.warning = f"{key} 请求 {value}，实际 {received}，请核对驱动"

    def status(self):
        self.check_readback()
        dt = self.times[-1] - self.times[0] if len(self.times) > 1 else 0
        error = self.error or ("Camera timeout" if self.timed_out(time.monotonic()) else "")
        # A virtual camera may keep issuing fresh timestamps for a static
        # connection screen. Keep preview open so the phone can reconnect.
        unchanged = bool(
            self.jpeg
            and (self.wifi or self.source.mode["format"] == "YUY2")
            and (self.last_change is None or time.monotonic() - self.last_change > FRAME_TIMEOUT)
        )
        return {
            "id": self.device.id,
            "name": self.device.name,
            "fps": round(1e9 * (len(self.times) - 1) / dt, 2) if dt > 0 else 0,
            "mode": self.source.mode,
            "native": self.source.native.copy(),
            "phone": self.source.telemetry.copy() if self.wifi else None,
            "retries": self.retries,
            "controls": deepcopy(self.source.controls),
            "warning": self.warning or self.source.warning,
            "pending": bool(self.pending),
            "error": error,
            "unchanged": unchanged,
            "live": self.jpeg is not None and not error,
        }


class Rig:
    """Each slot owns one worker. A lost slot invalidates recording and releases the group."""

    def __init__(self, *, simulate=False):
        self.simulate = simulate
        self.lock = threading.RLock()
        self.views = {}
        self.phones = {}
        self.clip = None
        self.closing = threading.Event()
        self.monitor = None
        self.failure = ""
        self.guide_start = None
        self.dark = []

    def enumerate(self):
        if self.simulate:
            return VIRTUAL
        return [*discover(), *self.phones.values()]

    def connect(self, mapping):
        if self.views or self.closing.is_set():
            raise ValueError("Close existing preview first")
        if not isinstance(mapping, dict) or not mapping:
            raise ValueError("请先选择摄像来源")
        # A phone-only setup also works without the Windows UVC worker.
        only_wifi = not self.simulate and all(
            isinstance(key, str) and key in self.phones for key in mapping.values()
        )
        devices = resolve(mapping, list(self.phones.values()) if only_wifi else self.enumerate())
        factory = LiveCamera
        if self.simulate:
            from .simulation import SimulatedCamera

            factory = SimulatedCamera
        try:
            with self.lock:
                self.failure = ""
                for name, device in devices.items():
                    source = PhoneCamera(device) if isinstance(device, Phone) else factory(device)
                    view = _View(device, source)
                    self.views[name] = view
                    view.worker = threading.Thread(
                        target=self._pump, args=(name, view), daemon=True
                    )
                    view.worker.start()
                self.monitor = threading.Thread(target=self._monitor, daemon=True)
                self.monitor.start()
        except Exception:
            self.close()
            raise

    def _monitor(self):
        # Even without status polling, a stuck ReadSample must not leave a take active.
        try:
            while not self.closing.wait(0.1):
                with self.lock:
                    if self.clip and self.clip.error:
                        self._fail("writer", self.clip.error)
                        return
                    for name, view in self.views.items():
                        if view.wifi and not self.clip:
                            # The socket reader enforces its own deadlines and retries in preview.
                            continue
                        if view.timed_out(time.monotonic()):
                            self._fail(name, RuntimeError("相机超时，请检查 USB 或手机视频连接。"))
                            return
        finally:
            self._release()

    def _release(self):
        for view in list(self.views.values()):
            try:
                view.source.close()
            except OSError as exc:
                view.error = view.error or str(exc)
            if view.worker.is_alive():
                view.worker.join(timeout=2)

    def _fail(self, name, exc):
        self.failure = f"{name}: {str(exc) or type(exc).__name__}"
        self.closing.set()
        for slot, view in self.views.items():
            view.jpeg = None
            view.error = self.failure if slot == name else f"预览已停止，请检查 {name}"
        if self.clip:
            self._abort(RuntimeError(self.failure))

    def _pump(self, name, view):
        try:
            while not self.closing.is_set():
                try:
                    stamp, arrival, jpeg = view.source.read()
                except OSError as exc:
                    if not view.wifi:
                        raise
                    with self.lock:
                        if self.closing.is_set() or self.views.get(name) is not view:
                            return
                        if self.clip:
                            raise RuntimeError("手机连接中断，本次录制不完整，请重新录制") from exc
                        view.jpeg = view.pending = view.last_change = None
                        view.times.clear()
                        view.sizes.clear()
                        view.retries += 1
                        view.error = (
                            f"正在重连手机（{view.retries}），请检查 Wi-Fi、IP 和 rng-lens。"
                        )
                        view.source.close()
                    if self.closing.wait(min(view.retries, 5)):
                        return
                    with self.lock:
                        if self.closing.is_set() or self.views.get(name) is not view:
                            return
                        view.source = PhoneCamera(view.device, view.source.requested)
                    continue
                if not view.times:
                    if not view.source.mode or not supported(view.source.mode):
                        raise ValueError("需要兼容的 1920 × 1080、30 fps 视频源")
                    if view.wifi and view.profile and view.source.mode != view.profile:
                        raise ValueError("重连后手机或镜头发生变化，请重新连接和标定")
                    frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
                    if frame is None or frame.shape[::-1] != SIZE:
                        raise ValueError("Expected a decodable 1920x1080 MJPEG frame")
                with self.lock:
                    if self.closing.is_set() or self.views.get(name) is not view:
                        return
                    if view.times and stamp <= view.times[-1]:
                        raise ValueError("Camera clock did not increase")
                    if view.wifi:
                        view.profile = view.source.mode
                        view.retries = 0
                        view.error = ""
                    view.last = time.monotonic()
                    if (
                        (view.wifi or view.source.mode["format"] == "YUY2")
                        and view.jpeg is not None
                        and jpeg != view.jpeg
                    ):
                        view.last_change = view.last
                    view.jpeg = jpeg
                    view.times.append(stamp)
                    view.sizes.append(len(jpeg))
                    view.check_readback()
                    if self.clip and arrival >= self.started_ns:
                        self.clip.submit(name, stamp, arrival, jpeg)
                        guide = (
                            self.clip
                            if name == "cam01"
                            and self.guide_start is None
                            and name in self.clip.info["led_rois"]
                            else None
                        )
                    else:
                        guide = None
                if guide:
                    raw = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
                    level = led_signal(raw, guide.info["led_rois"]["cam01"])
                    with self.lock:
                        if self.clip is guide:
                            if len(self.dark) < 6:
                                self.dark.append(level)
                            elif level - np.median(self.dark) > 30:
                                self.guide_start = arrival
        except Exception as exc:  # noqa: BLE001 - any worker failure must abort the whole take
            with self.lock:
                if not self.closing.is_set() and self.views.get(name) is view:
                    if self.clip and self.clip.error:
                        self._fail("writer", self.clip.error)
                    else:
                        self._fail(name, exc)

    def _abort(self, exc):
        clip, self.clip = self.clip, None
        clip.__exit__(type(exc), exc, exc.__traceback__)

    def cancel(self):
        self.close(cancelled=True)

    def capacity(self, path):
        with self.lock:
            rate = 0
            if len(self.views) == 4 and all(len(v.times) > 1 for v in self.views.values()):
                rate = sum(
                    (sum(v.sizes) - v.sizes[0]) * 1e9 / (v.times[-1] - v.times[0])
                    for v in self.views.values()
                )
        return storage(path, rate)

    def latest(self, name):
        with self.lock:
            view = self.views.get(name)
            if not view or not view.status()["live"] or self.closing.is_set():
                raise ValueError(f"{name}: no fresh frame available")
            return view.jpeg, view.times[-1]

    def preview(self, name):
        data, _ = self.latest(name)
        return self.preview_image(name, data)

    @staticmethod
    def preview_image(name, data):
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_REDUCED_COLOR_2)
        if image is None or image.shape[1::-1] != (960, 540):
            raise ValueError(f"Cannot decode 960x540 preview from {name}")
        return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 78])[1].tobytes()

    def identity(self):
        with self.lock:
            state = self.status()
            if not state["ready"]:
                raise ValueError("请连接四路相机并等待画面就绪")
            return {
                "devices": {name: v["id"] for name, v in state["views"].items()},
                "modes": {name: v["mode"] for name, v in state["views"].items()},
                "simulated": self.simulate,
            }

    def scene(self, stage):
        """Preview the virtual target before starting an actual simulated capture."""
        with self.lock:
            if not self.simulate or self.clip:
                return
            for v in self.views.values():
                v.source.stage = stage
                v.source.start_time = time.perf_counter()

    def pulse(self):
        with self.lock:
            if not self.simulate or not self.clip or self.clip.stage != "motion":
                raise ValueError("仅模拟动作录制支持模拟闪灯")
            instant = time.perf_counter()
            for view in self.views.values():
                view.source.pulse = instant
                if view.source.first_pulse is None:
                    view.source.first_pulse = instant

    def status(self):
        with self.lock:
            views = {name: v.status() for name, v in self.views.items()}
            for name, state in views.items():
                state["recorded"] = self.clip.writers[name].count if self.clip else 0
            return {
                "views": views,
                "recording": self.clip.stage if self.clip else None,
                "sweep": self.clip.sweep.snapshot() if self.clip and self.clip.sweep else {},
                "elapsed": (time.perf_counter_ns() - self.started_ns) / 1e9 if self.clip else 0,
                "guide_s": (time.perf_counter_ns() - self.guide_start) / 1e9
                if self.clip and self.guide_start is not None
                else None,
                "ready": set(views) == set(NAMES)
                and all(
                    v["live"] and not v["pending"] and not v["unchanged"] for v in views.values()
                ),
                "simulated": self.simulate,
                "failure": self.failure,
            }

    def set(self, name, key, value=None):
        with self.lock:
            if self.clip:
                raise ValueError("Camera controls are locked while recording")
            view = self.views.get(name)
            if not view or not view.status()["live"] or view.pending:
                raise ValueError(f"{name}: wait for preview and previous readback")
            source = view.source
            revision = source.revision
            if key == "refresh":
                source.warning = ""
                source.send("get")
            else:
                source.set(key, value)
            view.warning = ""
            view.pending = (key, value, revision, time.monotonic())
            view.check_readback()

    def start(
        self,
        path,
        stage,
        *,
        rois=None,
        trial=None,
        rig_sha256=None,
        lens_square_mm=45,
        lens_seed=None,
        background=None,
        preflight=None,
    ):
        with self.lock:
            state = self.status()
            for slot, view in state["views"].items():
                if view["unchanged"]:
                    raise ValueError(f"{slot} 画面未更新，请确认手机已连接并在镜头前移动。")
            if self.clip or not state["ready"]:
                raise ValueError("Wait for four live previews and stop any existing recording")
            if not self.capacity(path)["enough"]:
                raise ValueError("磁盘空间不足，请释放空间后重试。未开始录制。")
            devices = {n: v.device.id for n, v in self.views.items()}
            controls = {n: v["controls"] for n, v in state["views"].items()}
            modes = {n: v["mode"] for n, v in state["views"].items()}
            clip = Clip(
                path,
                stage,
                devices,
                simulated=self.simulate,
                controls=controls,
                rois=rois,
                modes=modes,
                trial=trial,
                rig_sha256=rig_sha256,
                lens_square_mm=lens_square_mm if stage == "intrinsics" else None,
                lens_seed=lens_seed,
                background=background,
                preflight=preflight,
            )
            self.clip = clip.__enter__()
            self.started_ns = time.perf_counter_ns()
            self.guide_start = self.started_ns if stage == "motion" and not rois else None
            self.dark = []
            if self.simulate:
                for v in self.views.values():
                    v.source.stage = stage
                    v.source.start_time = self.started_ns / 1e9
                    v.source.pulse = -1.0
                    v.source.first_pulse = (
                        self.started_ns / 1e9 if self.guide_start is not None else None
                    )

    def detach(self):
        """Latch the same stop boundary for all slots. Caller must finalize this clip."""
        with self.lock:
            if not self.clip:
                raise ValueError(self.failure or "No active recording")
            for name, view in self.views.items():
                if not view.status()["live"]:
                    self._fail(name, RuntimeError("Camera timeout"))
                    raise RuntimeError(self.failure)
            clip, self.clip = self.clip, None
            return clip

    def stop(self):
        return self.detach().finish()

    def close(self, *, cancelled=False):
        with self.lock:
            if cancelled and not self.clip:
                raise ValueError("No active recording")
            self.closing.set()
            if self.clip:
                reason = "Recording cancelled by operator" if cancelled else "Recording interrupted"
                self._abort(RuntimeError(reason))
        if self.monitor and self.monitor.is_alive():
            self.monitor.join()
        elif self.monitor is None:
            self._release()
        with self.lock:
            self.monitor = None
            self.views.clear()
            self.closing.clear()
            self.failure = ""
