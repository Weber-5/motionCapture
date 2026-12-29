"use strict";

let step = "connect",
  profileKey = "",
  calibrationId = "";
const squares = { intrinsics: "45", floor: "90" };
let lensHistoryKey = "", autoFloor = false, floorEpoch = 0;
const stableFloor = new Map();
function armFloor(enabled) {
  autoFloor = enabled;
  floorEpoch++;
  stableFloor.clear();
}
function observeFloor(name, board, epoch) {
  if (!autoFloor || epoch !== floorEpoch || step !== "floor" || page !== "equipment") return;
  const now = performance.now();
  const last = stableFloor.get(name);
  if (!board?.points || board.warning || document.hidden || document.querySelector("dialog[open]")) {
    stableFloor.delete(name);
    return;
  }
  if (last?.stamp === board.stamp) return;
  const movement = [];
  for (const [key, [x, y]] of Object.entries(board.points)) {
    const ref = last?.points[key];
    if (ref) movement.push(Math.hypot(x - ref[0], y - ref[1]));
  }
  movement.sort((a, b) => a - b);
  const steady = last && now - last.seen < 800 && movement.length >= 8 &&
    movement[Math.floor(movement.length / 2)] <= 3;
  stableFloor.set(name, {
    stamp: board.stamp, seen: now, since: steady ? last.since : now,
    points: steady ? last.points : board.points,
  });
  if (stableSlots(now).length !== 4 || zoomed() || active || !state.ready || state.recording ||
      state.job || !state.capacity.enough || !$("square").checkValidity() ||
      document.activeElement === $("square")) return;
  armFloor(false);
  act("start", { stage: "floor", trial: "地面标定", square_mm: $("square").valueAsNumber, auto_floor: true });
}
function stableSlots(now) {
  return slots.filter((name) => {
    const frame = stableFloor.get(name);
    return frame && now - frame.seen < 800 && now - frame.since >= 1500;
  });
}

function updateSweep(tile, ok) {
  const live = state.sweep?.[tile.name];
  tile.sweep.hidden = !(ok && live);
  if (!tile.sweep.hidden) {
    tile.corners.hidden = true;
    const angle = live.tilt == null ? "待估计" : live.tilt.toFixed(1) + "°";
    tile.cells.forEach((cell, i) => cell.classList.toggle("seen", live.covered.includes(i)));
    tile.sweep.querySelector("strong").textContent =
      "有效视图 " + live.views + "　覆盖 " + live.covered.length + "/9　倾角 " + angle;
    tile.sweep.querySelector("span").textContent = live.hint;
    tile.sweep.classList.toggle("enough", !live.attention && live.views >= 12 && live.tilt >= 15);
    const mode = state.calibration.supplement;
    const prior = state.calibration.partial[tile.name];
    if (mode && (mode === "missing" ? prior?.passed : mode !== tile.name)) {
      tile.sweep.querySelector("strong").textContent = "已保留 " + prior.views + " 个视图";
      tile.sweep.querySelector("span").textContent = "本次无需拍摄此机位";
      tile.sweep.classList.add("enough");
    }
  }
}

