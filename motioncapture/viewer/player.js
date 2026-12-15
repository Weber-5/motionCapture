(() => {
  "use strict";
  const root = document.getElementById("mc-player");
  const data = JSON.parse(document.getElementById("mc-payload").textContent);
  const { cameras, frames } = data;
  const el = (id) => root.querySelector("#mc-" + id);
  const all = (query) => Array.from(root.querySelectorAll(query));
  const scene = el("scene"),
    curve = el("curve"),
    scrub = el("scrub");
  const end = frames.length - 1;
  const names = ["左膝", "右膝", "左肘", "右肘"];
  const triples = [
    [11, 13, 15],
    [12, 14, 16],
    [5, 7, 9],
    [6, 8, 10],
  ];
  const links = [
    [5, 6],
    [5, 7],
    [7, 9],
    [6, 8],
    [8, 10],
    [5, 11],
    [6, 12],
    [11, 12],
    [11, 13],
    [13, 15],
    [12, 14],
    [14, 16],
    [15, 19],
    [19, 17],
    [17, 18],
    [15, 17],
    [16, 22],
    [22, 20],
    [20, 21],
    [16, 20],
  ];
  const valid = (n) => Number.isFinite(n) && n !== -999999;
  const point = (p, i) => {
    const v = p.slice(i * 3, i * 3 + 3);
    return v.length === 3 && v.every(valid) ? v.map((x) => x / 1000) : null;
  };
  const mid = (a, b) => a && b && a.map((x, i) => (x + b[i]) / 2);
  const clamp = (val, lo, hi) => Math.max(lo, Math.min(hi, val));
  const seconds = (t) => t.toFixed(2) + " s";
  const angle = (a) => (valid(a) ? (a / 10).toFixed(1) + "°" : "—");
  const state = {
    mode: "body",
    joint: 0,
    camera: 0,
    index: data.source === "Pose2Sim" ? Math.round(end * 0.4) : 0,
    yaw: 1.84,
    markers: false,
    rate: 0.5,
  };
  const style = { hands: true, grid: true };
  let running = false,
    startClock = 0,
    startTime = 0,
    raf = 0;
  let palette = {};
  function colors() {
    const probe = document.createElement("span");
    root.append(probe);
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
    ]) {
      probe.style.color = "var(--mc-" + key + ")";
      palette[key] = getComputedStyle(probe).color;
    }
    probe.remove();
  }
  function surface(canvas) {
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    const dpr = Math.min(devicePixelRatio || 1, 2.5);
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.lineCap = ctx.lineJoin = "round";
    ctx.font = '12px -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif';
    return { ctx, w, h };
  }
  function line(ctx, a, b, color, width, alpha = 1) {
    if (!a || !b) return;
    ctx.globalAlpha = alpha;
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(b[0], b[1]);
    ctx.stroke();
    ctx.globalAlpha = 1;
  }
  function dot(ctx, p, r, color) {
    if (!p) return;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(p[0], p[1], r, 0, 2 * Math.PI);
    ctx.fill();
  }
  function label(ctx, str, x, y, color, align = "center") {
    ctx.fillStyle = color;
    ctx.textAlign = align;
    ctx.textBaseline = "middle";
    ctx.fillText(str, x, y);
  }
  function roundRect(ctx, x, y, w, h, r, color) {
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, r);
    ctx.fill();
  }
  function drawBody(frame) {
    const { ctx, w, h } = surface(scene);
    const p = Array.from({ length: frame.p.length / 3 }, (_, i) => point(frame.p, i));
    const center = mid(p[11], p[12]) || mid(p[5], p[6]) || p.find(Boolean);
    if (!center) {
      label(ctx, "此帧缺少多视角观测", w / 2, h / 2, palette.label);
      return;
    }
    const cs = Math.cos(state.yaw),
      sn = Math.sin(state.yaw);
    const ys = 0.19,
      yc = Math.sqrt(1 - ys * ys);
    const scale = Math.min(w / 2.12, (h - 60) / 1.98);
    const project = (v) => {
      if (!v) return null;
      const x = v[0] - center[0],
        y = v[1] - center[1],
        z = v[2] - center[2];
      const depth = sn * x - cs * y;
      return [
        w / 2 + (cs * x + sn * y) * scale,
        h * 0.51 + (ys * depth - yc * z) * scale,
        yc * depth + ys * z,
      ];
    };
    const q = p.map(project);
    const ground = [center[0], center[1], 0];
    if (style.grid) {
      ctx.save();
      const x = Math.round(center[0] * 2) / 2,
        y = Math.round(center[1] * 2) / 2;
      for (let i = -9; i <= 9; i++) {
        const a = x + i * 0.5,
          b = y + i * 0.5;
        line(ctx, project([a, y - 5, 0]), project([a, y + 5, 0]), palette.grid, 1, 0.65);
        line(ctx, project([x - 5, b, 0]), project([x + 5, b, 0]), palette.grid, 1, 0.65);
      }
      const fog = ctx.createLinearGradient(0, h * 0.38, 0, h * 0.87);
      fog.addColorStop(0, "transparent");
      fog.addColorStop(1, "black");
      ctx.globalCompositeOperation = "destination-in";
      ctx.fillStyle = fog;
      ctx.fillRect(0, 0, w, h);
      ctx.restore();
    }
    const shadow = project(ground);
    ctx.save();
    ctx.translate(shadow[0], shadow[1]);
    ctx.scale(1, 0.205);
    const fade = ctx.createRadialGradient(0, 0, 0, 0, 0, scale * 0.65);
    fade.addColorStop(0, palette.body);
    fade.addColorStop(1, "transparent");
    ctx.fillStyle = fade;
    ctx.globalAlpha = 0.13;
    ctx.fillRect(-scale, -scale, 2 * scale, 2 * scale);
    ctx.restore();

    const selected = triples[state.joint];
    const focus = selected[1];
    const hip = project(mid(p[11], p[12])),
      neck = project(mid(p[5], p[6]));
    const head = project(mid(p[3], p[4]) || mid(p[1], p[2]) || p[0]);
    const unit = clamp(scale / 188, 0.68, 1.2);
    const bones = [];
    for (const [a, b] of links) {
      if (!q[a] || !q[b]) continue;
      bones.push({
        a: q[a],
        b: q[b],
        width: (b >= 17 ? 4 : a >= 11 ? 10 : 7.5) * unit,
        focus: selected.includes(a) && selected.includes(b),
      });
    }
    if (hip && neck) bones.push({ a: neck, b: hip, width: 6 * unit });
    if (head && neck) bones.push({ a: head, b: neck, width: 7 * unit });
    if (style.hands) {
      for (const base of [23, 44]) {
        for (let finger = 0; finger < 5; finger++) {
          for (let j = 0; j < 4; j++) {
            const a = q[j === 0 ? base : base + finger * 4 + j],
              b = q[base + finger * 4 + j + 1];
            if (a && b) bones.push({ a, b, width: 1.55 * unit });
          }
        }
      }
    }
    bones.sort((a, b) => a.a[2] + a.b[2] - (b.a[2] + b.b[2]));
    for (const bone of bones) {
      const { a, b, width } = bone;
      const color = bone.focus ? palette.blue : palette.body;
      line(ctx, a, b, color, width, bone.focus ? 1 : clamp(0.89 + (a[2] + b[2]) * 0.21, 0.47, 1));
      if (width > 4)
        line(ctx, [a[0] - 1, a[1] - 1], [b[0] - 1, b[1] - 1], palette.glow, width * 0.24, 0.16);
    }
    if (head) {
      const radius = scale * 0.091;
      dot(ctx, head, radius, palette.body);
      if (q[0]) {
        const dx = q[0][0] - head[0],
          dy = q[0][1] - head[1],
          len = Math.max(1, Math.hypot(dx, dy));
        dot(
          ctx,
          [head[0] + (dx / len) * radius * 0.78, head[1] + (dy / len) * radius * 0.78],
          3 * unit,
          palette.glow,
        );
      }
    }
    for (let i = 5; i <= 22; i++) {
      if (!q[i]) continue;
      const r = i >= 17 ? 2.4 * unit : 5.6 * unit;
      dot(ctx, q[i], r + 1.1, palette.paper);
      dot(ctx, q[i], r, selected.includes(i) ? palette.blue : palette.body);
      if (i < 17) dot(ctx, q[i], r * 0.43, palette.paper);
    }
    if (state.markers && data.anatomy) {
      for (let i = 65; i < q.length; i++) {
        dot(ctx, q[i], 3.4 * unit, palette.paper);
        dot(ctx, q[i], 2.5 * unit, palette.point);
      }
    }
    if (q[focus]) {
      const spot = q[focus],
        sign = spot[0] < w / 2 ? -1 : 1;
      ctx.strokeStyle = palette.blue;
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.arc(spot[0], spot[1], 11 * unit, 0, Math.PI * 2);
      ctx.stroke();
      const text = names[state.joint] + "  " + angle(frame.a[state.joint]);
      const bw = ctx.measureText(text).width + 24;
      // Place the angle label away from the measured joints, including on small displays.
      let bx,
        by,
        best = Infinity;
      for (const side of [sign, -sign]) {
        for (const dy of [-25, 26, -58, 59, 0]) {
          const x = clamp(spot[0] + side * Math.min(114, w * 0.29) - bw / 2, 9, w - bw - 9);
          const y = clamp(spot[1] + dy - 14, 53, h - 65);
          let cost = (side === sign ? 0 : 6) + Math.abs(dy + 25) * 0.12;
          for (const v of q.slice(0, 65)) {
            if (!v) continue;
            const dx = Math.max(x - v[0], v[0] - x - bw, 0);
            const offY = Math.max(y - v[1], v[1] - y - 28, 0);
            cost += Math.max(0, 20 - Math.hypot(dx, offY)) * 2;
          }
          if (cost < best) {
            best = cost;
            bx = x;
            by = y;
          }
        }
      }
      line(ctx, spot, [bx + bw / 2, by + 14], palette.blue, 1.35, 0.85);
      roundRect(ctx, bx, by, bw, 28, 14, palette.blue);
      label(ctx, text, bx + bw / 2, by + 14, palette.paper);
    }
  }

  function drawRig(frame) {
    const { ctx, w, h } = surface(scene);
    const centers = cameras.map((c) => c.center);
    const xs = centers.map((c) => c[0]).concat([0]),
      ys = centers.map((c) => c[1]).concat([0]);
    const cx = (Math.max(...xs) + Math.min(...xs)) / 2,
      cy = (Math.max(...ys) + Math.min(...ys)) / 2;
    const scale = Math.min(
      (w - 95) / Math.max(1, Math.max(...xs) - Math.min(...xs)),
      (h - 152) / Math.max(1, Math.max(...ys) - Math.min(...ys)),
    );
    const pos = (p) => [w / 2 + (p[0] - cx) * scale, h * 0.49 - (p[1] - cy) * scale];
    for (let i = -12; i <= 12; i++) {
      line(ctx, pos([i, -16]), pos([i, 16]), palette.grid, 0.8, 0.78);
      line(ctx, pos([-16, i]), pos([16, i]), palette.grid, 0.8, 0.78);
    }
    const origin = pos([0, 0]);
    line(ctx, [origin[0] - 6, origin[1]], [origin[0] + 6, origin[1]], palette.label, 1.3);
    line(ctx, [origin[0], origin[1] - 6], [origin[0], origin[1] + 6], palette.label, 1.3);
    const hip = mid(point(frame.p, 11), point(frame.p, 12));
    const target = hip && pos(hip);
    const cam = cameras[state.camera],
      here = pos(cam.center);
    const dir = Math.atan2(-cam.dir[1], cam.dir[0]);
    const range = Math.hypot(here[0] - origin[0], here[1] - origin[1]);
    const spread = cam.halfAngle;
    ctx.fillStyle = palette.blue;
    ctx.globalAlpha = 0.09;
    ctx.beginPath();
    ctx.moveTo(...here);
    ctx.arc(...here, range * 1.25, dir - spread, dir + spread);
    ctx.closePath();
    ctx.fill();
    ctx.globalAlpha = 1;
    centers.forEach((center, i) => {
      const p = pos(center),
        color = i === state.camera ? palette.blue : palette.body;
      if (target)
        line(ctx, p, target, color, i === state.camera ? 1.6 : 1, i === state.camera ? 0.9 : 0.38);
      dot(ctx, p, 17, palette.paper);
      dot(ctx, p, 14, color);
      label(ctx, "" + (i + 1), p[0], p[1] + 0.5, palette.paper);
    });
    if (target) {
      dot(ctx, target, 10, palette.paper);
      dot(ctx, target, 7, palette.point);
      label(ctx, "骨盆中心", target[0], target[1] - 21, palette.ink);
    }
    const length = scale > 90 ? 0.5 : scale < 15 ? 2 : 1;
    line(ctx, [18, h - 45], [18 + length * scale, h - 45], palette.body, 2);
    label(ctx, length + " m", 18 + (length * scale) / 2, h - 59, palette.label);
  }

  function drawViews(frame) {
    const { ctx, w, h } = surface(scene);
    const cols = Math.min(cameras.length, w < 520 ? 2 : 4);
    const rows = Math.ceil(cameras.length / cols);
    const tileW = (w - 24) / cols,
      tileH = (h - 90) / rows;
    cameras.forEach((cam, index) => {
      const x = 12 + (index % cols) * tileW,
        y = 47 + Math.floor(index / cols) * tileH;
      const selected = index === state.camera,
        bg = selected ? palette.focus : palette.paper;
      roundRect(ctx, x + 3, y + 3, tileW - 6, tileH - 6, 13, bg);
      if (selected) {
        ctx.lineWidth = 1.6;
        ctx.strokeStyle = palette.blue;
        ctx.stroke();
      }
      label(ctx, "机位 " + (index + 1), x + tileW / 2, y + 20, selected ? palette.link : palette.ink);
      const uv = frame.uv[index],
        used = frame.used[index],
        [iw, ih] = cam.size;
      const fit = Math.min((tileW - 12) / iw, (tileH - 36) / ih);
      const pts = Array.from({ length: 23 }, (_, i) => {
        const u = uv[2 * i],
          v = uv[2 * i + 1];
        if (!valid(u) || !valid(v) || u < 0 || v < 0 || u >= iw || v >= ih) return null;
        return [x + tileW / 2 + (u - iw / 2) * fit, y + tileH / 2 + 13 + (v - ih / 2) * fit];
      });
      for (const [a, b] of links) line(ctx, pts[a], pts[b], palette.body, 2.55, 0.85);
      line(ctx, pts[0], mid(pts[5], pts[6]), palette.body, 2.5);
      pts.forEach((p, i) =>
        dot(ctx, p, i >= 5 && i <= 16 ? 2.75 : 1.65, used[i] ? palette.blue : palette.point),
      );
    });
  }
  function drawCurve() {
    const { ctx, w, h } = surface(curve);
    const values = frames.map((f) => f.a[state.joint]);
    const maximum = values.reduce((max, a) => (valid(a) ? Math.max(a, max) : max), 0);
    const top = Math.max(300, Math.ceil(maximum / 300) * 300);
    const xy = (a, i) => [28 + ((w - 35) * frames[i].t) / frames[end].t, h - 10 - (a * (h - 20)) / top];
    for (const v of [0, top]) {
      const y = xy(v, 0)[1];
      label(ctx, v / 10 + "°", 22, y, palette.label, "right");
      line(ctx, [28, y], [w - 6, y], palette.rule, 1);
    }
    let prev = null;
    for (let i = 0; i < values.length; i++) {
      const p = valid(values[i]) ? xy(values[i], i) : null;
      if (prev && p) line(ctx, prev, p, palette.blue, 2);
      prev = p;
    }
    const a = values[state.index],
      p = xy(valid(a) ? a : 0, state.index);
    line(ctx, [p[0], 5], [p[0], h - 5], palette.label, 1, 0.5);
    if (valid(a)) {
      dot(ctx, p, 5, palette.paper);
      dot(ctx, p, 3.5, palette.blue);
    }
  }

  function update() {
    const frame = frames[state.index];
    scrub.value = state.index;
    el("time").textContent = seconds(frame.t) + " / " + seconds(frames[end].t);
    el("frame").textContent = "第 " + (state.index + 1) + " / " + frames.length + " 帧";
    el("back").disabled = state.index === 0;
    el("next").disabled = state.index === end;
    if (state.mode === "body") {
      drawBody(frame);
      drawCurve();
      const id = triples[state.joint][1];
      all("[data-joint]").forEach((b, i) => (b.querySelector("span").textContent = angle(frame.a[i])));
      el("support").textContent = frame.n[id] + " / " + cameras.length;
      el("rms").textContent = valid(frame.e[id]) ? (frame.e[id] / 10).toFixed(1) + " px" : "—";
      el("curve-label").textContent = names[state.joint] + " · 弯曲角";
      scene.setAttribute("aria-label", names[state.joint] + "弯曲角 " + angle(frame.a[state.joint]));
    } else {
      if (state.mode === "rig") drawRig(frame);
      else drawViews(frame);
      const cam = cameras[state.camera],
        center = cam.center;
      const n = frame.used[state.camera].slice(5, 17).reduce((a, b) => a + b, 0);
      const entries =
        state.mode === "rig"
          ? [
              ["坐标 X", center[0].toFixed(2) + " m"],
              ["坐标 Y", center[1].toFixed(2) + " m"],
              ["高度 Z", center[2].toFixed(2) + " m"],
              ["距原点", Math.hypot(...center).toFixed(2) + " m"],
            ]
          : [
              ["画幅", cam.size.join(" × ")],
              ["主要点采纳数", n + " / 12"],
              ["时间", seconds(frame.t)],
            ];
      const details = el("details");
      if (details.childElementCount !== entries.length) {
        details.replaceChildren();
        for (const [key] of entries) {
          const row = document.createElement("div");
          row.className = "mc-line";
          const name = document.createElement("span");
          name.textContent = key;
          row.append(name, document.createElement("b"));
          details.append(row);
        }
      }
      entries.forEach((e, i) => (details.children[i].lastElementChild.textContent = e[1]));
      scene.setAttribute("aria-label", state.mode === "rig" ? "机位布局俯视图" : "各机位二维关键点");
    }
  }

  function layout() {
    const body = state.mode === "body",
      rig = state.mode === "rig";
    root.dataset.mode = state.mode;
    el("joints").hidden = !body;
    el("cameras").hidden = body;
    el("turn").hidden = !body;
    el("cam-title").textContent = rig ? "相机位置" : "二维关键点";
    el("markers").checked = state.markers;
    el("rate").value = String(state.rate);
    el("caption").textContent = body ? "三维骨架" : rig ? "俯视图 · 米" : "同步关键点";
    el("hint").textContent = body
      ? state.markers
        ? "橙色 · 预测解剖标志点"
        : "拖动旋转视角"
      : rig
        ? "扇形示意水平视场"
        : "蓝色已采纳 · 橙色未采纳";
    all("[data-mode]").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.mode === state.mode)),
    );
    all("[data-joint]").forEach((b, i) => b.setAttribute("aria-pressed", String(i === state.joint)));
    all("[data-camera]").forEach((b, i) => b.setAttribute("aria-pressed", String(i === state.camera)));
    update();
  }

  function save() {
    history.replaceState({ ...state }, "");
  }
  function restore(s) {
    if (s && typeof s === "object") {
      if (["rig", "views", "body"].includes(s.mode)) state.mode = s.mode;
      if (Number.isInteger(s.index)) state.index = clamp(s.index, 0, end);
      if (Number.isInteger(s.camera)) state.camera = clamp(s.camera, 0, cameras.length - 1);
      if (Number.isInteger(s.joint)) state.joint = clamp(s.joint, 0, 3);
      if ([0.25, 0.5, 1, 2].includes(s.rate)) state.rate = s.rate;
      if (Number.isFinite(s.yaw)) state.yaw = s.yaw;
      state.markers = data.anatomy && !!s.markers;
    }
    layout();
  }
  function play(on) {
    cancelAnimationFrame(raf);
    running = on;
    el("play-icon").setAttribute("d", on ? "M7 5h3v14H7zM15 5h3v14h-3z" : "M6.8 4.2 20 12 6.8 19.8Z");
    el("play").setAttribute("aria-label", on ? "暂停" : "播放");
    if (!on) return;
    if (state.index === end) state.index = 0;
    startTime = frames[state.index].t;
    startClock = performance.now();
    function tick(now) {
      if (!running) return;
      const t = startTime + ((now - startClock) * state.rate) / 1000;
      while (state.index < end && frames[state.index + 1].t <= t) state.index++;
      update();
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
  }
  scrub.max = end;
  el("source").textContent = data.source + " · " + cameras.length + " 机位";
  el("layer").hidden = !data.anatomy;
  cameras.forEach((c, i) => {
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.camera = i;
    b.textContent = "机位 " + (i + 1);
    b.setAttribute("aria-label", "机位 " + (i + 1) + " " + c.name);
    b.onclick = () => {
      state.camera = i;
      layout();
      save();
    };
    el("cam-list").append(b);
  });
  all("nav [data-mode]").forEach(
    (b) =>
      (b.onclick = () => {
        state.mode = b.dataset.mode;
        layout();
        save();
      }),
  );
  all("[data-joint]").forEach(
    (b) =>
      (b.onclick = () => {
        state.joint = Number(b.dataset.joint);
        layout();
        save();
      }),
  );
  el("markers").onchange = (e) => {
    state.markers = e.target.checked;
    layout();
    save();
  };
  el("back").onclick = () => {
    go(state.index - 1);
    save();
  };
  el("next").onclick = () => {
    go(state.index + 1);
    save();
  };
  el("play").onclick = () => {
    play(!running);
    if (!running) save();
  };
  el("rate").onchange = (e) => {
    state.rate = Number(e.target.value);
    if (running) play(true);
    save();
  };
  el("ccw").onclick = () => {
    state.yaw -= Math.PI / 6;
    update();
    save();
  };
  el("cw").onclick = () => {
    state.yaw += Math.PI / 6;
    update();
    save();
  };
  scrub.oninput = () => go(scrub.valueAsNumber);
  scrub.onchange = save;
  let drag = null;
  scene.onpointerdown = (e) => {
    if (state.mode !== "body") return;
    drag = [e.clientX, state.yaw];
    scene.setPointerCapture(e.pointerId);
  };
  scene.onpointermove = (e) => {
    if (drag) {
      state.yaw = drag[1] + (e.clientX - drag[0]) * 0.012;
      drawBody(frames[state.index]);
    }
  };
  scene.onlostpointercapture = () => {
    drag = null;
    save();
  };
  curve.onclick = (e) => {
    const rect = curve.getBoundingClientRect();
    const t = clamp((e.clientX - rect.left - 28) / (rect.width - 35), 0, 1) * frames[end].t;
    const index = frames.findIndex((f) => f.t >= t);
    go(index < 0 ? end : index);
    save();
  };
  colors();
  restore(history.state);
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    colors();
    update();
  });
  new ResizeObserver(update).observe(scene);
})();
