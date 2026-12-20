"use strict";

const modules = {
  basic: ["基础人体 · 133 点", "YOLOX-tiny 和 RTMW-L · 约 238 MiB", "det.onnx 和 pose.onnx"],
  anatomy: ["解剖标志点 · 可选", "SynthPose-B · 约 344 MiB，需基础模型", "synthpose.onnx"],
  demo: ["公开样例 · 可选", "Pose2Sim 四机位录像与标定 · 约 4 MiB", "calibration 和 videos 子目录"],
  gpu: ["NVIDIA 运行库", "CUDA 12.6 与 cuDNN 9 · 下载约 1.15 GiB，预留 3 GB", "五个原始 NVIDIA wheel 文件"],
};
const moduleLabels = { present: "已找到", verified: "校验通过", missing: "未安装", invalid: "需修复" };
let providerReady = false;
let gpuWasReady = false;
let componentKey = "";

async function prepareModule(group, download) {
  if (choosingDirectory || state.job || state.recording) return;
  error = "";
  if (download) {
    const source = group === "gpu" ? "PyPI 上 NVIDIA 发布的运行库" :
      group === "basic" ? "OpenMMLab 的模型" : group === "demo" ? "GitHub 上的 Pose2Sim 样例" : "Hugging Face 上的 SynthPose 模型";
    if (!confirm("从" + source + "获取文件前，请确认接受相应的使用条款。\n" +
        modules[group][1] + "\n仅下载并校验文件，不发送录像。继续？")) return;
    await act("components", {operation: "prepare", group, download: true});
    return;
  }
  choosingDirectory = true;
  runtimePanel(state);
  try {
    const response = await request("folder", { op: "select" });
    const { directory } = await response.json();
    if (directory) await act("components", { operation: "prepare", group, directory });
  } catch (exc) {
    fail(exc);
  } finally {
    choosingDirectory = false;
    runtimePanel(state);
  }
}

function runtimePanel(info) {
  const r = info.runtime;
  if (!r) return;
  const cuda = $("provider").querySelector('option[value="cuda"]');
  cuda.disabled = !r.cuda;
  cuda.textContent = r.cuda ? "CUDA · NVIDIA" : "CUDA · 未就绪";
  if (!providerReady || r.cuda !== gpuWasReady) {
    providerReady = true;
    gpuWasReady = r.cuda;
    $("provider").value = r.cuda ? "cuda" : "cpu";
  }
  const busy = !!info.job || !!info.recording || choosingDirectory;
  $("first-setup").hidden = page !== "equipment" || !["missing", "invalid"].includes(r.modules.basic);
  $("first-setup").disabled = busy;
  const stateNote = !r.cpu ? "推理模块加载失败，请修复应用" : !r.cuda_build ? "CPU 版" :
    !r.driver || r.driver < 12000 ? "请检查 NVIDIA 显卡与驱动，当前可选 CPU" :
    !r.cuda ? "GPU 组件未就绪，当前可选 CPU" : "可选 CUDA 或 CPU";
  $("provider-note").textContent = "v" + r.version + " · " + stateNote;
  if (!$("runtime-dialog").open) return;
  $("edition").textContent = "MotionCapture " + r.version + " · " +
    (r.desktop ? (r.cuda_build ? "NVIDIA 版" : "CPU 版") : "源码版");
  $("environment").textContent = "Python " + r.python + " · OpenCV " + r.opencv +
    " · FFmpeg " + r.ffmpeg + " · ONNX Runtime " + (r.onnxruntime || "加载失败");
  $("capability").textContent = "USB 采集器" + (r.native ? "已找到" : "未找到") +
    " · " + (r.codecs ? "视频解码组件已找到" : "缺少解码组件") + " · " + stateNote;
  $("probe-device").textContent = $("provider").value.toUpperCase() + " · " +
    ($("anatomy").value === "anatomical" ? "168 点" : "133 点");
  $("run-probe").disabled = busy;
  $("cancel-components").hidden = info.job?.kind !== "components";
  $("cache-path").textContent = "当前缓存　" + r.cache;
  $("video-license").textContent = r.desktop ?
    "发行版使用 FFmpeg 动态库（LGPL 2.1 或更高版本）。源码和构建说明随对应 GitHub Release 提供。第三方许可见安装目录 notices。" :
    "源码环境使用本机的 PyAV 和 FFmpeg，实际组件以本地安装版本为准。";
  const message = $("runtime-progress");
  const result = r.probe?.error || (r.probe?.provider ?
    r.probe.provider + " 已运行 " + r.probe.models.join("、") : "");
  message.textContent = error || info.job?.label || result || info.notice ||
    "自检会复核本地文件，并用生成的输入运行所选模型。";
  message.classList.toggle("warning", !!(error || r.probe?.error));
  const key = JSON.stringify(r.modules);
  if (key !== componentKey) {
    $("module-list").replaceChildren();
    for (const [name, status] of Object.entries(r.modules)) {
      const [title, detail, required] = modules[name];
      const group = make("section");
      const heading = make("div", undefined, "row");
      heading.append(make("strong", title), make("span", moduleLabels[status], "module-" + status));
      const actions = make("div", undefined, "module-actions");
      const online = make("button", status === "invalid" ? "重新下载" : "下载");
      const local = make("button", "离线导入");
      local.title = "选择包含 " + required + " 的目录";
      local.setAttribute("aria-label", title + " 离线导入");
      online.setAttribute("aria-label", title + " 下载");
      online.onclick = () => prepareModule(name, true);
      local.onclick = () => prepareModule(name, false);
      actions.append(online, local);
      group.append(heading, make("p", detail), actions);
      $("module-list").append(group);
    }
    componentKey = key;
  }
  for (const button of all("#module-list button")) button.disabled = busy;
}

$("first-setup").onclick = $("manage-runtime").onclick = () => {
  if ($("config").open) $("config").close();
  error = "";
  $("runtime-dialog").showModal();
  runtimePanel(state);
};
$("run-probe").onclick = () => act("components", {
  operation: "verify",
  device: $("provider").value,
  anatomy: $("anatomy").value === "anatomical",
});
$("cancel-components").onclick = () => act("cancel-components");
