"use strict";
const $ = (id) => document.getElementById(id);
const all = (selector) => [...document.querySelectorAll(selector)];
const systemDark = matchMedia("(prefers-color-scheme: dark)");
const [session, initialPage] = location.hash.slice(1).split("/");
const slots = ["cam01", "cam02", "cam03", "cam04"];
const cameras = new Map();
const labels = { exposure: "曝光", gain: "增益", white_balance: "白平衡" };
let state,
  selected = slots[0],
  page = initialPage === "record" ? "record" : "equipment",
  theme,
  exited = false;
let inventoryKey = "",
  controlKey = "",
  generation = 0,
  active = false,
  error = "";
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
const make = (tag, text, className) => {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
};

async function request(path, body) {
  const headers = { "X-Motion-Session": session };
  const options = { headers, cache: "no-store" };
  if (body) {
    headers["Content-Type"] = "application/json";
    Object.assign(options, { method: "POST", body: JSON.stringify(body), keepalive: body.op === "leave" });
  }
  const response = await fetch("/api/" + path, options);
  if (!response.ok) throw Error((await response.json()).error || "操作失败");
  return response;
}
function showNotice() {
  const still = Object.entries(state?.views || {})
    .filter(([, v]) => v.unchanged)
    .map(([name]) => name);
  const scene = state?.calibration?.placement;
  const recorded = state?.motion_placement;
  const notice =
    error ||
    state?.failure ||
    state?.storage?.error ||
    state?.notice ||
    (page !== "playback" && state?.ready && scene && scene.state !== "stable" ? scene.message : "") ||
    (page === "record" && recorded && recorded.state !== "stable" ? "本次录像 · " + recorded.message : "") ||
    (still.length
      ? still.join("、") + " 画面未更新。请检查手机连接并在镜头前挥手确认。"
      : "");
  $("notice").textContent = notice;
  $("notice").hidden = !notice;
}
function fail(exc) {
  error = exc instanceof TypeError ? "无法连接本机应用，请检查服务是否正在运行。" : exc.message;
  showNotice();
  if ($("controls").open) $("readback").textContent = error;
  if ($("controls").open && !$("phone-panel").hidden) $("phone-message").textContent = error;
  if ($("timing").open) $("edit-error").textContent = error;
  if ($("data-dialog").open) $("data-notice").textContent = error;
  if ($("runtime-dialog").open) $("runtime-progress").textContent = error;
}
let queue = Promise.resolve();
function act(op, data = {}) {
  queue = queue.then(() => sendAction(op, data));
  return queue;
}
async function sendAction(op, data) {
  if (exited) return false;
  active = true;
  ++generation;
  error = "";
  try {
    const response = await request("action", { op, ...data });
    render(await response.json());
    return true;
  } catch (exc) {
    fail(exc);
    return false;
  } finally {
    active = false;
  }
}
async function poll() {
  if (exited) return;
  const before = generation;
  if (!active) {
    try {
      const response = await request("status");
      const info = await response.json();
      if (generation === before) render(info);
    } catch (exc) {
      fail(exc);
    }
  }
  setTimeout(poll, 440);
}
function applyTheme(choice) {
  theme = choice;
  const mode = choice === "system" ? (systemDark.matches ? "dark" : "light") : choice;
  document.documentElement.dataset.theme = mode;
  playerTheme(mode);
  for (const name of ["light", "dark"]) $(name).setAttribute("aria-pressed", name === mode);
  for (const name of ["light", "dark", "system"])
    $(name === "system" ? name : "setting-" + name).setAttribute("aria-pressed", name === choice);
}
systemDark.addEventListener("change", () => {
  if (theme === "system") applyTheme(theme);
});
for (const name of ["light", "dark", "system"])
  $(name).onclick = async () => {
    applyTheme(name);
    await act("theme", { value: name });
  };
