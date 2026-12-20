"use strict";
// The image and overlay both use "contain". Ignore the letterbox on every click.
let marking = false;
$("sync-mode").onchange = () => {
  marking=false;
  render(state);
};
function markLed(tile, event) {
  if (page !== "record" || !marking || tile.image.hidden || !state.views[tile.name]?.live) return;
  const box = tile.image.getBoundingClientRect();
  const scale = Math.min(box.width / 1920, box.height / 1080);
  const x = (event.clientX - box.left - (box.width - 1920 * scale) / 2) / scale;
  const y = (event.clientY - box.top - (box.height - 1080 * scale) / 2) / scale;
  if (x < 0 || x >= 1920 || y < 0 || y >= 1080) return;
  act("mark", { slot: tile.name, point: [Math.floor(x), Math.floor(y)] });
}
$("mark").onclick = () => {
  marking = !marking;
  render(state);
};
$("pulse").onclick = () => act("pulse");
function timingPanel(info) {
  const visible = page === "record",
    led = $("sync-mode").value === "led",
    count = Object.keys(info.rois).length;
  $("sync-mode").hidden = !visible;
  $("sync-mode").disabled = !!info.job || !!info.recording;
  if (led && count !== 4 && !info.recording) $("record").disabled=true;
  if (info.recording || info.job || !visible) marking = false;
  $("grid").classList.toggle("marking", marking);
  $("mark").hidden = !visible || !led;
  $("mark").textContent = (marking ? "完成标记" : "标记 LED") + "　" + count + "/4";
  $("mark").setAttribute("aria-pressed", marking);
  $("mark").disabled = !!info.recording || !!info.job || !info.ready;
  $("pulse").hidden = !visible || !led || !info.simulated || info.recording !== "motion";
  for (const [name, tile] of cameras) {
    const mark = tile.el.querySelector(".led-cross");
    const point = info.rois[name];
    mark.setAttribute("visibility", point && visible && led && info.views[name]?.live ? "visible" : "hidden");
    if (point) mark.setAttribute("transform", "translate(" + point.join(" ") + ")");
  }
  const sync = info.sync;
  $("review-sync").hidden = !sync || !!info.job || !!info.recording;
  $("review-sync").classList.toggle("warning", !sync?.timing);
  $("review-sync").textContent = sync?.timing ? "对时复核" : "无法对时 · 选择方式";
  if (!visible || info.job || !info.capacity.enough || (!info.ready && !sync)) return;
  if (marking) {
    const point = info.rois[selected];
    $("record-help").textContent =
      "在每路图像中点选同一盏灯的中心，点击可修改。" +
      cameras.get(selected).label +
      (point ? "　(" + point.join(", ") + ") px" : "　未标记");
  } else if (info.recording) {
    const t = info.guide_s;
    const prompt =
      t === null
        ? "首尾留熄灯画面，亮灯约 0.3 秒后垂臂站立。"
        : t < 3
          ? "垂臂自然站立　" + Math.ceil(3 - t) + " 秒"
          : t < 6
            ? "双臂向外展开 30° 至 45°　" + Math.ceil(6 - t) + " 秒"
            : !led ? "开始动作，完成后停止录制。"
            : info.simulated && t < 15
              ? "模拟慢速深蹲中，可补闪一次复核。"
              : "开始动作，完成后再闪一次并留出熄灯画面。";
    $("record-help").textContent += "　" + prompt;
  } else if (sync) {
    $("record-help").textContent =
      info.completed.motion.trial +
      " · 文件已校验　" +
      (!sync.timing
        ? "可改用电脑时间或逐帧指定事件。"
        : sync.method==="host" ? ($("motion-sync").checked ? "电脑时间初对齐 · 解析时按动作复核" : "电脑时间粗对齐 · 同步精度未验证")
        : (sync.method === "manual" ? "手动对时" : "LED 对时") +
          (sync.timing.check_residual_ms === null ? " · 未独立验证" : " · 已检查中间事件"));
  } else {
    $("record-help").textContent =
      !led ? "无需闪灯。录制后自然站立 3 秒、双臂外展 3 秒，再开始动作。电脑时间粗对齐，可能有延迟。"
      : count === 4
        ? "已标记四路。首尾留熄灯画面，各亮约 0.3 秒，可在中途补闪一次复核。"
        : "请标记四路 LED，或切换到无 LED 模式。" + (info.simulated ? "模拟灯为画面上方的深色圆点。" : "");
  }
}

const eventKeys = ["first", "middle", "last"];
let choices,
  stillRequest = 0,
  shown = null;
