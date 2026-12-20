"use strict";

const gigabytes = (value) => (value / 1e9).toFixed(1) + " GB";
let choosingDirectory = false;
function storagePanel(info) {
  if (!$("data-dialog").open) return;
  const { capacity, storage, job } = info;
  const busy = !!job || !!info.recording || choosingDirectory;
  const preview = Object.keys(info.views).length > 0;
  const valid = !storage.error;
  $("data-current").textContent = info.simulated ? "当前模拟数据目录" : "当前实验数据目录";
  $("data-path").textContent = storage.root;
  $("data-volume").textContent = valid
    ? "可用 " + gigabytes(capacity.free_bytes) + " / " + gigabytes(capacity.total_bytes) +
      (capacity.remaining_s === null ? " · 连接四路后估计时长" :
        " · " + (capacity.bytes_per_second / 1e6).toFixed(1) + " MB/s · 约 " + formatClock(capacity.remaining_s))
    : storage.error;
  const bar = $("data-dialog").querySelector(".disk-track");
  bar.hidden = !valid;
  bar.classList.toggle("tight", !capacity.enough);
  bar.firstElementChild.style.width = (100 * (1 - capacity.free_bytes / (capacity.total_bytes || 1))) + "%";
  $("data-tip").textContent = preview
    ? "请先在设备连接中关闭预览，再切换目录。"
    : "文件将保存在所选目录下的 " + storage.mode + " 文件夹。切换不会移动或删除原数据。";
  $("data-open").disabled = !valid;
  for (const id of ["data-apply", "data-destination", "data-reset", "data-choose"])
    $(id).disabled = busy || preview;
  for (const id of ["archive-directory", "archive-choose", "archive-take", "archive-start"])
    $(id).disabled = busy || !valid;
  $("archive-cancel").hidden = job?.kind !== "archive";
  $("archive-start").hidden = job?.kind === "archive";
  $("data-notice").textContent = error || job?.label || info.notice || (info.recording ? "正在录制" : "");
}

$("manage-storage").onclick = () => {
  $("config").close();
  $("data-destination").value = state.storage.root;
  $("data-recent").replaceChildren(...state.storage.recent.map((folder) => new Option(folder, folder)));
  $("archive-take").replaceChildren(
    new Option("整个目录 · 全部已完成数据", ""),
    ...Object.entries(state.history).map(([id, take]) => new Option(take.trial + " · " + id, id)),
  );
  $("archive-take").value = state.completed.motion?.id || "";
  $("data-dialog").showModal();
  storagePanel(state);
};

async function chooseDirectory(field) {
  if (choosingDirectory) return;
  choosingDirectory = true;
  error = "";
  storagePanel(state);
  try {
    const response = await request("folder", { op: "select" });
    const { directory } = await response.json();
    if (directory) $(field).value = directory;
  } catch (exc) {
    fail(exc);
    $(field).focus();
  } finally {
    choosingDirectory = false;
    storagePanel(state);
  }
}

async function switchData(directory) {
  if (await act("set-storage", { directory })) {
    // Discard even same-named exports, local UI choices and pending downloads from the old root.
    location.reload();
  }
}
$("data-choose").onclick = () => chooseDirectory("data-destination");
$("archive-choose").onclick = () => chooseDirectory("archive-directory");
$("data-apply").onclick = () => switchData($("data-destination").value.trim());
$("data-reset").onclick = () => switchData(null);
$("data-open").onclick = () => act("open-storage");
$("archive-start").onclick = () => act("archive", {
  directory: $("archive-directory").value.trim(),
  name: $("archive-take").value || null,
});
$("archive-cancel").onclick = () => act("cancel-archive");