for (const mode of ["light", "dark"]) $("setting-" + mode).onclick = () => $(mode).click();
$("settings").onclick = () => {
  if (!state) return;
  error = "";
  $("config").showModal();
  $("config").scrollTop = 0;
};
for (const button of all(".settings-back")) {
  button.onclick = () => {
    const runtime = button.closest("dialog").id === "runtime-dialog";
    button.closest("dialog").close();
    $("settings").click();
    $(runtime ? "manage-runtime" : "manage-storage").focus();
  };
}
$("quit").onclick = async () => {
  if (state.recording && !confirm("录制中退出将保留未完成的片段。确定退出？")) return;
  if (await act("exit")) {
    exited = true;
    $("config").close();
    document.body.replaceChildren(make("p", "设备已释放，可以关闭此页面。"));
  }
};
addEventListener("beforeunload", (e) => {
  if (!exited && state?.recording) {
    e.preventDefault();
    e.returnValue = "";
  }
});
addEventListener("pagehide", () => {
  if (!exited && state && Object.keys(state.views).length) request("action", { op: "leave" }).catch(() => {});
});

function select(name) {
  selected = name;
  for (const [key, tile] of cameras) {
    tile.el.classList.toggle("selected", key === name);
    tile.picture.setAttribute("aria-pressed", key === name);
    tile.zoom.setAttribute("aria-label", (zoomed() && key === name ? "还原 " : "放大 ") + tile.label);
  }
  showSelected();
  if (step === "intrinsics") calibrationPanel(state);
}
const zoomed = () => $("grid").classList.contains("zoomed");
function setZoom(name) {
  if (autoFloor) armFloor(true);
  $("grid").classList.toggle("zoomed");
  select(name);
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !document.querySelector("dialog[open]") && zoomed()) setZoom(selected);
});
function createTiles(slots) {
  for (const { slot: name, label } of slots) {
    const el = $("tile-template").content.firstElementChild.cloneNode(true);
    const tile = { el, name, label, frames: 0, previous: 0, rate: 0 };
    for (const part of ["picture", "placeholder", "zoom", "adjust", "fps"])
      tile[part] = el.querySelector("." + part);
    tile.image = el.querySelector("img");
    tile.polygon = el.querySelector("polygon");
    tile.corners = el.querySelector(".corners");
    tile.sweep = el.querySelector(".sweep");
    tile.cells = Array.from({ length: 9 }, () => make("i"));
    tile.sweep.querySelector(".coverage").append(...tile.cells);
    el.querySelector("b").textContent = label;
    tile.picture.setAttribute("aria-label", "选择 " + label);
    tile.adjust.setAttribute("aria-label", label + " 参数");
    tile.picture.onclick = (e) => {
      select(name);
      markLed(tile, e);
    };
    tile.zoom.onclick = () => setZoom(name);
    tile.adjust.onclick = () => {
      select(name);
      openControls();
    };
    cameras.set(name, tile);
    $("grid").append(el);
    preview(tile);
  }
  select(selected);
}
async function preview(tile) {
  if (exited) return;
  const { name, image } = tile;
  const live = state?.views[name];
  if (live?.live && !document.hidden && tile.el.offsetWidth) {
    const start = performance.now();
    try {
      const detect = page === "equipment" && step !== "connect" && !state.job;
      const epoch = floorEpoch;
      const query = !detect ? "" : step === "floor" ? "?floor" : "?board";
      const response = await request("preview/" + name + query);
      if (response.status === 204) throw Error("预览暂无新帧");
      const blob = await response.blob();
      if (state.views[name]?.live && state.views[name].id === live.id) {
        const url = URL.createObjectURL(blob);
        image.src = url;
        try {
          await image.decode();
        } finally {
          URL.revokeObjectURL(url);
        }
        if (state.views[name]?.live) {
          const board =
            detect && page === "equipment" && step !== "connect"
              ? JSON.parse(response.headers.get("X-Board") || "null")
              : null;
          tile.polygon.setAttribute("points", board ? board.outline.map((p) => p.join(",")).join(" ") : "");
          tile.corners.hidden = !board || !tile.sweep.hidden;
          if (board) tile.corners.textContent = board.warning || board.corners + " 个角点";
          if (detect) observeFloor(name, board, epoch);
          tile.placeholder.hidden = true;
          image.hidden = false;
          tile.frames++;
          const dt = performance.now() - tile.previous;
          if (dt > 1000) {
            tile.rate = Math.round((tile.frames * 1000) / dt);
            tile.frames = 0;
            tile.previous = performance.now();
          }
        }
      }
    } catch {
      stableFloor.delete(name);
      tile.placeholder.textContent = "预览中断，请检查连接";
      image.hidden = true;
      tile.placeholder.hidden = false;
    }
    setTimeout(() => preview(tile), Math.max(5, 82 - (performance.now() - start)));
  } else {
    tile.previous = performance.now();
    tile.frames = tile.rate = 0;
    setTimeout(() => preview(tile), 200);
  }
}
function updateTile(tile, view) {
  const ok = view?.live;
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
  tile.el.classList.toggle("live", !!ok);
  tile.adjust.disabled = !!state.job || (!view && (state.simulated || Object.keys(state.views).length > 0));
  tile.fps.textContent = ok
    ? view.unchanged
      ? "画面未更新"
      : "采集 " + view.fps.toFixed(1) + " · 预览 " + (tile.rate || "—") + " fps"
    : view?.error
      ? view.retries
        ? "重连中"
        : "已中断"
      : view
        ? "连接中"
        : "未连接";
  if (!ok) {
    tile.polygon.setAttribute("points", "");
    tile.corners.hidden = true;
    tile.image.hidden = true;
    tile.image.removeAttribute("src");
    tile.placeholder.hidden = false;
    tile.placeholder.textContent = view?.error || (view ? "等待第一帧" : "请选择摄像头");
  }
}
function fillInventory(inventory) {
  const hash = JSON.stringify(inventory);
  if (hash === inventoryKey) return;
  inventoryKey = hash;
  // Adding another phone must not erase any unsaved slot choices.
  const draft = new Map(slots.map((slot) => [slot, $("port-" + slot)?.value]));
  $("ports").replaceChildren();
  for (const item of inventory.slots) {
    const label = make("label", item.label);
    const input = make("select");
    input.id = "port-" + item.slot;
    input.setAttribute("aria-label", item.label + " 设备");
    input.add(new Option("未选择", ""));
    for (const d of inventory.devices) input.add(new Option(sourceName(d), d.id));
    if (item.id && !item.online) input.add(new Option("已断开 · " + item.id.slice(-6), item.id));
    const wanted = draft.get(item.slot);
    input.value =
      state.views[item.slot]?.id ||
      (wanted !== undefined && (!wanted || inventory.devices.some((d) => d.id === wanted))
        ? wanted
        : item.id || "");
    input.onchange = () => select(item.slot);
    label.append(input);
    $("ports").append(label);
  }
  $("planned").textContent = "计划型号　" + inventory.planned_model + " · OV2720 · 1080p / 30 fps";
}
function modeLabel(mode) {
  return mode
    ? mode.format + " · " + mode.size.join(" × ") + " · " + mode.rate.join("/") + " fps"
    : "等待驱动回读";
}
function showSelected() {
  if (!state) return;
  const view = state.views[selected];
  $("selected-label").textContent = cameras.get(selected).label + (view ? "　" + view.name : "");
  $("selected-mode").textContent = view
    ? modeLabel(view.mode) + (view.phone || view.mode?.format === "YUY2" ? " · 转存 MJPEG" : "")
    : "连接后可核对实际模式与参数";
  $("camera-settings").disabled = cameras.get(selected).adjust.disabled;
  showQuality();
}
$("rescan").onclick = () => act("rescan");
$("connect").onclick = () => {
  if (Object.keys(state.views).length) return act("disconnect");
  const bindings = {};
  for (const name of slots) {
    const id = $("port-" + name).value;
    if (id) bindings[name] = id;
  }
  if (!Object.keys(bindings).length) return fail(Error("请选择至少一个机位，再连接预览。"));
  if (new Set(Object.values(bindings)).size !== Object.keys(bindings).length) {
    return fail(Error("同一台设备不能占用两个机位，请核对设备短编号。"));
  }
  act("connect", { bindings });
};

