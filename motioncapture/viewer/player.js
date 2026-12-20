"use strict";

function motionAsset(data) {
  const ids = data.point_ids,
    count = ids?.quality?.length;
  const name = count === 168 ? "skeleton-anatomy.glb" : "skeleton.glb";
  if (
    (count !== 133 && count !== 168) ||
    data.anatomy !== (count === 168) ||
    (data.skeleton !== undefined && data.skeleton !== name)
  )
    throw Error("解析方式和骨架点数不匹配，请检查回放文件。");
  const points = data.catalog.points.filter((p) => p.index !== null);
  const positionIds = new Set([...ids.p, ...ids.face]);
  if (
    points.length !== count ||
    positionIds.size !== count ||
    ids.p.length + ids.face.length !== count ||
    points.some((p, i) => p.index !== i || p.id !== ids.quality[i] || !positionIds.has(p.id)) ||
    ids.d.some((id) => positionIds.has(id))
  )
    throw Error("解析点位编号有遗漏或重复，请检查回放文件。");
  return name;
}

function mountMotionPlayer(root, data, host = null) {
  if (!data?.point_ids || !data.catalog?.points || !data.frames?.length || !data.cameras?.length) {
    root.textContent = "此文件缺少点位编号映射或回放数据，无法可靠识别原始点位。请用原始录像重新导出。";
    return null;
  }
  const { frames, cameras, catalog, point_ids: ids } = data;
  const asset = motionAsset(data);
  const el = (id) => root.querySelector("#mc-" + id);
  const all = (s) => [...root.querySelectorAll(s)];
  const end = frames.length - 1,
    scene = el("scene"),
    scrub = el("scrub");
  const points = new Map(catalog.points.map((p) => [p.id, p]));
  const metrics = new Map(catalog.angles.map((a) => [a.id, a]));
  const lookup = (list) => new Map((list || []).map((id, i) => [id, i]));
  const quality = lookup(ids.quality),
    uvIndices = lookup(ids.uv),
    angles = lookup(data.angle_columns);
  const locationById = new Map();
  for (const field of ["p", "face", "d"]) {
    (ids[field] || []).forEach((id, index) => locationById.set(id, { field, offset: index * 3 }));
  }
  const valid = (n) => Number.isFinite(n) && n !== -999999;
  const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
  const seconds = (n) => (Number.isFinite(n) ? n.toFixed(3) + " s" : "—");
  const decimal = (value, suffix, places = 1) =>
    Number.isFinite(value) ? value.toFixed(places) + suffix : "—";
  function position(frame, id) {
    const entry = locationById.get(id);
    if (!entry) return null;
    const source = frame[entry.field];
    if (!source) return null;
    const j = entry.offset;
    if (!valid(source[j]) || !valid(source[j + 1]) || !valid(source[j + 2])) return null;
    return [source[j] / 1000, source[j + 1] / 1000, source[j + 2] / 1000];
  }
  function angleValue(frame, id) {
    const definition = metrics.get(id);
    if (!definition) return null;
    const raw = frame.a?.[angles.get(definition.column)];
    return valid(raw) ? raw / 10 : null;
  }
  const angleText = (frame, id) => decimal(angleValue(frame, id), "°");
  const homeYaw = data.source === "Pose2Sim" ? 1.84 : 1.04;
  const state = {
    mode: "body",
    id: 13,
    group: "下肢",
    search: "",
    details: false,
    quantity: "angle",
    camera: 0,
    index: data.source === "Pose2Sim" ? Math.round(end * 0.4) : 0,
    yaw: homeYaw,
    pitch: 0.16,
    markers: false,
    allPoints: false,
    zoom: false,
    rate: 0.5,
  };
  function labelFor(id) {
    if (
      id === "shoulder_center" &&
      (state.search.includes("颈") || (state.group === "头颈" && !state.search))
    )
      return "颈根参考点";
    return points.get(id)?.label || "不可用";
  }
  const palette = {};
  const model = {
    state,
    frames,
    cameras,
    points,
    metrics,
    palette,
    position,
    valid,
    labelFor,
    angleText,
    skeleton: host?.skeleton || embeddedSkeleton(),
    pointIds: ids.quality,
    rendererStatus(ok) {
      el("fallback").hidden = ok;
    },
    dark: false,
    angleValue,
    quality,
    uvIndices,
    viewHeight: 0.94,
    floor: 0,
  };
  // A single framing for the whole take avoids camera bobbing and keeps raised hands visible.
  for (const frame of frames) {
    for (const id of [0, 7, 8, 9, 10, 99, 120]) {
      const p = position(frame, id);
      if (p && p[2] < 2.6) model.viewHeight = Math.max(model.viewHeight, (p[2] + 0.1) / 2);
    }
  }
  const stage = createMotionScene(scene, model);
  scene.dataset.asset = asset;
  scene.dataset.points = ids.quality.length;
  el("model-name").textContent = data.anatomy ? "解剖骨架 · 168 点" : "基础骨架 · 133 点";
  el("model-name").title = data.anatomy ? "YOLOX + RTMW-L + SynthPose-B" : "YOLOX + RTMW-L";
  const method = { joint: "多视角 · 骨长与时序联合优化", robust: "鲁棒多视角 · 逐帧", classic: "原版 DLT · 逐帧" }[data.reconstruction];
  if (method) {
    el("method").textContent = method;
    el("method").hidden = false;
  }
  const graph = createMotionCurve(el("curve"), model);
  const scheme = matchMedia("(prefers-color-scheme: dark)");
  const prefKey = "motioncapture-appearance-v1";
  const quick = [13, 14, 7, 8];
  let pref,
    running = false,
    raf = 0,
    drag = null,
    disposed = false,
    optionButtons = [];
  const listen = new AbortController();

  function save() {
    if (host) return;
    try {
      history.replaceState({ ...state }, "");
    } catch {
      /* private file contexts */
    }
  }
  function restore() {
    if (host) return;
    let s;
    try {
      s = history.state;
      pref = localStorage.getItem(prefKey);
    } catch {
      /* session only */
    }
    if (!s || typeof s !== "object") return;
    if (["body", "rig", "views"].includes(s.mode)) state.mode = s.mode;
    if (points.has(s.id)) state.id = s.id;
    if (catalog.groups.includes(s.group)) state.group = s.group;
    if (typeof s.search === "string") state.search = s.search;
    if (Number.isInteger(s.index)) state.index = clamp(s.index, 0, end);
    if (Number.isInteger(s.camera)) state.camera = clamp(s.camera, 0, cameras.length - 1);
    if (Number.isFinite(s.yaw)) state.yaw = s.yaw;
    if (Number.isFinite(s.pitch)) state.pitch = clamp(s.pitch, -0.46, 0.78);
    if ([0.25, 0.5, 1, 2].includes(s.rate)) state.rate = s.rate;
    state.details = !!s.details;
    state.markers = !!data.anatomy && !!s.markers;
    state.allPoints = !!s.allPoints;
    state.zoom = !!s.zoom;
    state.quantity = s.quantity === "position" || !metrics.has(state.id) ? "position" : "angle";
  }
  function theme(choice) {
    const mode = choice === "dark" || choice === "light" ? choice : scheme.matches ? "dark" : "light";
    root.dataset.theme = mode;
    model.dark = mode === "dark";
    for (const name of ["dark", "light"]) el(name).setAttribute("aria-pressed", name === mode);
    const style = getComputedStyle(root);
    for (const key of [
      "ink",
      "label",
      "blue",
      "link",
      "paper",
      "base",
      "grid",
      "body",
      "point",
      "glow",
      "focus",
      "rule",
      "bone",
      "light",
      "dark",
      "teal",
    ]) {
      palette[key] = style.getPropertyValue("--mc-" + key).trim();
    }
    if (palette.paper) update();
  }
  for (const mode of ["dark", "light"])
    el(mode).onclick = () => {
      pref = mode;
      try {
        localStorage.setItem(prefKey, mode);
      } catch {
        /* apply for this tab */
      }
      theme(mode);
    };
  scheme.addEventListener(
    "change",
    () => {
      if (!host && !pref) theme();
    },
    { signal: listen.signal },
  );

  function setText(node, value) {
    if (node.textContent !== value) node.textContent = value;
  }
  function button(title, onClick) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = title;
    b.onclick = onClick;
    return b;
  }
  const inGroup = (p, group) => p.group === group || (p.id === "shoulder_center" && group === "头颈");
  const norm = (s) =>
    String(s)
      .toLowerCase()
      .replace(/[\s·侧]/g, "");
  function matches(p, query) {
    return [p.label, p.id, ...(p.aliases || [])].some((name) => norm(name).includes(query));
  }
  function choose(id, fromCanvas = false) {
    const item = points.get(id);
    if (!item) return;
    const previous = state.group,
      oldSearch = state.search;
    if (!inGroup(item, state.group)) state.group = item.group;
    if (id === "shoulder_center" && state.search.includes("颈")) state.group = "头颈";
    if (fromCanvas && !matches(item, norm(state.search))) state.search = "";
    if (previous !== state.group) state.details = false;
    if (item.detail) state.details = true;
    if (item.source === "SynthPose") state.markers = true;
    state.id = id;
    state.quantity = metrics.has(id) ? "angle" : "position";
    const refresh = previous !== state.group || oldSearch !== state.search || fromCanvas;
    if (refresh) options();
    layout();
    if (fromCanvas) {
      const target = optionButtons.find((entry) => entry.id === id)?.button;
      if (target) target.scrollIntoView({ block: "nearest" });
    }
    save();
  }
  function option(item, parent) {
    const id = item.id;
    const name = labelFor(id);
    const b = button(name, () => choose(id));
    b.setAttribute("aria-label", name);
    b.dataset.point = String(id);
    b.title = name + " · " + (item.rule || item.source + " #" + String(id));
    const span = document.createElement("span");
    if (metrics.has(id)) b.append(span);
    optionButtons.push({ id, button: b, span });
    parent.append(b);
  }
  function options() {
    const query = norm(state.search);
    const list = el("list"),
      more = el("more"),
      shortcuts = el("quick");
    list.replaceChildren();
    shortcuts.replaceChildren();
    optionButtons = [];
    el("search").value = state.search;
    for (const b of all("[data-group]")) b.setAttribute("aria-pressed", state.group === b.dataset.group);
    let detailCount = 0;
    const candidates = catalog.points.filter((p) => (query ? matches(p, query) : inGroup(p, state.group)));
    const sortRank = (p) => {
      if (query) return norm(p.label) === query ? -2 : norm(p.label).startsWith(query) ? -1 : 0;
      if (p.source === "derived") return state.group === "躯干" ? -1 : 1;
      return p.detail ? 2 : 0;
    };
    candidates.sort((a, b) => sortRank(a) - sortRank(b));
    for (const item of candidates) {
      if (item.detail && !query) {
        ++detailCount;
        if (!state.details) continue;
      }
      option(item, list);
    }
    if (!list.children.length) list.textContent = "未找到匹配点位";
    more.hidden = detailCount === 0;
    more.textContent =
      (state.details ? "收起" : "展开") +
      (state.group === "手部" ? "手指" : state.group === "头颈" ? "面部" : "标志点") +
      "细节 · " +
      detailCount;
    more.setAttribute("aria-expanded", state.details);
    if (!query) {
      for (const id of quick) if (!optionButtons.some((b) => b.id === id)) option(points.get(id), shortcuts);
    }
    shortcuts.hidden = !shortcuts.children.length;
    el("options").scrollTop = 0;
  }
  for (const group of catalog.groups) {
    const b = button(group, () => {
      state.group = group;
      state.search = "";
      state.details = false;
      options();
      update();
      save();
    });
    b.dataset.group = group;
    el("groups").append(b);
  }
  el("more").onclick = () => {
    state.details = !state.details;
    options();
    update();
    save();
  };
  el("search").oninput = (e) => {
    state.search = e.target.value;
    options();
    update();
    save();
  };
  el("switch").onclick = () => {
    state.quantity = state.quantity === "angle" ? "position" : "angle";
    update();
    save();
  };

  function qualityAt(frame, id) {
    const i = quality.get(id),
      rms = frame.e?.[i],
      ray = frame.ray?.[i];
    const names = cameras.filter((_, v) => frame.used?.[v]?.[i] === 1).map((c) => c.name);
    return {
      views: frame.n?.[i],
      rms: valid(rms) ? rms / 10 : null,
      ray: valid(ray) ? ray / 10 : null,
      names,
    };
  }
  function updateMeasurement(frame) {
    const measured = stage.validPoints;
    setText(el("coverage"), "本帧有效 " + measured + " / " + ids.quality.length);
    const id = state.id,
      item = points.get(id),
      definition = metrics.get(id);
    const xyz = position(frame, id),
      derived = item.source === "derived",
      isAngle = state.quantity === "angle";
    const title = labelFor(id);
    el("zoom").disabled = !xyz && !state.zoom;
    const m = qualityAt(frame, id);
    const source = derived
      ? "派生 · " + item.rule
      : item.source === "SynthPose"
        ? item.source + " · " + id.split(":")[1]
        : item.source + " · " + id;
    const value = angleText(frame, id);
    for (const entry of optionButtons) {
      entry.button.setAttribute("aria-pressed", entry.id === id);
      if (metrics.has(entry.id)) setText(entry.span, angleText(frame, entry.id));
    }
    setText(el("curve-label"), isAngle ? definition.label : title + " · XYZ 轨迹");
    setText(el("value"), isAngle ? value : xyz ? "m" : "—");
    setText(el("point-info"), source);
    el("switch").hidden = !definition;
    setText(el("switch"), isAngle ? "查看位置" : "查看角度");
    const axes = ["X", "Y", "Z"];
    for (let j = 0; j < 3; j++) {
      const node = el("position").children[j];
      setText(node, axes[j] + " " + decimal(xyz?.[j], " m", 3));
    }
    const missing = !xyz
      ? derived
        ? "缺测，所需原始点不完整"
        : !locationById.has(id)
          ? "此文件没有提供该点坐标"
          : "缺测，有效观测不足"
      : isAngle && value === "—"
        ? "夹角缺测，邻点缺失或向量过短。位置仍有效。"
        : "";
    setText(el("reason"), missing);
    el("reason").hidden = !missing;
    setText(
      el("support"),
      derived ? "不适用" : Number.isInteger(m.views) ? m.views + " / " + cameras.length : "不可用",
    );
    el("support").title = m.names.join("、");
    setText(el("rms"), derived ? "不适用" : !valid(m.views) || !frame.e ? "不可用" : decimal(m.rms, " px"));
    el("rms").title = derived ? "由两个三维点计算" : "最大有效射线锐夹角 " + decimal(m.ray, "°");
    setText(el("original"), seconds(frame.source_s));
    scene.setAttribute(
      "aria-label",
      "三维骨架 · " +
        title +
        " · " +
        (isAngle ? value : xyz ? xyz.map((v) => v.toFixed(3)).join(", ") + " m" : "缺测"),
    );
    graph.draw();
  }
  function updateCamera(frame) {
    const cam = cameras[state.camera],
      c = cam.center;
    const n = frame.used?.[state.camera];
    const support = n ? Array.from({ length: 12 }, (_, i) => n[quality.get(i + 5)]) : [];
    const entries =
      state.mode === "rig"
        ? [
            ["坐标 X", c[0].toFixed(3) + " m"],
            ["坐标 Y", c[1].toFixed(3) + " m"],
            ["高度 Z", c[2].toFixed(3) + " m"],
            ["距原点", Math.hypot(...c).toFixed(3) + " m"],
          ]
        : [
            ["画幅", cam.size.join(" × ")],
            [
              "主要点采纳数",
              support.length && support.every(Number.isInteger)
                ? support.reduce((a, b) => a + b, 0) + " / 12"
                : "不可用",
            ],
            ["时间", seconds(frame.t)],
          ];
    const details = el("details");
    if (details.childElementCount !== entries.length) {
      details.replaceChildren();
      for (const [key] of entries) {
        const row = document.createElement("div");
        row.className = "mc-line";
        row.append(key, document.createElement("b"));
        details.append(row);
      }
    }
    entries.forEach(([_, v], i) => setText(details.children[i].lastChild, v));
    scene.setAttribute("aria-label", state.mode === "rig" ? "机位布局俯视图" : "各机位二维关键点");
  }
  function update() {
    if (disposed) return;
    const frame = frames[state.index];
    scrub.value = state.index;
    setText(el("time"), seconds(frame.t) + " / " + seconds(frames[end].t));
    setText(el("frame"), "第 " + (state.index + 1) + " / " + frames.length + " 帧");
    el("back").disabled = state.index === 0;
    el("next").disabled = state.index === end;
    if (palette.paper) stage.draw(frame);
    if (state.mode === "body") updateMeasurement(frame);
    else updateCamera(frame);
  }
  function layout() {
    const body = state.mode === "body",
      rig = state.mode === "rig";
    root.dataset.mode = state.mode;
    el("joints").hidden = !body;
    el("cameras").hidden = body;
    el("turn").hidden = !body;
    el("profile").hidden = !body;
    el("points").setAttribute("aria-pressed", state.allPoints);
    el("zoom").setAttribute("aria-pressed", state.zoom);
    el("plus").toggleAttribute("hidden", state.zoom);
    el("cam-title").textContent = rig ? "相机位置" : "二维关键点";
    el("markers").checked = state.markers;
    el("rate").value = String(state.rate);
    el("caption").textContent = body ? el("model-name").title : rig ? "俯视图 · 米" : "同步关键点";
    el("hint").textContent = body
      ? [state.allPoints && "绿色为 RTMW 点", state.markers && "橙色为解剖标志点", "点选关节 · 拖动旋转视角"]
          .filter(Boolean)
          .join(" · ")
      : rig
        ? "扇形示意水平视场"
        : "蓝色已采纳 · 橙色未采纳";
    for (const b of all("nav [data-mode]")) b.setAttribute("aria-pressed", b.dataset.mode === state.mode);
    all("[data-camera]").forEach((b, i) => b.setAttribute("aria-pressed", i === state.camera));
    update();
  }

  function play(on) {
    cancelAnimationFrame(raf);
    running = on;
    el("play-icon").setAttribute("d", on ? "M7 5h3v14H7zM15 5h3v14h-3z" : "M6.8 4.2 20 12 6.8 19.8Z");
    el("play").setAttribute("aria-label", on ? "暂停" : "播放");
    if (!on) return;
    if (state.index === end) state.index = 0;
    const first = frames[state.index].t,
      start = performance.now();
    update();
    function tick(now) {
      if (!running || disposed) return;
      const t = first + ((now - start) * state.rate) / 1000;
      const previous = state.index;
      while (state.index < end && frames[state.index + 1].t <= t) state.index++;
      if (previous !== state.index) update();
      if (state.index === end) {
        play(false);
        save();
      } else raf = requestAnimationFrame(tick);
    }
    raf = requestAnimationFrame(tick);
  }
  function go(i) {
    play(false);
    state.index = clamp(i, 0, end);
    update();
    save();
  }
  function turn(amount) {
    state.yaw += amount;
    update();
    save();
  }
  scrub.max = end;
  scrub.oninput = () => go(scrub.valueAsNumber);
  el("source").textContent = data.source + " · " + cameras.length + " 机位";
  if (data.timing_warning) {
    el("source").textContent += " · 电脑对时未验证";
    el("source").title = data.timing_warning;
  }
  el("layer").hidden = !data.anatomy;
  for (const axis of ["x", "y", "z"]) {
    const node = document.createElement("span");
    node.dataset.axis = axis;
    el("position").append(node);
  }
  cameras.forEach((camera, i) => {
    const b = button("机位 " + (i + 1), () => {
      state.camera = i;
      layout();
      save();
    });
    b.dataset.camera = i;
    b.setAttribute("aria-label", "机位 " + (i + 1) + " " + camera.name);
    el("cam-list").append(b);
  });
  for (const b of all("nav [data-mode]"))
    b.onclick = () => {
      state.mode = b.dataset.mode;
      layout();
      save();
    };
  el("markers").onchange = (e) => {
    state.markers = e.target.checked;
    layout();
    save();
  };
  el("points").onclick = () => {
    state.allPoints = !state.allPoints;
    layout();
    save();
  };
  el("zoom").onclick = () => {
    state.zoom = !state.zoom;
    layout();
    save();
  };
  el("back").onclick = () => go(state.index - 1);
  el("next").onclick = () => go(state.index + 1);
  el("play").onclick = () => {
    play(!running);
    save();
  };
  el("rate").onchange = (e) => {
    state.rate = Number(e.target.value);
    if (running) play(true);
    save();
  };
  el("ccw").onclick = () => turn(-Math.PI / 6);
  el("cw").onclick = () => turn(Math.PI / 6);
  el("reset").onclick = () => {
    state.yaw = homeYaw;
    state.pitch = 0.16;
    state.zoom = false;
    layout();
    save();
  };
  scene.onpointerdown = (e) => {
    if (state.mode !== "body" || e.button !== 0) return;
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, yaw: state.yaw, pitch: state.pitch, moved: false };
    scene.setPointerCapture(e.pointerId);
  };
  scene.onpointermove = (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const dx = e.clientX - drag.x,
      dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 5) return;
    drag.moved = true;
    state.yaw = drag.yaw + dx * 0.012;
    state.pitch = clamp(drag.pitch + dy * 0.005, -0.46, 0.78);
    stage.draw(frames[state.index]);
  };
  scene.onpointerup = (e) => {
    if (!drag || drag.id !== e.pointerId) return;
    if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 5) {
      const rect = scene.getBoundingClientRect();
      const id = stage.pick(e.clientX - rect.left, e.clientY - rect.top);
      if (id !== undefined) choose(id, true);
    }
    drag = null;
    save();
  };
  scene.onlostpointercapture = () => {
    drag = null;
  };
  scene.onkeydown = (e) => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      turn(((e.key === "ArrowRight" ? 1 : -1) * Math.PI) / 6);
    } else if (e.key === "Home") el("reset").click();
  };
  el("curve").onclick = (e) => go(graph.seek(e.clientX));
  root.dataset.embedded = String(!!host);
  if (host) {
    for (const option of host.trials) el("trial").add(new Option(option.name, option.id));
    el("trial").value = host.current;
    el("trial").onchange = () => host.select(el("trial").value);
  } else {
    el("trial").add(new Option(data.trial || data.source, "current"));
  }
  configureMotionExports(el, host, model, qualityAt, () => {
    play(false);
    save();
  });
  restore();
  options();
  theme(host ? host.theme : pref);
  layout();
  const observer = new ResizeObserver(update);
  observer.observe(scene);
  observer.observe(el("curve"));
  window.addEventListener("pagehide", save, { signal: listen.signal });
  return {
    theme,
    pause() {
      play(false);
    },
    dispose() {
      disposed = true;
      cancelAnimationFrame(raf);
      observer.disconnect();
      listen.abort();
      stage.dispose();
    },
  };
}

function embeddedSkeleton() {
  const blob = document.getElementById("mc-glb");
  if (!blob) return null;
  const raw = atob(blob.textContent.trim()),
    bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes.buffer;
}

if (document.getElementById("mc-payload")) {
  const root = document.getElementById("mc-player");
  try {
    mountMotionPlayer(root, JSON.parse(document.getElementById("mc-payload").textContent));
  } catch (error) {
    root.textContent = "无法载入回放。" + error.message;
  }
}
