"""Keep an operator's candidate calibration separate from the last saved rig."""

import math
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from .calibration import (
    LensSet,
    fit_usb_floor,
    load_usb_rig,
    require_same_rig,
    reuse_lenses,
    save_rig,
)
from .layout import NAMES
from .placement import compare, summarize
from .sweep import collect_lenses


class SetupRig:
    def __init__(self, root):
        self.root = Path(root) / "calibration"
        self.root.mkdir(exist_ok=True)
        self.reset()

    def reset(self):
        self.draft = None
        self.supplement = None
        self.lenses = None
        self.candidate = None
        self.path = None
        self.digest = None
        self.placement = None
        self.squares = {"intrinsics": 45, "floor": 90}

    @property
    def saved(self):
        return [
            p.name
            for p in sorted(self.root.glob("*.rig.json"), reverse=True)
            if p.is_file() and p.resolve().parent == self.root.resolve()
        ]

    def status(self, *, offline=False):
        if self.candidate:
            reports = self.candidate[1]["reports"]
        elif self.lenses:
            reports = {name: lens.report for name, lens in self.lenses.lenses.items()}
        elif self.draft:
            reports = {name: lens.report for name, lens in self.draft.lenses.items()}
        else:
            reports = {}
        return {
            "lens": self.lenses is not None,
            "partial": self.draft.summary() if self.draft else {},
            "sources": self.draft.sources if self.draft else (),
            "supplement": self.supplement,
            "floor": self.candidate is not None,
            "reports": reports,
            "squares": self.squares.copy(),
            "saved": [] if offline else self.saved,
            "active": self.path.name if self.path else None,
            "placement": self.placement if self.path else None,
        }

    def validate(self, stage, square_mm, identity, supplement=None):
        if type(square_mm) not in (int, float) or not math.isfinite(square_mm) or square_mm <= 0:
            raise ValueError("请填写实测格长，单位为 mm")
        if supplement is not None:
            if stage != "intrinsics" or not self.draft or supplement not in (*NAMES, "missing"):
                raise ValueError("请选择需要补拍的镜头")
            if supplement == "missing" and not self.draft.errors:
                raise ValueError("四路均已通过，请单独选择要补拍的机位")
            if square_mm != self.draft.metadata["lens_square_mm"]:
                raise ValueError("补拍须沿用相同的实测格长")
            if identity:
                require_same_rig(self.draft.metadata, identity)
        if stage == "floor":
            if not self.lenses:
                raise ValueError("请先完成镜头标定")
            require_same_rig(self.lenses.metadata, identity)
        elif stage != "intrinsics":
            raise ValueError("未知标定步骤")

    def begin(self, stage, square_mm, supplement):
        self.supplement = supplement
        if stage == "intrinsics" and not supplement:
            self.draft = self.lenses = None
        self.path = self.candidate = None
        self.digest = None
        self.placement = None
        self.squares[stage] = square_mm

    def collect(self, root, square_mm, supplement, progress, identity=None):
        return collect_lenses(
            root,
            square_mm,
            progress,
            self.draft if supplement else None,
            supplement if supplement in NAMES else None,
            identity,
        )

    def compute(self, clip, *, progress=None):
        if clip.stage == "intrinsics":
            return self.collect(clip.root, self.squares[clip.stage], self.supplement, progress)
        return fit_usb_floor(self.lenses, clip.root, self.squares[clip.stage])

    def accept(self, stage, result):
        if stage == "intrinsics":
            self.draft = result
            self.supplement = None
            self.lenses = LensSet(result.lenses, result.metadata) if not result.errors else None
        else:
            self.candidate = result

    def save(self, rig):
        if not self.candidate or self.path:
            raise ValueError("请完成镜头与地面标定后再保存")
        cameras, usb = self.candidate
        require_same_rig(usb, rig.identity())
        if tuple(c.name for c in cameras) != NAMES:
            raise ValueError("缺少标定机位")
        path = self.root / datetime.now().strftime("%Y%m%d-%H%M%S-%f.rig.json")
        pending = path.with_suffix(".pending")
        save_rig(pending, cameras, usb=usb)
        load_usb_rig(pending, rig.identity())
        pending.rename(path)
        self.digest = sha256(path.read_bytes()).hexdigest()
        self.path = path
        self.placement = None

    def restore(self, name, rig):
        if name not in self.saved:
            raise ValueError("未找到本机标定文件")
        path = self.root / name
        digest = sha256(path.read_bytes()).hexdigest()
        cameras, usb = load_usb_rig(path, rig.identity())
        self.draft = self.supplement = None
        self.lenses = reuse_lenses(cameras, usb)
        self.candidate = (cameras, usb)
        self.path = path
        self.digest = digest
        self.placement = None
        self.squares = {"intrinsics": usb["lens_square_mm"], "floor": usb["floor_square_mm"]}

    @property
    def background(self):
        if self.path is None or self.candidate[1]["simulated"]:
            return None
        references = self.candidate[1].get("background")
        return references if isinstance(references, dict) else {}

    def check_placement(self, rig, *, confirmed=None):
        if self.path is None:
            return None
        if not self.path.is_file() or sha256(self.path.read_bytes()).hexdigest() != self.digest:
            raise ValueError("已载入的标定文件发生变化，请重新载入并检查")
        require_same_rig(self.candidate[1], rig.identity())
        refs = self.background
        if refs is None:
            return None
        views = {n: compare(refs.get(n), rig.latest(n)[0]) for n in NAMES}
        self.placement = summarize(views)
        if confirmed is not None:
            if self.placement["state"] == "moved":
                raise ValueError(self.placement["message"])
            if self.placement["state"] == "unknown":
                if confirmed is not True:
                    raise ValueError(self.placement["message"] + " 请人工核实后再开始录制。")
                self.placement["operator_confirmed"] = True
        return self.placement

    def parameters(self, name):
        return self.lenses.lenses[name].parameters if self.lenses else None