function lensControls(info, floor, draft, busy) {
  const { calibration: cal, ready, recording } = info;
  const historyKey = JSON.stringify(info.lens_takes);
  if (lensHistoryKey !== historyKey) {
    $("lens-take").replaceChildren(...info.lens_takes.map((id) =>
      new Option(id.replace(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})-\d+$/, "$1-$2-$3 $4:$5:$6"), id)));
    lensHistoryKey = historyKey;
  }
  $("lens-history").hidden = floor || !info.lens_takes.length || !!recording;
  const adding = draft && !cal.sources.includes($("lens-take").value);
  $("load-lens").textContent = adding ? (cal.lens ? "补入 " + selected.slice(-2) : "补入缺失机位") : "重算录像";
  $("load-lens").disabled = $("lens-take").disabled = busy || (!ready && Object.keys(info.views).length > 0);
  $("lens-progress").hidden = !draft;
  if (draft) {
    for (const name of slots) {
      const lane = cal.partial[name];
      let b = $("progress-" + name);
      if (!b) {
        b = make("button");
        b.id = "progress-" + name;
        b.onclick = () => select(name);
        $("lens-progress").append(b);
      }
      b.textContent = name.slice(-2) + " · " + lane.views + " 个 " + (lane.passed ? "✓" : "待补");
      b.title = lane.error || "镜头标定通过";
      b.classList.toggle("ok", lane.passed);
      b.setAttribute("aria-pressed", name === selected);
    }
  }
  const changedLens = draft && cal.squares.intrinsics !== Number(squares.intrinsics);
  $("supplement").hidden = !draft || busy;
  $("supplement").classList.toggle("primary", !cal.lens);
  $("supplement").textContent = cal.lens ? "补拍 " + cameras.get(selected).label : "补拍未通过机位";
  $("supplement").disabled = !ready || !info.capacity.enough || changedLens;
  return changedLens;
}
$("lens-take").onchange = () => calibrationPanel(state);

