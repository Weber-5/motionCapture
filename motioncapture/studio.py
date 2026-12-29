"""Loopback-only operator UI. Camera paths stay local. Phone targets are validated LAN IPs."""

import json
import os
import secrets
import shutil
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryFile
from time import monotonic, perf_counter
from urllib.parse import parse_qs, urlsplit

from . import runtime
from .assets import MissingAsset
from .calibration import board_outline, board_svg
from .devices import inventory, read_bindings, save_bindings
from .layout import NAMES
from .library import Library, fingerprint
from .review import SKELETONS, UI, player_script
from .rig import Rig
from .rng_lens import Phone, discover_phones, inspect_phone
from .setup_rig import SetupRig
from .storage import DataRoots, archive, pick_directory
from .sync import correct_frames, review_host, review_take, valid_pixel
from .updates import ReleaseMonitor
from .video import recorded_frame
from .workflow import Cancelled, local_inputs, process, public_inputs

WEB = Path(__file__).parent / "studio"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/studio.css": ("studio.css", "text/css; charset=utf-8"),
    "/studio.js": ("studio.js", "text/javascript; charset=utf-8"),
    "/calibration.js": ("calibration.js", "text/javascript; charset=utf-8"),
    "/phones.js": ("phones.js", "text/javascript; charset=utf-8"),
    "/timing.js": ("timing.js", "text/javascript; charset=utf-8"),
    "/analysis.js": ("analysis.js", "text/javascript; charset=utf-8"),
    "/playback.js": ("playback.js", "text/javascript; charset=utf-8"),
    "/storage.js": ("storage.js", "text/javascript; charset=utf-8"),
    "/runtime.js": ("runtime.js", "text/javascript; charset=utf-8"),
    "/updates.js": ("updates.js", "text/javascript; charset=utf-8"),
    "/settings.css": ("settings.css", "text/css; charset=utf-8"),
}


