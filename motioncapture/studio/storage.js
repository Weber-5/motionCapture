"use strict";

const gigabytes = (value) => (value / 1e9).toFixed(1) + " GB";
let choosingDirectory = false;
function storagePanel(info) {
  const { capacity, storage, job } = info;
  $("storage-note").textContent = storage.error ? "目录不可用" : "可用 " + gigabytes(capacity.free_bytes);
  if (!$("data-dialog").open) return;
  const busy = !!job || !!info.recording || choosingDirectory;
  const preview = Object.keys(info.views).length > 0;
  const valid = !storage.error;
  $("data-current").textContent = info.simulated ? "模拟数据" : "实验数据";
  $("data-path").textContent = storage.root;
  $("data-volume").textContent = valid
    ? "可用 " + gigabytes(capacity.free_bytes) + " / " + gigabytes(capacity.total_bytes) +
      (capacity.remaining_s === null ? "" :
        " · " + (capacity.bytes_per_second / 1e6).toFixed(1) + " MB/s · 约 " + formatClock(capacity.remaining_s))
    : storage.error;
  const bar = $("data-dialog").querySelector(".disk-track");
  bar.hidden = !valid;
  bar.classList.toggle("tight", !capacity.enough);
  bar.firstElementChild.style.width = (100 * (1 - capacity.free_bytes / (capacity.total_bytes || 1))) + "%";
  $("data-tip").textContent = preview
    ? "关闭预览后可切换目录。"
    : "使用 " + storage.mode + " 子目录，原数据不移动。";
  $("data-open").disabled = !valid;
  for (const id of ["data-apply", "data-destination", "data-reset", "data-choose"])
    $(id).disabled = busy || preview;
  for (const id of ["archive-directory", "archive-choose", "archive-take", "archive-start"])
    $(id).disabled = busy || !valid;
  $("archive-cancel").hidden = job?.kind !== "archive";
  $("archive-start").hidden = job?.kind === "archive";
  $("data-apply").disabled ||= !$("data-destination").value.trim();
  $("archive-start").disabled ||= !$("archive-directory").value.trim();
  const feedback = info.feedback?.kind === "archive" ? info.feedback : null;
  $("data-notice").textContent = error || (job?.kind === "archive" ? job.label : feedback?.message) || "";
  $("data-notice").classList.toggle("warning", !!(error || feedback?.failed));
}

$("manage-storage").onclick = () => {
  $("config").close();
  error = "";
  $("data-destination").value = "";
  $("data-recent").replaceChildren(...state.storage.recent.map((folder) => new Option(folder, folder)));
  $("archive-take").replaceChildren(
    new Option("全部已完成数据", ""),
    ...Object.entries(state.history).map(([id, take]) => new Option(take.trial + " · " + id, id)),
  );
  $("archive-take").value = state.completed.motion?.id || "";
  $("data-dialog").showModal();
  $("data-dialog").scrollTop = 0;
  storagePanel(state);
};
for (const id of ["archive-directory", "data-destination"])
  $(id).oninput = () => storagePanel(state);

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