function selectStep(next) {
  if (state.recording || state.job) return;
  if (next === "floor" && !state.calibration.lens) {
    $("paper").value = "A3";
    return fail(Error("请先用 A3 板完成镜头标定，或载入已保存的标定。"));
  }
  step = next;
  armFloor(next === "floor" && !state.calibration.floor);
  if (autoFloor && zoomed()) setZoom(selected);
  if (next !== "connect") $("square").value = squares[next];
  error = "";
  render(state);
  if (state.simulated && next !== "connect") act("scene", { stage: next });
}
for (const s of ["connect", "intrinsics", "floor"]) $("step-" + s).onclick = () => selectStep(s);
$("paper").onchange = (e) => selectStep(e.target.value === "A3" ? "intrinsics" : "floor");
$("square").oninput = (e) => {
  if (autoFloor) armFloor(true);
  squares[step] = e.target.value;
  calibrationPanel(state);
};
$("square").onkeydown = (e) => {
  if (e.key === "Enter" && e.target.reportValidity()) e.target.blur();
};
$("board-download").onclick = async () => {
  try {
    const paper = $("paper").value;
    const response = await request("board/" + paper);
    const a = make("a");
    a.href = URL.createObjectURL(await response.blob());
    a.download = "ChArUco-" + paper + "-" + (paper === "A3" ? "45" : "90") + "mm.svg";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  } catch (exc) {
    fail(exc);
  }
};
function supplementTarget() {
  return state.calibration.lens ? selected : "missing";
}
$("floor-auto").onclick = () => {
  armFloor(!autoFloor);
  if (autoFloor && zoomed()) setZoom(selected);
  calibrationPanel(state);
};
$("load-lens").onclick = () => {
  if (!$("square").reportValidity()) return;
  const name = $("lens-take").value;
  const adding = state.calibration.sources.length && !state.calibration.sources.includes(name);
  if (adding && !confirm("请确认镜头、焦距、裁切和实测格长未变。将按补拍方式合并所选录像。")) return;
  if (!adding && state.calibration.sources.length &&
      !confirm("从这段原片重新计算会替换本次临时进度，原片和已保存标定会保留。继续？")) return;
  act("load-lens-take", { name, square_mm: $("square").valueAsNumber,
    supplement: adding ? supplementTarget() : undefined });
};
$("supplement").onclick = () => {
  if (!$("square").reportValidity()) return;
  act("start", {stage: "intrinsics", square_mm: $("square").valueAsNumber,
    supplement: supplementTarget(), trial: "镜头补拍"});
};
$("board-record").onclick = () => {
  armFloor(false);
  if (state.recording) return act("stop");
  if (!$("square").reportValidity()) return;
  if (step === "intrinsics" && state.calibration.sources.length &&
      !confirm("重新拍摄会重置四路临时进度。如需保留已采集视图，请选择补拍。继续？")) return;
  act("start", {
    stage: step,
    square_mm: $("square").valueAsNumber,
    trial: step === "floor" ? "地面标定" : "镜头标定",
  });
};
$("save-rig").onclick = () => act("save-rig");
$("check-placement").onclick = () => act("check-placement");
$("use-rig").onclick = async () => {
  if (!confirm("请逐一遮挡镜头核对机位。支架移动后须重拍地面，镜头或工作模式变化须重拍内参。确定载入？"))
    return;
  if (await act("use-rig", { name: $("profiles").value })) selectStep("floor");
};
function showQuality() {
  if (!state?.calibration) return;
  const report = state.calibration.reports[selected];
  const rows = $("quality");
  rows.replaceChildren();
  const partial = state.calibration.partial[selected];
  if (partial?.error && step === "intrinsics" && !state.recording)
    rows.append(make("p", partial.error, "warning"));
  if (!report || step === "connect") return;
  const add = (name, value) => {
    const row = make("div", undefined, "row");
    row.append(make("span", name), make("strong", value));
    rows.append(row);
  };
  add("镜头 RMS", report.intrinsics_rms_px.toFixed(3) + " px");
  const check = state.calibration.placement?.views[selected];
  if (check) {
    add("背景复核", { stable: "未见明显位移", unknown: "待确认", moved: "可能已移动" }[check.state]);
    if (check.matches) add("匹配点 / 位移中位数", check.matches + " 个 · " + check.median_px + " px");
    if (check.reason) rows.append(make("p", check.reason, "warning"));
  }
  if (step === "intrinsics") {
    if (report.focal_spread_pct != null) add("分组重算焦距波动", report.focal_spread_pct + "%");
    add("最终拟合视图", report.views);
    add("最终倾角跨度", report.tilt_span_deg + "°");
    if (report.unique_views != null) {
      add("去重 / 覆盖区域", report.unique_views + " 个 · " + report.covered_cells.length + "/9");
      add("缓存 / 补算", report.cached_samples + " / " + report.computed_samples);
    }
  } else if (report.floor_views) {
    add("地面 RMS", report.floor_rms_px.toFixed(3) + " px");
    add("水平 / 垂直视角", report.horizontal_deg + "° / " + report.vertical_deg + "°");
    add("最小边缘余量", report.margin_px + " px");
    add("有效视图 / 角点", report.floor_views + " / " + report.floor_corners);
    rows.append(make("p", "镜头中心 (m)　" + report.center_m.join("，")));
    for (const msg of report.warnings) rows.append(make("p", msg, "warning"));
  }
}
function calibrationPanel(info) {
  const { calibration: cal, recording, job, ready } = info;
  const pairing = step === "connect",
    floor = step === "floor",
    busy = !!recording || !!job;
  const activeRig = cal.active;
  if (activeRig && activeRig !== calibrationId) {
    for (const s of ["intrinsics", "floor"]) squares[s] = String(cal.squares[s]);
    if (!pairing) $("square").value = squares[step];
  }
  calibrationId = activeRig;
  const key = JSON.stringify(cal.saved);
  if (profileKey !== key) {
    $("profiles").replaceChildren(...cal.saved.map((name) => new Option(name, name)));
    profileKey = key;
  }
  $("reuse").hidden = !cal.saved.length;
  $("use-rig").disabled = !ready || busy;
  const placement = cal.placement;
  const warning = placement && placement.state !== "stable";
  $("calibrated").textContent = !activeRig ? "未标定" : warning ?
    (placement.state === "moved" ? "标定失配" : "待复核") : "已标定";
  $("calibrated").classList.toggle("ok", !!activeRig && !warning);
  $("check-placement").hidden = !placement || !ready || busy || page === "playback";
  $("check-placement").title = placement?.message || "";
  $("step-intrinsics").classList.toggle("done", cal.lens);
  $("step-floor").classList.toggle("done", !!activeRig);
  for (const s of ["connect", "intrinsics", "floor"]) {
    const b = $("step-" + s);
    b.setAttribute("aria-current", s === step ? "step" : "false");
    b.disabled = busy || (s === "intrinsics" && !ready && !info.lens_takes.length) ||
      (s === "floor" && (!ready || !cal.lens));
  }
  $("pairing").hidden = !pairing;
  $("calibration").hidden = pairing;
  if (pairing) return;
  const draft = !floor && cal.sources.length > 0;
  const changedLens = lensControls(info, floor, draft, busy);
  $("floor-auto").hidden = !floor || busy;
  $("floor-auto").disabled = !ready;
  $("floor-auto").textContent = autoFloor ? "暂停自动拍摄" : "开启自动拍摄";
  $("paper").value = floor ? "A1" : "A3";
  $("paper").disabled = $("square").disabled = busy;
  $("board-download").textContent = "下载 " + $("paper").value + " 打印图案 · 100% 原尺寸";
  const skipped = Object.values(info.sweep || {}).reduce((total, lane) => total + lane.skipped, 0);
  $("instruction").textContent = recording === "intrinsics"
    ? Object.keys(info.sweep || {}).length
      ? "实时估计 · 九宫格显示角点覆盖。每路至少 12 个不同视图，倾角跨度 ≥ 15°。停止后复核最终结果。" +
        (skipped ? " 已保留原片，停止后补算 " + skipped + " 个采样帧。" : "")
      : "实时检测不可用，停止后将从原片计算。每路至少 12 个不同视图，倾角跨度 ≥ 15°。"
    : floor
    ? "A1 板上沿朝 01、02，中心对准原点。" + (autoFloor
      ? "四路稳定 1.5 秒后自动拍摄 3 秒，请保持静止。"
      : recording ? "请勿移动板或相机。" : "可开启自动拍摄，或手动拍摄约 3 秒。")
    : "收起地面板。向各镜头展示 A3 板，每次移动和倾斜后短暂停稳。每路至少 12 个视图，倾角跨度 ≥ 15°。";
  const fitted = floor ? cal.floor : cal.lens;
  const changed = fitted && cal.squares[step] !== Number(squares[step]);
  const warnings = Object.values(cal.reports).filter((r) => r.warnings?.length).length;
  $("calibration-progress").textContent = job
    ? job.label + "…"
    : recording
      ? "● 录制中　" + formatClock(info.elapsed)
      : changed
        ? "格长已修改，请重新拍摄以更新计算。"
        : !info.capacity.enough
          ? "空间不足，请释放磁盘空间。"
          : !fitted
            ? "等待拍摄"
            : !floor
              ? "镜头标定通过，请选择地面标定。"
              : (activeRig ? "已保存 · " + activeRig : "四路地面标定已完成，请检查后保存。") +
                (warnings ? "　" + warnings + " 路有提示，请逐一核对。" : "");
  if (!busy && floor && autoFloor && ready && info.capacity.enough) {
    const stable = stableSlots(performance.now());
    const waiting = slots.filter((name) => !stable.includes(name)).map((n) => n.slice(-2));
    $("calibration-progress").textContent = zoomed() ? "请还原四路画面以自动拍摄" :
      document.activeElement === $("square") ? "输入格长后按回车，继续自动拍摄" :
      "已稳定 " + stable.length + "/4　" + (waiting.length ? "等待 " + waiting.join("、") + " 识别并静止" : "即将拍摄");
  } else if (!busy && draft && !cal.lens) {
    const missing = slots.filter((n) => !cal.partial[n].passed).map((n) => n.slice(-2));
    $("calibration-progress").textContent = changedLens ? "补拍须沿用原实测格长。" :
      "已保留 " + cal.sources.length + " 段 · 请补拍 " + missing.join("、") +
      (ready ? "，点机位查看原因。" : "。请先连接原四路相机。");
  }
  $("board-record").textContent = recording ? "停止拍摄" : floor ? "手动拍摄" : draft ? "重新拍摄全部" : fitted ? "重新拍摄" : "开始拍摄";
  $("board-record").disabled = !recording && (!ready || !!job || !info.capacity.enough);
  $("board-record").classList.toggle("recording", !!recording);
  $("board-record").classList.toggle("primary", !fitted && !draft && !autoFloor);
  $("save-rig").hidden = !floor || !!activeRig;
  $("save-rig").disabled = !ready || !cal.floor || busy || changed;
}