class Station:
    """All changes to an operator's session pass through one serialized action handler."""

    def __init__(self, root, simulate=False):
        self.storage = DataRoots(root, simulate)
        self.root = self.storage.default if self.storage.error else self.storage.requested
        self.last_archive = None
        self.runtime = runtime.inventory()
        self.updates = ReleaseMonitor(
            Path(".local/updates.json"), "NVIDIA" if self.runtime["cuda_build"] else "CPU"
        )
        self.feedback = None
        self.rig = Rig(simulate=simulate)
        self.lock = threading.RLock()
        self.devices = []
        self.bindings = {}
        self.library = Library(self.root, simulate)
        self.takes = self.library.takes
        self.cancel = threading.Event()
        self.result = self.motion_rig = None
        self.job = None
        self.thread = None
        self.floor_timer = None
        self.current = None
        self.completed = {}
        self.rois = {}
        self.motion = self.review = None
        self.calibration = SetupRig(self.root)
        self.preferences = self.storage.default / "preferences.json"
        self.theme = "system"
        self.notice = ""
        self.phone_file = self.storage.default / "phone-settings.json"
        self.phone_settings = {}
        if not simulate and self.phone_file.is_file():
            try:
                saved = json.loads(self.phone_file.read_text(encoding="utf-8"))
                if not isinstance(saved, dict):
                    raise TypeError("Invalid phone settings")
                self.phone_settings = saved
            except (OSError, ValueError, TypeError):
                self.notice = "无法读取手机设置，请重新选择手机镜头。"
        try:
            if self.preferences.is_file():
                theme = json.loads(self.preferences.read_text("utf-8")).get("theme")
                if theme in ("system", "light", "dark"):
                    self.theme = theme
            self.bindings = read_bindings(simulate)
        except (OSError, ValueError, AttributeError):
            self.notice = "无法读取本地偏好，请重新选择机位和外观。"
        try:
            self.devices = self.rig.enumerate()
        except (OSError, ValueError, RuntimeError) as exc:
            self.notice = f"本地摄像头枚举失败，仍可在机位参数中添加 Wi-Fi 手机。{exc}"

    def snapshot(self):
        with self.lock:
            if not self.rig.clip and not self.job:
                self.current = None
            directory = self.storage.describe()
            capacity = {
                "free_bytes": 0,
                "bytes_per_second": 0,
                "remaining_s": None,
                "enough": False,
            }
            if not directory["error"]:
                try:
                    capacity = self.rig.capacity(self.root)
                except OSError:
                    directory["error"] = "数据盘不可用，请检查连接和磁盘权限。"
            if self.rig.clip and not capacity["enough"] and not directory["error"]:
                self._stop()
                self.notice = "可用空间不足，已提前停止录制。请等待文件校验。"
            return {
                **self.rig.status(),
                "theme": self.theme,
                "notice": self.notice,
                "capacity": capacity,
                "storage": directory,
                "last_archive": self.last_archive,
                "runtime": self.runtime,
                "updates": self.updates.snapshot(),
                "feedback": self.feedback,
                "current": self.current,
                "rois": self.rois.copy(),
                "sync": self.review,
                "history": {} if directory["error"] else self.library.recordings,
                "exports": {} if directory["error"] else self.library.exports,
                "result": self.result,
                "motion_rig": self.motion_rig,
                "motion_placement": self.motion.get("placement") if self.motion else None,
                "completed": self.completed.copy(),
                "job": self.job.copy() if self.job else None,
                "calibration": self.calibration.status(offline=bool(directory["error"])),
                "lens_takes": [] if directory["error"] else self.library.lens_takes,
                "inventory": inventory(self.devices, self.bindings, self.rig.simulate),
            }

    def _switch_storage(self, directory):
        if self.rig.views:
            raise ValueError("请先关闭预览再切换数据目录")
        root = self.storage.prepare(directory)
        library = Library(root, self.rig.simulate)
        calibration = SetupRig(root)
        self.storage.select(root)
        self.root, self.library, self.calibration = root, library, calibration
        self.takes = library.takes
        self.current = self.motion = self.review = self.motion_rig = self.result = None
        self.completed.clear()
        self.rois.clear()
        self.notice = "已切换数据目录，原目录中的文件保持不变。"

    def _archive(self, directory, selected):
        self.cancel.clear()
        self.last_archive = None

        def progress(label):
            if self.cancel.is_set():
                raise Cancelled("归档已取消，原片和已有归档保持不变。")
            with self.lock:
                self.job["label"] = label

        def done(report):
            self.last_archive = report
            self.notice = f"已逐文件回读校验 {report['files']} 个文件。归档位置为 {report['path']}"

        self._run_job(
            "archive",
            "归档本地数据",
            lambda: archive(self.library, self.calibration, directory, selected, progress),
            done,
        )

    def _components(self, message):
        operation = message.get("operation")
        group = message.get("group")
        device = message.get("device", "cpu")
        directory = message.get("directory")
        anatomy = message.get("anatomy") is True
        if operation not in ("verify", "prepare") or device not in ("cpu", "cuda"):
            raise ValueError("请选择组件或推理设备")
        if operation == "prepare":
            if group == "bundle":
                if not isinstance(directory, str) or not directory or message.get("download"):
                    raise ValueError("请选择离线包文件夹。")
            elif not isinstance(group, str) or group not in self.runtime["modules"]:
                raise ValueError("该组件不适用于当前版本")
            if directory is None and message.get("download") is not True:
                raise ValueError("请明确选择下载或离线导入")
        self.cancel.clear()

        def progress(label):
            if self.cancel.is_set():
                raise Cancelled("已取消准备组件，已校验文件保留。")
            with self.lock:
                self.job["label"] = label

        def done(report):
            self.runtime = report
            if operation == "prepare":
                self.notice = "组件校验完成。"
                if report.get("imported"):
                    self.notice = f"已校验 {len(report['imported'])} 组离线组件。"

        self._run_job(
            "components",
            "运行环境与模型",
            lambda: runtime.manage(operation, group, directory, device, anatomy, progress),
            done,
        )

    def _run_job(self, kind, label, operation, publish):
        """Keep controls responsive while closing, checking or processing long videos."""
        if self.job:
            raise ValueError("请等待当前任务完成")
        self.job = {"kind": kind, "label": label}
        self.notice = ""
        self.feedback = None

        def run():
            failed = False
            try:
                result = operation()
                with self.lock:
                    publish(result)
            except Exception as exc:  # noqa: BLE001 - surface background failures to the operator
                failed = not isinstance(exc, Cancelled)
                text = str(exc) or type(exc).__name__
                if isinstance(exc, MissingAsset):
                    text = exc.hint
                elif failed:
                    text = f"{label}失败，{text}"
                # A cancelled import can still have completed independent groups.
                refreshed = None
                if kind == "components" or isinstance(exc, MissingAsset):
                    refreshed = runtime.inventory(verify=failed)
                with self.lock:
                    if refreshed:
                        self.runtime = refreshed
                    self.notice = text
            finally:
                with self.lock:
                    if kind in ("components", "archive"):
                        self.feedback = {"kind": kind, "message": self.notice, "failed": failed}
                    self.job = None

        self.thread = threading.Thread(target=run, name=kind)
        self.thread.start()

    def _load_lens_take(self, message):
        root = self.library.lens_take(message.get("name"))
        square = message.get("square_mm")
        supplement = message.get("supplement")
        identity = self.rig.identity() if self.rig.views else None
        self.calibration.validate("intrinsics", square, identity, supplement)

        def progress(label):
            with self.lock:
                self.job["label"] = label

        def accept(result):
            if result.metadata["simulated"] is not self.rig.simulate:
                raise ValueError("不可混用真实与模拟片段")
            self.calibration.begin("intrinsics", square, supplement)
            self.calibration.accept("intrinsics", result)

        self._run_job(
            "verify",
            "校验并重算历史镜头录像",
            lambda: self.calibration.collect(root, square, supplement, progress, identity),
            accept,
        )

    def _start(
        self,
        stage,
        trial,
        square_mm,
        use_led=False,
        confirmed=False,
        supplement=None,
        auto_floor=False,
    ):
        if not isinstance(trial, str) or len(trial) > 50:
            raise ValueError("试次名称最多 50 字")
        trial = trial.strip() or "动作"
        if self.rig.clip:
            raise ValueError("请先停止录制")
        if stage in ("intrinsics", "floor"):
            self.calibration.validate(stage, square_mm, self.rig.identity(), supplement)
        # Only a server-generated ID is ever used as a directory component.
        directory = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        profile = self.calibration.path if stage == "motion" else None
        if type(use_led) is not bool:
            raise ValueError("请选择无 LED 或 LED 闪光对时。")
        if stage == "motion" and use_led and set(self.rois) != set(NAMES):
            raise ValueError("请选择四路 LED 位置，或切换到无 LED 模式。")
        preflight = (
            self.calibration.check_placement(self.rig, confirmed=confirmed) if profile else None
        )
        self.rig.start(
            self.takes / directory,
            stage,
            trial=trial,
            rois=self.rois.copy() if stage == "motion" and use_led else None,
            rig_sha256=self.calibration.digest if profile else None,
            lens_square_mm=square_mm,
            lens_seed=self.calibration.draft.observations
            if stage == "intrinsics" and supplement
            else None,
            background=self.calibration.background if profile else None,
            preflight=preflight,
        )
        if stage in ("intrinsics", "floor"):
            self.calibration.begin(stage, square_mm, supplement)
        if stage == "floor" and auto_floor:
            # Finalize even when the preview window is minimized and its timers pause.
            self.floor_timer = threading.Timer(3, self._finish_floor, args=(self.rig.clip,))
            self.floor_timer.daemon = True
            self.floor_timer.start()
        if stage == "motion":
            self.motion = self.review = None
            self.motion_rig = profile.name if profile else None
            self.result = None
        self.current = {"id": directory, "stage": stage, "trial": trial}
        self.completed.pop(stage, None)
        self.notice = ""

    def _finish_floor(self, clip):
        with self.lock:
            if clip is not None and self.rig.clip is clip:
                try:
                    self._stop()
                except (RuntimeError, ValueError) as exc:
                    self.notice = str(exc)

    def _stop(self):
        clip = self.rig.detach()
        if self.floor_timer:
            self.floor_timer.cancel()
            self.floor_timer = None

        def progress(label):
            with self.lock:
                if self.job:
                    self.job["label"] = label

        def process():
            info = clip.finish()
            result = (
                self.calibration.compute(clip, progress=progress)
                if clip.stage != "motion"
                else review_take(clip.root, info)
            )
            return info, result

        def saved(result):
            info, fit = result
            if clip.stage == "motion":
                self.motion = info
                self.review = fit
                if info.get("placement", {}).get("state") == "moved":
                    self.notice = "原片已保存。" + info["placement"]["message"]
                    self.calibration.placement = info["placement"]
                self.library.refresh()
            else:
                self.calibration.accept(clip.stage, fit)
                if clip.stage == "intrinsics":
                    self.library.refresh()
            self.completed[clip.stage] = {
                "id": clip.root.name,
                "trial": info["trial"],
                "streams": info["streams"],
                "modes": info["modes"],
            }
            self.current = None

        label = {
            "intrinsics": "校验录像并计算内参",
            "floor": "校验地面角点与外参",
            "motion": "校验四路文件和时间戳",
        }
        self._run_job("verify", label[clip.stage], process, saved)

    def motion_root(self):
        if self.motion is None or "motion" not in self.completed:
            raise ValueError("请先完成一次动作录制")
        return self.takes / self.completed["motion"]["id"]

    def still(self, name, index):
        with self.lock:
            if name not in NAMES:
                raise ValueError("未知机位")
            path = self.motion_root() / name / "motion.mkv"
        return recorded_frame(path, index)

    def _correct(self, indices, *, host=False):
        root = self.motion_root()
        if host:
            report = review_host(root, self.motion, self.review)
            if not report["timing"]:
                raise ValueError(report["automatic"]["errors"]["sync"])
        else:
            report = correct_frames(root, self.motion, self.review, indices)
        path = root / datetime.now().strftime("%Y%m%d-%H%M%S-%f.sync.json")
        with path.open("x", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, allow_nan=False, indent=2)
        self.review = report
        self.result = None
        self.notice = ""

    def _open_take(self, name):
        def saved(pair):
            info, review = pair
            self.motion, self.review = info, review
            self.completed["motion"] = {
                "id": name,
                "trial": info.get("trial") or "动作",
                "streams": info["streams"],
                "modes": info["modes"],
            }
            self.result = None
            self.motion_rig = next(
                (
                    p
                    for p in self.calibration.saved
                    if fingerprint(self.calibration.root / p) == info.get("rig_sha256")
                ),
                None,
            )

        self._run_job("open", "复核历史原片", lambda: self.library.take(name), saved)

    def _solve(self, message):
        demo = message.get("demo") is True
        if not demo:
            root = self.motion_root()
            profile = self.motion_rig
            if self.motion.get("placement", {}).get("state") == "moved":
                raise ValueError("本次录像的机位已偏移，原片保留。请重新标定后录制。")
            if not self.review or not self.review["timing"]:
                raise ValueError("录像尚未对时。请先打开对时复核，选择电脑时间或逐帧指定事件。")
            if profile not in self.calibration.saved:
                raise ValueError("缺少本次录制对应的标定，请在完成标定后重新录制。")
        if not self.rig.capacity(self.root)["enough"]:
            raise ValueError("磁盘空间不足，请释放空间再解析")
        self.cancel.clear()
        name = datetime.now().strftime("%Y%m%d-%H%M%S-%f")

        def update(label):
            with self.lock:
                if self.job and not self.cancel.is_set():
                    self.job["label"] = label

        def run():
            start_time = perf_counter()
            if demo:
                inputs = public_inputs()
            else:
                inputs = local_inputs(
                    root, self.calibration.root / profile, review=self.review, expected=self.motion
                )
            return process(
                inputs,
                self.library.results / name,
                device=message.get("device", "cuda"),
                anatomy=message.get("anatomy") is True,
                flip=message.get("flip") is True,
                reconstruction=message.get("reconstruction", "joint"),
                motion_sync=message.get("motion_sync", True) is True,
                progress=update,
                cancelled=self.cancel.is_set,
                started=start_time,
            )

        def done(metrics):
            self.library.refresh()
            self.result = {"id": name, "metrics": metrics}

        self._run_job("solve", "核验解析输入", run, done)

    def _theme(self, theme):
        if theme not in ("system", "light", "dark"):
            raise ValueError("Unknown appearance")
        self.theme = theme
        try:
            self.preferences.write_text(json.dumps({"theme": theme}), encoding="utf-8")
        except OSError:
            self.notice = "无法保存外观偏好，本次会话仍可使用。"

    def _phone(self, op, message):
        if self.rig.simulate:
            raise ValueError("模拟模式不连接手机，请使用正式版。")
        if self.rig.views:
            raise ValueError("请先关闭预览，再更改手机来源。")
        phones = self.rig.phones
        if op == "phone-scan":
            try:
                found = discover_phones()
            except OSError as exc:
                raise ValueError("搜索失败，请确认网络或手动填写手机 IP。") from exc
            for phone in found:
                if phone.id not in phones and len(phones) < 32:
                    phones[phone.id] = phone.restore(self.phone_settings.get(phone.id))
            self.notice = f"本次发现 {len(found)} 台 rng-lens 手机"
        elif op == "phone-add":
            phone = Phone.at(message.get("ip"))
            if phone.id not in phones and len(phones) >= 32:
                raise ValueError("请先移除不用的手机地址。")
            phones.setdefault(phone.id, phone.restore(self.phone_settings.get(phone.id)))
            self.notice = ""
        else:
            key = message.get("id")
            if not isinstance(key, str) or key not in phones:
                raise ValueError("请先添加或选择手机。")
            if op == "phone-inspect":
                try:
                    phones[key] = inspect_phone(phones[key])
                except OSError as exc:
                    raise ValueError(
                        "手机连接失败，请检查同一 Wi-Fi、IP 和手机端 rng-lens。"
                    ) from exc
            elif op == "phone-remove":
                del phones[key]
                self.phone_settings.pop(key, None)
            else:
                phone = phones[key].configured(
                    message.get("codec"), message.get("rotation"), message.get("lens")
                )
                phones[key] = phone
                self.phone_settings[key] = {
                    "codec": phone.codec,
                    "rotation": phone.rotation,
                    "lens": phone.lens,
                }
            self.notice = ""
            if op in ("phone-config", "phone-remove"):
                try:
                    tmp = self.phone_file.with_suffix(".pending")
                    tmp.write_text(json.dumps(self.phone_settings), encoding="utf-8")
                    tmp.replace(self.phone_file)
                except OSError:
                    self.notice = "无法保存手机设置，本次会话仍可使用。"
        self.devices = [d for d in self.devices if not isinstance(d, Phone)] + list(phones.values())

    def action(self, message):
        with self.lock:
            op = message.get("op")
            if self.job and op not in (
                "theme",
                "exit",
                "leave",
                "cancel-solve",
                "cancel-archive",
                "cancel-components",
            ):
                raise ValueError("请等待当前任务完成")
            if self.rig.clip and op not in (
                "theme",
                "stop",
                "cancel-recording",
                "leave",
                "exit",
                "pulse",
            ):
                raise ValueError("录制中，已锁定机位和设置")
            if (
                op
                in (
                    "start",
                    "save-rig",
                    "solve",
                    "correct",
                    "use-host-time",
                    "archive",
                    "use-rig",
                    "load-lens-take",
                    "open-take",
                    "open-output",
                )
                and not self.storage.available()
            ):
                raise ValueError("数据盘不可用，请检查设置中的数据目录。")
            if op == "check-updates":
                self.updates.check()
            elif op == "auto-updates":
                self.updates.set_enabled(message.get("enabled"))
            elif op == "open-update":
                self.updates.open_release()
            elif op == "components":
                self._components(message)
            elif op == "cancel-components":
                if not self.job or self.job["kind"] != "components":
                    raise ValueError("没有正在准备的组件")
                self.cancel.set()
                self.job["label"] = "正在取消，请等待当前文件停止读取"
            elif op == "set-storage":
                self._switch_storage(message.get("directory", ""))
            elif op == "archive":
                self._archive(message.get("directory"), message.get("name"))
            elif op == "cancel-archive":
                if not self.job or self.job["kind"] != "archive":
                    raise ValueError("没有正在进行的归档")
                self.cancel.set()
            elif op == "open-storage":
                target = self.root if self.storage.available() else None
                if os.name != "nt" or target is None:
                    raise ValueError("当前数据目录不可用")
                os.startfile(target)
            elif op == "theme":
                self._theme(message.get("value"))
            elif op in ("phone-scan", "phone-add", "phone-remove", "phone-inspect", "phone-config"):
                self._phone(op, message)
            elif op == "rescan":
                if self.rig.views:
                    raise ValueError("请先关闭预览再扫描设备")
                self.devices = self.rig.enumerate()
                self.notice = ""
            elif op == "connect":
                mapping = message.get("bindings")
                if not isinstance(mapping, dict):
                    raise ValueError("请选择摄像头")
                self.rig.connect(mapping)
                try:
                    self.devices = [v.device for v in self.rig.views.values()] + [
                        d for d in self.devices if d.id not in mapping.values()
                    ]
                    save_bindings(mapping, self.devices, self.rig.simulate)
                    self.rois.clear()
                    self.bindings = mapping
                    draft = self.calibration.draft
                    self.calibration.reset()
                    if draft and draft.metadata["devices"] == mapping:
                        self.calibration.accept("intrinsics", draft)
                        self.calibration.squares["intrinsics"] = draft.metadata["lens_square_mm"]
                    self.notice = ""
                except Exception:
                    self.rig.close()
                    raise
            elif op == "control":
                self.rig.set(message.get("slot"), message.get("key"), message.get("value"))
            elif op == "mark":
                name, point = message.get("slot"), message.get("point")
                if name not in NAMES or not valid_pixel(point):
                    raise ValueError("请在有效预览内选择 LED")
                self.rig.latest(name)
                self.rois[name] = point
            elif op == "pulse":
                self.rig.pulse()
            elif op == "correct":
                self._correct(message.get("frames"))
            elif op == "use-host-time":
                self._correct(None, host=True)
            elif op == "open-take":
                self._open_take(message.get("name"))
            elif op == "load-lens-take":
                self._load_lens_take(message)
            elif op == "solve":
                self._solve(message)
            elif op == "cancel-solve":
                if not self.job or self.job["kind"] != "solve":
                    raise ValueError("没有正在解析的试次")
                self.cancel.set()
                self.job["label"] = "正在取消，请稍候"
            elif op == "open-output":
                folder = self.library.output(message.get("name"))
                if os.name != "nt":
                    raise ValueError("请在项目本地结果目录中查看文件")
                os.startfile(folder)
            elif op == "start":
                self._start(
                    message.get("stage"),
                    message.get("trial", ""),
                    message.get("square_mm"),
                    message.get("use_led", False),
                    message.get("placement_confirmed") is True,
                    message.get("supplement"),
                    message.get("auto_floor") is True,
                )
            elif op == "scene":
                if message.get("stage") not in ("intrinsics", "floor", "motion"):
                    raise ValueError("未知场景")
                self.rig.scene(message["stage"])
            elif op == "save-rig":
                self.calibration.save(self.rig)
                self.calibration.check_placement(self.rig)
                self.notice = ""
            elif op == "use-rig":
                self.calibration.restore(message.get("name"), self.rig)
                self.calibration.check_placement(self.rig)
                self.notice = ""
            elif op == "check-placement":
                self.calibration.check_placement(self.rig)
                self.notice = ""
            elif op == "stop":
                self._stop()
            elif op == "cancel-recording":
                self.rig.cancel()
                self.current = None
                self.rois.clear()
                self.calibration.reset()
                self.motion_rig = None
                self.notice = (
                    "录制已取消，设备已释放。未完成片段保留在本地。重录前请重新连接并核对标定。"
                )
            elif op in ("disconnect", "exit", "leave"):
                if op == "disconnect" and self.rig.clip:
                    raise ValueError("请先停止录制")
                self.rig.close()
            else:
                raise ValueError("无效操作")
            return self.snapshot()

    def close(self):
        self.cancel.set()
        with self.lock:
            self.rig.close()
        if self.thread:
            self.thread.join()


