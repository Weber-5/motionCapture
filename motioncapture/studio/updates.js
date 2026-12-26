"use strict";

let deferredVersion = "";
let manualCheck = false;

function updatePanel(info) {
  const status = info.updates;
  if (!status) return;
  const { available, checking, enabled, edition } = status;
  const busy = !!(info.job || info.recording);
  const label = available ? "新版本 v" + available + " · " + edition : "";
  $("app-version").textContent = "v" + info.runtime.version + " · " +
    (info.runtime.desktop ? edition : "源码版");
  $("auto-updates").checked = enabled;
  $("auto-updates").disabled = busy;
  $("check-updates").disabled = busy || checking;
  $("check-updates").textContent = checking ? "检查中…" : "检查更新";
  $("update-banner").hidden = !available || !enabled || busy || deferredVersion === available;
  $("update-title").textContent = label;
  $("update-result").hidden = !available && !manualCheck;
  $("update-result").classList.toggle("warning", !!status.error);
  $("release-page").hidden = !available;
  $("release-page").disabled = busy;
  $("update-message").textContent = checking ? "正在检查 GitHub…" :
    status.error || label || (status.latest ? "暂无新版本" : "暂无匹配的正式版");
}

$("check-updates").onclick = async () => {
  manualCheck = true;
  deferredVersion = "";
  $("check-updates").disabled = true;
  if (!await act("check-updates")) updatePanel(state);
};
$("auto-updates").onchange = async () => {
  if (!await act("auto-updates", { enabled: $("auto-updates").checked })) updatePanel(state);
};
$("update-later").onclick = () => {
  deferredVersion = state.updates.available;
  updatePanel(state);
};
$("update-view").onclick = $("release-page").onclick = async () => {
  if (await act("open-update")) {
    deferredVersion = state.updates.available;
    updatePanel(state);
  }
};
