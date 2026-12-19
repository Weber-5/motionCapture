"use strict";
// The existing per-slot settings dialog owns all network source settings.
// Searching and picking a source never starts a preview or changes other slots.
function sourceName(d) {
  return d.phone ? "Wi-Fi · " + d.phone.ip + " · " + d.name : d.name + " · " + d.id.slice(-6);
}
const slotInput = (slot) => $("port-" + slot);
const phoneEntry = (id) => state.inventory.devices.find((d) => d.phone && d.id === id);
const assignedElsewhere = (id) => slots.find((s) => s !== selected && slotInput(s).value === id);

function choosePanel(phone) {
  $("source-usb").setAttribute("aria-pressed", !phone);
  $("source-phone").setAttribute("aria-pressed", phone);
  $("local-panel").hidden = phone;
  $("phone-panel").hidden = !phone;
}

function initSourcePanel() {
  const view = state.views[selected];
  const id = slotInput(selected).value;
  $("source-tabs").hidden = state.simulated;
  $("source-usb").disabled = !!view?.phone;
  $("source-phone").disabled = !!view && !view.phone;
  $("local-choice").hidden = !!view;
  $("local-controls").hidden = !view;
  $("phone-choice").hidden = !!view;
  $("phone-live").hidden = !view;
  $("phone-ip").value = "";
  $("phone-message").textContent = "";
  choosePanel(!!phoneEntry(id));
  if (view) return;
  const dropdown = $("local-source");
  dropdown.replaceChildren(new Option("未选择", ""));
  for (const d of state.inventory.devices.filter((v) => !v.phone)) {
    const option = new Option(sourceName(d), d.id);
    option.disabled = !!assignedElsewhere(d.id);
    dropdown.add(option);
  }
  dropdown.value = phoneEntry(id) ? "" : id;
  listPhones(id);
}

function listPhones(preferred) {
  const pick = $("phone-device");
  pick.replaceChildren();
  const phones = state.inventory.devices.filter((d) => d.phone);
  for (const d of phones) {
    const slot = assignedElsewhere(d.id);
    const title = d.phone.ip + " · " + d.name;
    pick.add(new Option(slot ? title + " · 已分配 " + slot.slice(-2) : title, d.id));
  }
  if (!phones.length) pick.add(new Option("尚未添加手机", ""));
  pick.disabled = !phones.length;
  pick.value = phoneEntry(preferred)?.id || phones.find((d) => !assignedElsewhere(d.id))?.id || pick.value;
  fillPhone();
}

function fillPhone() {
  const d = phoneEntry($("phone-device").value);
  const inUse = d && assignedElsewhere(d.id);
  $("phone-options").hidden = !d || !!inUse;
  $("phone-remove").disabled = !d || !!inUse;
  $("phone-message").textContent = inUse
    ? "该手机已分配给 " + cameras.get(inUse).label + "。请先解除原机位选择。"
    : "";
  if (!d || inUse) return;
  const config = d.phone;
  const lens = $("phone-lens");
  lens.replaceChildren(new Option("自动选后置主摄", ""));
  if (config.lens && !config.lenses.length) lens.add(new Option("上次镜头 · " + config.lens, config.lens));
  for (const entry of config.lenses) {
    const facing = { back: "后置", front: "前置", external: "外接" }[entry.facing] || "镜头";
    lens.add(new Option(facing + " · " + entry.id, entry.id));
  }
  lens.value = config.lens;
  $("phone-rotation").value = String(config.rotation);
  $("phone-codec").value = config.codec;
}

function applySource(id) {
  slotInput(selected).value = id;
  select(selected);
  $("controls").close();
}

async function phoneAction(op, payload = {}) {
  const panel = $("phone-choice");
  panel.inert = true;
  $("phone-message").textContent = op === "phone-scan" ? "正在搜索同一局域网的手机…" : "正在处理…";
  try {
    return await act(op, payload);
  } finally {
    panel.inert = false;
  }
}

$("source-usb").onclick = () => choosePanel(false);
$("source-phone").onclick = () => choosePanel(true);
$("local-apply").onclick = () => applySource($("local-source").value);
$("phone-device").onchange = fillPhone;
$("phone-scan").onclick = async () => {
  const current = $("phone-device").value;
  if (await phoneAction("phone-scan")) {
    listPhones(assignedElsewhere(current) ? "" : current);
    if (!$("phone-options").hidden || !$("phone-device").value)
      $("phone-message").textContent = state.notice + "。未找到时可手动添加 IP。";
  }
};
$("phone-add").onsubmit = async (event) => {
  event.preventDefault();
  const ip = $("phone-ip").value.trim();
  if (await phoneAction("phone-add", { ip })) {
    listPhones(state.inventory.devices.find((d) => d.phone?.ip === ip)?.id);
    $("phone-ip").value = "";
  }
};
$("phone-remove").onclick = async () => {
  const id = $("phone-device").value;
  if (await phoneAction("phone-remove", { id })) {
    if (slotInput(selected).value === id) slotInput(selected).value = "";
    listPhones();
  }
};
$("phone-inspect").onclick = async () => {
  const id = $("phone-device").value;
  if (await phoneAction("phone-inspect", { id })) {
    listPhones(id);
    $("phone-message").textContent =
      "已读到 " + phoneEntry(id).phone.lenses.length + " 个支持 1080p 的镜头。";
  }
};
$("phone-apply").onclick = async () => {
  const id = $("phone-device").value;
  const options = {
    id,
    codec: $("phone-codec").value,
    rotation: Number($("phone-rotation").value),
    lens: $("phone-lens").value,
  };
  if (await phoneAction("phone-config", options)) applySource(id);
};

function renderPhone(view) {
  const info = view.phone || {};
  $("phone-name").textContent = view.name + " · " + (phoneEntry(view.id)?.phone.ip || "Wi-Fi");
  $("phone-stream").textContent = view.live
    ? "镜头 " + info.lens + " · " + modeLabel(view.mode) + " · " + view.fps.toFixed(1) + " fps 实收"
    : view.error || "正在等待手机画面…";
  const stats = [
    ["电量", info.battery, "%"],
    ["电池温度", info.tempC, " °C"],
    ["手机端丢帧", info.dropped, " 帧"],
  ];
  $("phone-stats").replaceChildren(
    ...stats.map(([label, value, unit]) => {
      const cell = make("div", label);
      cell.append(make("strong", Number.isFinite(value) && value >= 0 ? value + unit : "—"));
      return cell;
    }),
  );
  $("phone-message").textContent =
    error ||
    (view.pending ? "等待手机确认…" : view.warning) ||
    (view.unchanged ? "画面未更新，请检查手机。" : "");
  const locked = !view.live || !!state.recording || !!state.job || view.pending;
  const key = JSON.stringify([view.id, view.controls, locked]);
  if (key === controlKey) return;
  controlKey = key;
  $("phone-locks").replaceChildren();
  for (const [name, label] of [
    ["focus", "对焦"],
    ["exposure", "曝光"],
    ["white_balance", "白平衡"],
  ]) {
    const entry = view.controls[name];
    const row = make("div", undefined, "row");
    row.append(make("span", label));
    const modes = make("div", undefined, "phone-switch");
    for (const [value, title] of [
      ["auto", "自动"],
      ["lock", "锁定"],
    ]) {
      const btn = make("button", title);
      btn.disabled = locked || !entry;
      btn.setAttribute("aria-label", title + label);
      btn.setAttribute("aria-pressed", entry?.value === value);
      btn.onclick = () => act("control", { slot: selected, key: name, value });
      modes.append(btn);
    }
    row.append(modes);
    $("phone-locks").append(row);
  }
}