class OperatorServer(ThreadingHTTPServer):
    """A fresh capability in the launch fragment never enters URLs sent to the server."""

    daemon_threads = True
    request_queue_size = 32

    def __init__(self, station, *, check_updates=False):
        self.station = station
        self.token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.host}"
        self.next_check = 0.0 if check_updates and not station.rig.simulate else None

    def service_actions(self):
        # The server loop already runs while the UI is open. Avoid a second timer
        # thread and keep even the initial network check off the startup path.
        if self.next_check is None or monotonic() < self.next_check:
            return
        self.next_check = monotonic() + 60
        if not self.station.job and not self.station.rig.views and not self.station.rig.clip:
            self.station.updates.check(automatic=True)

    def server_close(self):
        self.token = None
        super().server_close()
        self.station.close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 5

    def log_message(self, *_):
        # Never log local data, identifiers or access capabilities.
        pass

    def _authorized(self):
        if self.headers.get("Host") != self.server.host:
            return False
        if self.headers.get("Origin", self.server.origin) != self.server.origin:
            return False
        if self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
            return False
        if self.command == "GET" and (
            self.path in STATIC or self.path in ("/player.js", "/player.css")
        ):
            return True
        token = self.server.token
        return token is not None and secrets.compare_digest(
            self.headers.get("X-Motion-Session", "").encode(), token.encode()
        )

    def _send(self, content, mime="application/json; charset=utf-8", status=200, **headers):
        stream = hasattr(content, "read")
        if stream:
            length = content.tell()
            content.seek(0)
        else:
            data = (
                content
                if isinstance(content, bytes)
                else json.dumps(
                    content, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                ).encode("utf-8")
            )
            length = len(data)
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; frame-ancestors 'none'; "
            "script-src 'self'; style-src 'self'; img-src 'self' blob: data:; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'",
        )
        for key, value in headers.items():
            self.send_header(key, str(value))
        self.end_headers()
        if stream:
            shutil.copyfileobj(content, self.wfile, length=256 * 1024)
        else:
            self.wfile.write(data)

    def _dispatch(self):
        # Consume a bounded payload before returning 403. On Windows closing a socket
        # with unread POST data can reset the connection before the client sees it.
        data = b""
        if self.command == "POST":
            length = int(self.headers.get("Content-Length", "-1"))
            if 0 < length <= 32768:
                data = self.rfile.read(length)
            else:
                self.close_connection = True
        if not self._authorized():
            self._send({"error": "会话无效，请从本机启动链接重新进入"}, status=403)
            return
        station = self.server.station
        path = urlsplit(self.path).path
        if self.command == "GET":
            if path == "/player.js":
                self._send(player_script().encode(), "text/javascript; charset=utf-8")
                return
            if path == "/player.css":
                self._send((UI / "player.css").read_bytes(), "text/css; charset=utf-8")
                return
            if path == "/api/player-template":
                self._send((UI / "player.html").read_bytes(), "text/plain; charset=utf-8")
                return
            for model in SKELETONS.values():
                if path == "/api/" + model.name:
                    self._send(model.read_bytes(), "model/gltf-binary")
                    return
            if path.startswith("/api/result/"):
                self._send(station.library.payload(path.removeprefix("/api/result/")))
                return
            if path.startswith("/api/bundle/"):
                with TemporaryFile(dir=station.library.results) as archive:
                    station.library.archive(path.removeprefix("/api/bundle/"), archive)
                    self._send(archive, "application/zip")
                return
            if path in STATIC:
                file, mime = STATIC[path]
                self._send((WEB / file).read_bytes(), mime)
                return
            if path == "/api/status":
                self._send(station.snapshot())
                return
            if path in ("/api/board/A3", "/api/board/A1"):
                self._send(board_svg(floor=path.endswith("A1")).encode(), "image/svg+xml")
                return
            if path.startswith("/api/still/"):
                query = parse_qs(urlsplit(self.path).query)
                timestamp, image = station.still(
                    path.removeprefix("/api/still/"), int(query["frame"][0])
                )
                self._send(image, "image/jpeg", **{"X-Source-Seconds": timestamp})
                return
            if path.startswith("/api/preview/") and (name := path[13:]) in NAMES:
                try:
                    raw, stamp = station.rig.latest(name)
                    image = station.rig.preview_image(name, raw)
                    meta = {}
                    detection = urlsplit(self.path).query
                    if detection in ("board", "floor"):
                        clip = station.rig.clip
                        if clip and clip.sweep:
                            hint = clip.sweep.lanes[name].status
                            lag = stamp - hint.get("source_ns", 0)
                            overlay = hint["outline"] if 0 <= lag < 250_000_000 else None
                        else:
                            floor = detection == "floor"
                            overlay = board_outline(
                                raw,
                                station.calibration.parameters(name) if floor else None,
                                floor_slot=name if floor else None,
                            )
                            if overlay and floor:
                                overlay["stamp"] = str(stamp)
                        meta["X-Board"] = json.dumps(overlay)
                except ValueError:
                    # A request can be in flight when the operator closes all previews.
                    self._send(b"", "image/jpeg", 204)
                else:
                    self._send(image, "image/jpeg", **meta)
                return
        elif path == "/api/folder":
            if not data or self.headers.get_content_type() != "application/json":
                raise ValueError("Expected a directory request")
            if station.job or station.rig.clip:
                raise ValueError("请等待当前任务完成")
            self._send({"directory": pick_directory()})
            return
        elif path == "/api/action":
            if not data or self.headers.get_content_type() != "application/json":
                raise ValueError("Expected a JSON action")
            request = json.loads(data)
            if not isinstance(request, dict):
                raise ValueError("Expected an action")
            reply = station.action(request)
            if request["op"] == "exit":
                self.close_connection = True
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            self._send(reply)
            return
        self._send({"error": "Unknown endpoint"}, status=404)

    def do_GET(self):
        try:
            self._dispatch()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            self._send({"error": str(exc)}, status=400)

    do_POST = do_GET


def launch(*, simulate=False, browser=True):
    root = Path(".local") / ("studio-simulated" if simulate else "studio")
    with OperatorServer(Station(root, simulate), check_updates=True) as server:
        url = f"{server.origin}/#{server.token}"
        print(
            "MotionCapture | " + ("模拟设备" if simulate else "本机相机") + " | Ctrl+C 退出",
            flush=True,
        )
        if not browser or not webbrowser.open(url):
            print(url, flush=True)
        try:
            server.serve_forever(poll_interval=0.2)
        except KeyboardInterrupt:
            pass