function openControls() {
  controlKey = "";
  initSourcePanel();
  $("controls").showModal();
  showControls();
}
$("camera-settings").onclick = openControls;
$("refresh").onclick = () => act("control", { slot: selected, key: "refresh" });
function showControls() {
  if (!$("controls").open) return;
  const view = state.views[selected];
  $("control-title").textContent = cameras.get(selected).label + " · 摄像头设置";
  if (!$("phone-panel").hidden) {
    if (view) renderPhone(view);
    return;
  }
  if (!view) return;
  const locked = !view?.live || !!state.recording || view.pending;
  const key = JSON.stringify([selected, view?.controls, locked, view?.warning, error]);
  if (controlKey === key) return;
  controlKey = key;
  $("control-state").textContent = !view?.live
    ? "未连接，请先检查设备。"
    : state.recording
      ? "录制中，暂停参数调整。"
      : "使用设备原生单位。自动模式下参数未锁定。";
  $("readback").textContent = view?.pending ? "正在回读…" : view?.warning || error;
  $("refresh").disabled = locked;
  $("native-modes").replaceChildren(...(view?.native || []).map((m) => make("div", modeLabel(m))));
  $("control-fields").replaceChildren();
  for (const [name, text] of Object.entries(labels)) {
    const control = view?.controls[name];
    const section = make("section");
    const headline = make("strong", text);
    const read = make(
      "span",
      !control
        ? "驱动不支持"
        : "当前 " +
            control.value +
            " · " +
            (control.auto ? "自动，未锁定" : control.can_manual ? "手动" : "只读"),
    );
    const row = make("div", undefined, "row");
    row.append(headline, read);
    section.append(row);
    const value = make("input");
    value.type = "number";
    value.setAttribute("aria-label", text + " 手动值");
    if (control) {
      for (const key of ["min", "max", "step", "value"]) value[key] = control[key];
      section.append(make("p", "范围 " + control.min + " 至 " + control.max + "，步长 " + control.step));
    }
    const auto = make("button", "自动"),
      manual = make("button", "应用手动值");
    manual.setAttribute("aria-label", text + " 应用手动值");
    auto.setAttribute("aria-label", text + " 自动");
    auto.disabled = locked || !control?.can_auto;
    manual.disabled = value.disabled = locked || !control?.can_manual;
    auto.onclick = () => act("control", { slot: selected, key: name, value: "auto" });
    manual.onclick = () => {
      if (value.value === "" || !value.reportValidity()) return;
      act("control", { slot: selected, key: name, value: value.valueAsNumber });
    };
    const edits = make("div", undefined, "row");
    edits.append(value, manual, auto);
    section.append(edits);
    $("control-fields").append(section);
  }
}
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
  $("lens-take").onchange = () => calibrationPanel(state);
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
function go(target) {
  if (state?.recording) return;
  page = target;
  armFloor(false);
  marking = false;
  if (zoomed()) setZoom(selected);
  error = "";
  render(state);
  if (state.simulated && !state.job && page !== "playback")
    act("scene", { stage: page === "record" ? "motion" : step === "intrinsics" ? "intrinsics" : "floor" });
}
for (const nav of all("nav button")) nav.onclick = () => go(nav.dataset.page);
function formatClock(seconds) {
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, Math.floor(seconds) % 60]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
}
function recordPanel(info) {
  const visible = page === "record",
    running = info.recording === "motion";
  const { capacity, completed, job, ready } = info;
  const take = completed.motion;
  const verified = !!take && !running && !job;
  $("equipment").hidden = visible;
  $("device-info").hidden = visible;
  for (const id of ["recorder", "trial", "storage", "record-status", "calibrated"]) $(id).hidden = !visible;
  for (const nav of all("nav button")) {
    nav.setAttribute("aria-pressed", nav.dataset.page === page);
    nav.disabled = !!info.recording && nav.dataset.page !== page;
  }
  $("trial").disabled = running || !!job;
  $("storage").textContent =
    "可用 " +
    (capacity.free_bytes / 1e9).toFixed(1) +
    " GB" +
    (capacity.remaining_s === null ? "" : " · 约 " + formatClock(capacity.remaining_s));
  $("storage").classList.toggle("low", !capacity.enough);
  const modes = [
    ...new Set(
      Object.values(info.views)
        .filter((v) => v.live)
        .map((v) => modeLabel(v.mode)),
    ),
  ];
  $("record-mode").textContent = modes.join(" / ") || "等待相机回读";
  $("record").disabled = !running && (!ready || !capacity.enough || !!job || info.calibration.placement?.state === "moved");
  $("record").classList.toggle("recording", running);
  document.body.classList.toggle("recording", running);
  $("record").querySelector("b").textContent = running ? "停止录制" : "开始录制";
  $("cancel-take").hidden = !running;
  $("elapsed").textContent = formatClock(running ? info.elapsed : take?.streams.cam01.duration_s || 0);
  $("inspect").hidden = !verified;
  $("record-help").textContent = running
    ? "录制中 · " + info.current.trial + "　" + slots.map((n) => info.views[n].recorded).join(" / ") + " 帧"
    : job
      ? job.label + "…"
      : verified
        ? take.trial + " 已保存 · " + take.id + "　四路文件和时间戳校验通过"
        : !capacity.enough
          ? "磁盘空间不足，请释放空间后重试。"
          : !ready
            ? "请在设备与标定页连接四路摄像头，确认各路画面正常。"
            : "统一控制启停，不代表曝光时间同步。";
}
$("record").onclick = async () => {
  if (state.recording) await act("stop");
  else {
    const scene = state.calibration.placement;
    const confirmPlacement = scene?.state === "unknown";
    if (confirmPlacement && !confirm(scene.message + " 已人工确认支架、机位和焦距均未改变，继续录制？")) return;
    await act("start", {
      stage: "motion", trial: $("trial").value, use_led: $("sync-mode").value === "led",
      placement_confirmed: confirmPlacement,
    });
  }
};
$("cancel-take").onclick = async () => {
  if (!confirm("取消将释放全部摄像头，未完成片段仅保留在本地。确定取消？")) return;
  if (await act("cancel-recording")) {
    step = "connect";
    go("equipment");
  }
};
$("inspect").onclick = () => {
  const take = state.completed.motion;
  const list = $("stream-list");
  list.replaceChildren(make("p", take.trial + " · " + take.id));
  if (state.motion_placement) list.append(make("p", state.motion_placement.message));
  for (const name of slots) {
    const s = take.streams[name];
    list.append(
      make("strong", cameras.get(name).label + "　" + s.frames + " 帧 · " + s.fps + " fps"),
      make(
        "p",
        modeLabel(take.modes[name]) +
          "，时长 " +
          s.duration_s.toFixed(3) +
          " s，最长间隔 " +
          s.max_gap_ms +
          " ms，异常间隔 " +
          s.gaps +
          " 次，估计缺失 " +
          s.estimated_missing +
          " 帧。",
      ),
    );
    if (s.repeated_frames !== undefined)
      list.append(
        make(
          "p",
          "连续重复 " +
            s.repeated_frames +
            " 帧（累计），最长画面不变 " +
            s.max_repeat_ms +
            " ms。请对照各机位的实际动作复核。",
        ),
      );
  }
  $("files").showModal();
};
function render(info) {
  state = info;
  if (!theme) applyTheme(info.theme);
  $("simulation").hidden = !info.simulated;
  const { inventory, views } = info;
  if (!cameras.size) createTiles(inventory.slots);
  fillInventory(inventory);
  const live = Object.values(views).filter((view) => view.live);
  const bound = Object.keys(views).length > 0;
  $("connected").textContent = live.length + "/4 已连接";
  $("connected").classList.toggle("live", live.length === 4);
  const phoneCount = inventory.devices.filter((d) => d.phone).length;
  $("device-info").textContent = phoneCount
    ? "可选来源　Wi-Fi 手机 " +
      phoneCount +
      " 台　·　本地设备 " +
      (inventory.devices.length - phoneCount) +
      " 台"
    : "实际识别　" +
      ([...new Set(inventory.devices.map((d) => d.name))].join("、") ||
        "未发现本地设备，可从机位参数添加手机") +
      "　·　计划 " +
      inventory.planned_model;
  $("step-connect").classList.toggle("done", info.ready);
  $("connect").textContent = bound ? "关闭预览" : "连接预览";
  $("connect").disabled = !!info.recording || !!info.job;
  $("rescan").hidden = bound;
  $("rescan").disabled = !!info.job;
  $("pair-help").textContent = bound
    ? Object.values(views).some((v) => v.phone || v.mode?.format === "YUY2")
      ? "请遮挡各镜头核对机位。手机应固定横屏、关闭镜像和美颜，换手机或切换镜头后请重新标定。"
      : "依次遮挡 01 至 04，确认端口与画面一致。"
    : info.simulated
      ? "选择不同的模拟设备后连接预览。"
      : "选择本地设备，或点击对应画面的“参数”添加 Wi-Fi 手机。";
  for (const [name, tile] of cameras) {
    $("port-" + name).disabled = bound;
    updateTile(tile, views[name]);
  }
  showSelected();
  showControls();
  calibrationPanel(info);
  recordPanel(info);
  timingPanel(info);
  analysisPanel(info);
  playbackPanel(info);
  storagePanel(info);
  runtimePanel(info);
  updatePanel(info);
  showNotice();
}
document.addEventListener("DOMContentLoaded", poll);