function timingSummary() {
  const review = state.sync;
  const box = $("sync-summary");
  box.replaceChildren();
  const timing = review.timing || review.automatic.rejected;
  const host=review.method==="host";
  $("use-host-time").hidden=host || !!review.timing;
  if (!review.timing) {
    for (const [slot, msg] of Object.entries(review.automatic.errors)) {
      box.append(make("div", (cameras.get(slot)?.label || "对时") + " · " + msg, "warning"));
    }
  }
  if (!timing) return;
  if (review.timing)
    box.append(
      make(
        "strong",
        (host ? "电脑收帧时间粗对齐" : review.method === "manual" ? "手动修正" : "自动检测") +
          "　参考 cam01　共同区间 " +
          timing.overlap_s.map((t) => t.toFixed(4)).join(" – ") +
          " s",
      ),
    );
  if (host) box.append(make("p",timing.warning,"warning"));
  for (const [i, n] of timing.camera_order.entries()) {
    const map = timing.mapping[n];
    const check = timing.check_residual_ms;
    const raw = (timing.events_s[n] || []).map((t) => t.toFixed(4)).join(" / ");
    box.append(
      make(
        "div",
        cameras.get(n).label +
          (host ? "" : "　事件 " + raw + " s") +
          "　偏移 " +
          (map.b_s * 1000).toFixed(2) +
          " ms　漂移 " +
          map.drift_ppm.toFixed(1) +
          " ppm　" +
          (check === null ? "未独立验证" : "中间残差 " + check[i].toFixed(2) + " ms"),
      ),
    );
  }
  if(host) return;
  const details = make("details");
  details.append(make("summary", "查看自动检测原始边界（秒）"));
  for (const n of slots) {
    const data = review.automatic.edges[n];
    details.append(
      make(
        "p",
        cameras.get(n).label +
          "　" +
          (data?.length
            ? data.map((e) => "[" + e.before_s.toFixed(5) + ", " + e.after_s.toFixed(5) + "]").join("　")
            : review.automatic.errors[n] || "无可用事件"),
      ),
    );
  }
  box.append(details);
}
$("use-host-time").onclick=async()=>{
  if(await act("use-host-time")){
    $("editor").hidden=true;
    timingSummary();
  } else $("sync-summary").append(make("p",error,"warning"));
};
$("review-sync").onclick = () => {
  timingSummary();
  $("editor").hidden = true;
  $("edit-error").textContent = "";
  $("timing").showModal();
};
function showChoices() {
  $("event-list").replaceChildren();
  for (const name of slots) {
    const values = eventKeys.map((k) => (Number.isInteger(choices[name][k]) ? choices[name][k] + 1 : "—"));
    $("event-list").append(make("span", cameras.get(name).label + "　首 / 中 / 尾　" + values.join(" / ")));
  }
}
async function loadStill(change = 0) {
  const name = $("still-camera").value;
  const slider = $("still-index");
  const count = state.completed.motion.streams[name].frames;
  slider.max = count - 1;
  slider.value = Number(slider.value) + change;
  const index = Number(slider.value);
  const seq = ++stillRequest;
  $("still-prev").disabled = index === 0;
  $("still-next").disabled = index === count - 1;
  shown = null;
  try {
    const response = await request("still/" + name + "?frame=" + index);
    const blob = await response.blob();
    if (seq !== stillRequest) return;
    const img = $("still");
    const url = URL.createObjectURL(blob);
    img.src = url;
    try {
      await img.decode();
    } finally {
      URL.revokeObjectURL(url);
    }
    if (seq !== stillRequest) return;
    shown = { name, index };
    $("still-time").textContent =
      index +
      1 +
      " / " +
      count +
      " 帧　" +
      Number(response.headers.get("X-Source-Seconds")).toFixed(5) +
      " s";
  } catch (exc) {
    if (seq === stillRequest) $("edit-error").textContent = exc.message;
  }
}
$("edit-events").onclick = () => {
  choices = {};
  $("still-camera").replaceChildren();
  for (const n of slots) {
    $("still-camera").add(new Option(cameras.get(n).label, n));
    const existing =
      state.sync.manual?.frames?.[n] || state.sync.automatic.edges[n]?.map((e) => e.after_frame) || [];
    choices[n] = {
      first: existing[0],
      middle: existing.length === 3 ? existing[1] : null,
      last: existing.length >= 2 ? existing.at(-1) : null,
    };
  }
  $("editor").hidden = false;
  showChoices();
  $("still-index").value = 0;
  loadStill();
  $("editor").scrollIntoView({ block: "nearest" });
};
$("still-camera").onchange = () => loadStill();
$("still-index").oninput = () => loadStill();
$("still-prev").onclick = () => loadStill(-1);
$("still-next").onclick = () => loadStill(1);
for (const button of all("[data-event]"))
  button.onclick = () => {
    if (!shown) return;
    choices[shown.name][button.dataset.event] = shown.index;
    showChoices();
  };
$("clear-event").onclick = () => {
  choices[$("still-camera").value] = {};
  showChoices();
};
$("apply-events").onclick = async () => {
  const middle = slots.some((n) => Number.isInteger(choices[n].middle));
  const frames = {};
  for (const n of slots) {
    const pick = choices[n];
    frames[n] = middle ? [pick.first, pick.middle, pick.last] : [pick.first, pick.last];
    if (!frames[n].every(Number.isInteger)) {
      $("edit-error").textContent = cameras.get(n).label + " 缺少事件，四路须选择相同数量的事件。";
      return;
    }
  }
  if (await act("correct", { frames })) {
    $("edit-error").textContent = "";
    $("editor").hidden = true;
    timingSummary();
    $("timing").scrollTop = 0;
  }
};
