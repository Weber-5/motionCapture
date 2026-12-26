"use strict";

const modules = {
  basic: ["基础人体", "133 点 · 238 MiB", "det.onnx 和 pose.onnx", "OpenMMLab"],
  anatomy: ["解剖标志点", "168 点 · 344 MiB", "synthpose.onnx", "Hugging Face"],
  demo: ["公开样例", "Pose2Sim · 4 MiB", "calibration 和 videos 子目录", "Pose2Sim"],
  gpu: ["NVIDIA 运行库", "CUDA 12.6 + cuDNN 9 · 1.15 GiB", "五个 NVIDIA wheel 文件", "NVIDIA（PyPI）"],
};
const moduleLabels = { present: "已安装", verified: "已校验", missing: "未安装", invalid: "需修复" };
let gpuWasReady;
let componentKey = "";
let setupIntent = "";
let managingModules = false;

function missingComponents(demo) {
  const required = ["basic"];
  if ($("anatomy").value === "anatomical") required.push("anatomy");
  if (demo) required.push("demo");
  return required.filter((name) => !["present", "verified"].includes(state.runtime.modules[name]));
}

function showRuntime(intent = "") {
  if (!state) return;
  if ($("config").open) $("config").close();
  error = "";
  setupIntent = intent;
  managingModules = false;
  $("runtime-dialog").showModal();
  $("runtime-dialog").scrollTop = 0;
  runtimePanel(state);
}

