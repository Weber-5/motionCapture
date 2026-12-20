"use strict";
// Render the same trusted template as the offline player. The saved HTML is never
// inserted into the application: only its JSON data cross the session boundary.
const surface = $("viewer").attachShadow({ mode: "open" });
let playback = null,
  selectedExport = "",
  attached = "",
  busyResult = "",
  lastResult = "";
let template;
const skeletons = new Map();
function playerTheme(mode) {
  playback?.theme(mode);
}
function selectResult(id) {
  selectedExport = id;
  if (page === "playback") playbackPanel(state);
}
async function viewExport(id) {
  busyResult = id;
  try {
    if (!template) {
      const response = await request("player-template");
      template = await response.text();
      const sheet = make("link");
      sheet.rel = "stylesheet";
      sheet.href = "/player.css";
      await new Promise((resolve, reject) => {
        sheet.onload = resolve;
        sheet.onerror = () => reject(Error("无法载入回放样式"));
        surface.append(sheet);
      });
    }
    const payload = await (await request("result/" + encodeURIComponent(id))).json();
    if (busyResult !== id) return;
    // Select only a trusted local asset, also for schema-2 results saved
    // before they included a skeleton filename. Never fetch a path from JSON.
    const asset = motionAsset(payload);
    if (!skeletons.has(asset)) skeletons.set(asset, await (await request(asset)).arrayBuffer());
    if (busyResult !== id) return;
    const fragment = make("template");
    fragment.innerHTML = template;
    const root = fragment.content.firstElementChild;
    playback?.dispose();
    surface.querySelector("#mc-player")?.remove();
    surface.append(root);
    $("viewer").hidden = false;
    $("playback-blank").hidden = true;
    const trials = Object.entries(state.exports).map(([key, value]) => ({
      id: key,
      name:
        value.trial +
        " · " +
        (value.anatomy ? "168 点" : "133 点") +
        " · " +
        reconstructionLabel(value.reconstruction) +
        " · " +
        (value.source === "Pose2Sim" ? "公开" : value.source === "simulated" ? "模拟" : "USB") +
        " · " +
        key,
    }));
    playback = mountMotionPlayer(root, payload, {
      current: id,
      trials,
      theme: document.documentElement.dataset.theme,
      skeleton: skeletons.get(asset),
      select: selectResult,
      directory: async () => {
        const response = await request("action", { op: "open-output", name: id });
        await response.json();
      },
      archive: async () => {
        const response = await request("bundle/" + encodeURIComponent(id));
        motionDownload(await response.blob(), "MotionCapture-" + id + ".zip");
      },
    });
    attached = id;
  } catch (exc) {
    if (busyResult === id) {
      $("playback-message").textContent = "无法打开本次结果";
      $("playback-note").textContent = exc.message;
      $("playback-blank").hidden = false;
      $("viewer").hidden = true;
      attached = id;
    }
  } finally {
    if (busyResult === id) busyResult = "";
  }
}
function playbackPanel(info) {
  const visible = page === "playback";
  $("workspace").hidden = visible;
  $("strip").hidden = visible;
  $("playback").hidden = !visible;
  if (info.result?.id && info.result.id !== lastResult) {
    selectedExport = lastResult = info.result.id;
  }
  if (!visible) {
    playback?.pause();
    return;
  }
  const keys = Object.keys(info.exports);
  $("play-demo").disabled = !!info.job;
  if (!keys.length) {
    $("playback-blank").hidden = false;
    $("viewer").hidden = true;
    $("playback-message").textContent = info.job ? info.job.label : "还没有可回放的试次";
    return;
  }
  if (!keys.includes(selectedExport)) selectedExport = keys[0];
  if (selectedExport !== attached && selectedExport !== busyResult) {
    $("playback-blank").hidden = false;
    $("viewer").hidden = true;
    $("playback-message").textContent = "正在载入回放…";
    $("playback-note").textContent = info.exports[selectedExport].trial;
    viewExport(selectedExport);
  }
}
$("to-record").onclick = () => go("record");
$("play-demo").onclick = () => startAnalysis(true);