async function prepareModule(group, download) {
  if (choosingDirectory || state.job || state.recording) return;
  error = "";
  if (download) {
    const [title, size, , source] = modules[group];
    const space = group === "gpu" ? "，请预留 3 GB" : "";
    if (!confirm("从 " + source + " 下载" + title + "？\n" + size + space +
        "。请确认接受相应的使用条款。")) return;
    await act("components", { operation: "prepare", group, download: true });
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

function renderModules(r) {
  const key = JSON.stringify([r.modules, r.gpu_source, managingModules]);
  if (key === componentKey) return;
  const list = $("module-list");
  const ready = Object.values(r.modules).every((v) => v === "present" || v === "verified");
  $("manage-installed").hidden = !ready;
  $("manage-installed").textContent = managingModules ? "完成" : "管理";
  $("manage-installed").setAttribute("aria-expanded", String(managingModules));
  list.classList.toggle("compact", ready && !managingModules);
  const focused = list.contains(document.activeElement) && document.activeElement.id;
  list.replaceChildren();
  for (const [name, [title, detail, required]] of Object.entries(modules)) {
    const status = r.modules[name];
    if (!status) continue;
    const row = make("section");
    const label = make("div", undefined, "module-label");
    const system = name === "gpu" && r.gpu_source === "system";
    label.append(make("strong", title), make("small", system ? "使用系统 CUDA 和 cuDNN" : detail));
    const badge = make("span", moduleLabels[status], "module-status module-" + status);
    const actions = make("div", undefined, "module-actions");
    const online = make("button", status === "invalid" ? "重装" : "下载");
    const local = make("button", "导入");
    online.id = "download-" + name;
    local.id = "import-" + name;
    local.title = "选择包含 " + required + " 的目录";
    local.setAttribute("aria-label", title + " 离线导入");
    online.setAttribute("aria-label", title + " 下载");
    online.onclick = () => prepareModule(name, true);
    local.onclick = () => prepareModule(name, false);
    actions.append(online, local);
    row.append(label, badge, actions);
    list.append(row);
  }
  if (focused) $(focused)?.focus({ preventScroll: true });
  componentKey = key;
}

function backendNote(r) {
  if (!r.cpu) return "推理模块不可用";
  if (!r.cuda_build) return r.adapter ? "GPU 需要 NVIDIA 版" : "CPU 版";
  if (!r.driver) return "未检测到可用的 NVIDIA 驱动";
  if (r.driver < 12000) return "请升级 NVIDIA 驱动";
  if (!r.cuda) return r.modules.gpu === "invalid" ? "请修复运行库" : "待安装 NVIDIA 运行库";
  if (r.probe?.device === "cuda" && r.probe.detail) return "CUDA 自检失败";
  return "CUDA 可用";
}

function runtimePanel(info) {
  const r = info.runtime;
  if (!r) return;
  const cuda = $("provider").querySelector('option[value="cuda"]');
  cuda.disabled = !r.cuda;
  cuda.textContent = r.cuda ? "CUDA · NVIDIA" : "CUDA · 未就绪";
  if (r.cuda !== gpuWasReady) {
    gpuWasReady = r.cuda;
    $("provider").value = r.cuda ? "cuda" : "cpu";
  }
  const busy = !!info.job || !!info.recording || choosingDirectory;
  const needsBasic = ["missing", "invalid"].includes(r.modules.basic);
  $("first-setup").hidden = page !== "equipment" || !needsBasic;
  $("first-setup").disabled = busy;
  $("provider-note").textContent = backendNote(r);
  $("demo-label").textContent = missingComponents(true).length ? "准备公开样例" : "解析公开样例";
  if (!$("runtime-dialog").open) return;

  const device = $("provider").value;
  const anatomy = $("anatomy").value === "anatomical";
  const driver = r.driver && (Math.floor(r.driver / 1000) + "." + Math.floor(r.driver % 1000 / 10));
  $("adapter").textContent = r.adapter || (driver ? "NVIDIA GPU" : "CPU");
  $("capability").textContent = [
    driver && "驱动支持 CUDA " + driver,
    r.toolkit && "Toolkit " + r.toolkit,
    r.gpu_source === "system" && "系统运行库",
  ].filter(Boolean).join(" · ");
  const hint = r.cuda || (!r.cuda_build && !r.adapter) ? "" : "　" + backendNote(r);
  $("probe-device").textContent = device.toUpperCase() + " · " + (anatomy ? "168 点" : "133 点") + hint;
  $("run-probe").disabled = busy;
  $("import-bundle").disabled = busy;
  $("cancel-components").hidden = info.job?.kind !== "components";
  $("edition").textContent = "MotionCapture " + r.version + " · " +
    (r.desktop ? (r.cuda_build ? "NVIDIA 版" : "CPU 版") : "源码版");
  $("environment").textContent = "Python " + r.python + " · OpenCV " + r.opencv +
    " · FFmpeg " + r.ffmpeg + " · ONNX Runtime " + (r.onnxruntime || "加载失败");
  $("capture-info").textContent = "USB 采集器" + (r.native ? "正常" : "缺失") +
    " · 视频解码" + (r.codecs ? "正常" : "缺失");
  $("cache-path").textContent = "缓存　" + r.cache;
  $("video-license").textContent = r.desktop ?
    "FFmpeg 动态库采用 LGPL 2.1 或更高版本。源码随发行版提供，许可见安装目录 notices。" :
    "源码版使用本机 PyAV 和 FFmpeg。";

  const message = $("runtime-progress");
  const checking = info.job?.kind === "components";
  const feedback = info.feedback?.kind === "components" ? info.feedback : null;
  const probe = r.probe?.device === device && r.probe.anatomy === anatomy ? r.probe : null;
  const needed = setupIntent ? missingComponents(setupIntent === "demo") : [];
  const tip = needed.length ? "请先安装" + needed.map((key) => modules[key][0]).join("、") + "。" : "";
  const passed = probe?.provider ? device.toUpperCase() + " 自检通过 · " + probe.models.length + " 个模型" : "";
  const text = error || (checking ? info.job.label : "") ||
    (feedback?.failed && feedback.message) || tip || probe?.error || passed || feedback?.message || "";
  if (message.textContent !== text) message.textContent = text;
  message.classList.toggle("warning", !checking && !!(error || probe?.error || feedback?.failed || tip));
  $("probe-detail").hidden = !probe;
  $("probe-detail").textContent = probe?.detail ||
    (probe?.provider ? probe.provider + " · " + probe.models.join(" · ") : "");
  renderModules(r);
  for (const button of all("#module-list button")) button.disabled = busy;
}

$("first-setup").onclick = () => showRuntime("solve");
$("manage-runtime").onclick = () => showRuntime();
$("import-bundle").onclick = () => prepareModule("bundle", false);
$("manage-installed").onclick = () => {
  managingModules = !managingModules;
  runtimePanel(state);
};
$("run-probe").onclick = () => {
  setupIntent = "";
  act("components", {
    operation: "verify",
    device: $("provider").value,
    anatomy: $("anatomy").value === "anatomical",
  });
};
$("cancel-components").onclick = () => act("cancel-components");
$("anatomy").onchange = () => runtimePanel(state);
