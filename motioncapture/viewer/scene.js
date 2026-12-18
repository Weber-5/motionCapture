"use strict";
function createMotionScene(scene, model) {
  const {
    cameras,
    state,
    position,
    points,
    quality,
    uvIndices,
    palette,
    valid,
    angleText,
    metrics,
    labelFor,
  } = model;
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const mid = (a, b) => a && b && a.map((x, i) => (x + b[i]) / 2);
  let targets = [];
  const rig = model.skeleton ? loadMotionSkeleton(model.skeleton, model.pointIds) : null;
  let validPoints = 0,
    disposed = false,
    lastFrame = null,
    retried = false;
  let mesh = rig && createBlenderRenderer(rig, recover);
  function rendererStatus(ok) {
    scene.dataset.renderer = ok ? "blender-glb" : "canvas";
    if (ok) scene.dataset.bones = mesh.count;
    else delete scene.dataset.bones;
    model.rendererStatus(ok);
  }
  rendererStatus(!!mesh);
  // A browser can replace the graphics device just after the first draw.
  // Retry once with the decoded asset. Never label the canvas fallback as GLB.
  function recover() {
    if (disposed) return;
    mesh = null;
    rendererStatus(false);
    requestAnimationFrame(() => {
      if (disposed) return;
      if (!retried) {
        retried = true;
        mesh = createBlenderRenderer(rig, recover);
        rendererStatus(!!mesh);
      }
      if (lastFrame && state.mode === "body") {
        targets = [];
        drawBody(lastFrame);
      }
    });
  }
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

  function ball(ctx, p, r, main, hi, lo) {
    if (!p) return;
    const fill = ctx.createRadialGradient(p[0] - 0.37 * r, p[1] - 0.46 * r, r * 0.1, p[0], p[1], r);
    fill.addColorStop(0, hi);
    fill.addColorStop(0.5, main);
    fill.addColorStop(1, lo);
    dot(ctx, p, r, fill);
  }
  function segment(ctx, a, b, width, focus, opacity) {
    const dx = b[0] - a[0],
      dy = b[1] - a[1],
      length = Math.hypot(dx, dy);
    if (length < 0.5) return;
    const nx = ((dy / length) * width) / 2,
      ny = ((-dx / length) * width) / 2;
    const fill = ctx.createLinearGradient(a[0] + nx, a[1] + ny, a[0] - nx, a[1] - ny);
    fill.addColorStop(0, focus ? "#63b9ff" : palette.light);
    fill.addColorStop(0.4, focus ? "#0a85ff" : palette.bone);
    fill.addColorStop(1, focus ? "#004ac6" : palette.dark);
    line(ctx, a, b, fill, width, opacity);
  }
  function drawBody(frame) {
    const { ctx, w, h } = surface(scene);
    if (w < 4 || h < 4) return;
    const p = Object.create(null);
    for (const { id } of points.values()) p[id] = position(frame, id);
    validPoints = model.pointIds.reduce((n, id) => n + (p[id] ? 1 : 0), 0);
    const center = p.pelvis_center || p.shoulder_center || Object.values(p).find(Boolean);
    if (!center) {
      label(ctx, "此帧缺少有效的多视角观测", w / 2, h / 2, palette.label);
      return;
    }
    // Full-body view preserves squat height. The optional close-up moves the
    // camera, never the data. Missing points revert to the full-body view.
    const selected = state.id,
      definition = metrics.get(selected);
    const close = state.zoom && p[selected];
    const cameraCenter = close || [center[0], center[1], model.viewHeight];
    const cs = Math.cos(state.yaw),
      sn = Math.sin(state.yaw);
    const ys = Math.sin(state.pitch),
      yc = Math.cos(state.pitch);
    const baseScale = Math.max(1, Math.min((w - 46) / 2.24, (h - 56) / (model.viewHeight * 2 + 0.2)));
    const scale = baseScale * (close ? 3 : 1);
    const project = (v) => {
      if (!v) return null;
      const x = v[0] - cameraCenter[0],
        y = v[1] - cameraCenter[1],
        z = v[2] - cameraCenter[2];
      const depth = sn * x - cs * y;
      const d = yc * depth + ys * z;
      const factor = (scale * 5) / Math.max(2.6, 5 - d);
      return [w * 0.5 + (cs * x + sn * y) * factor, h * 0.52 + (ys * depth - yc * z) * factor, d];
    };
    const q = Object.create(null);
    for (const id of Object.keys(p)) q[id] = project(p[id]);
    const ground = project([center[0], center[1], model.floor]);
    ctx.save();
    const cx = Math.round(center[0] * 2) / 2,
      cy = Math.round(center[1] * 2) / 2;
    for (let i = -12; i <= 12; i++) {
      const x = cx + i * 0.4,
        y = cy + i * 0.4;
      line(ctx, project([x, cy - 5, model.floor]), project([x, cy + 5, model.floor]), palette.grid, 1, 0.62);
      line(ctx, project([cx - 5, y, model.floor]), project([cx + 5, y, model.floor]), palette.grid, 1, 0.62);
    }
    const fog = ctx.createLinearGradient(0, h * 0.5, 0, h * 0.93);
    fog.addColorStop(0, "transparent");
    fog.addColorStop(1, "#000");
    ctx.globalCompositeOperation = "destination-in";
    ctx.fillStyle = fog;
    ctx.fillRect(0, 0, w, h);
    ctx.restore();
    ctx.save();
    ctx.translate(ground[0], ground[1]);
    ctx.scale(1, 0.13);
    const shadow = ctx.createRadialGradient(0, 0, 0, 0, 0, scale * 0.62);
    shadow.addColorStop(0, palette.dark);
    shadow.addColorStop(1, "transparent");
    ctx.globalAlpha = 0.28;
    ctx.fillStyle = shadow;
    ctx.fillRect(-scale, -scale, 2 * scale, 2 * scale);
    ctx.restore();
    const unit = clamp(baseScale / 245, 0.6, 2.4);
    motionPivots(p);
    const rendered = mesh?.draw(
      ctx,
      w,
      h,
      p,
      state,
      definition,
      cameraCenter,
      scale,
      [cs, sn, ys, yc],
      model.dark,
    );
    if (!rendered && scene.dataset.renderer !== "canvas") rendererStatus(false);
    const shapes = [];
    function bone(a, b, width) {
      if (rendered) return;
      const first = q[a],
        second = q[b];
      if (!first || !second) return;
      const focus = definition
        ? definition.vectors.some((v) => v.includes(a) && v.includes(b))
        : a === selected || b === selected;
      const depth = (first[2] + second[2]) / 2;
      shapes.push({
        depth,
        paint: () =>
          segment(ctx, first, second, width * unit, focus, focus ? 1 : clamp(0.95 + depth * 0.24, 0.64, 1)),
      });
    }
    function joint(id, r, minor = false) {
      const v = q[id];
      if (!v) return;
      const radius = r * unit;
      targets.push({ p: v, id, r: Math.max(radius + 4, minor ? 7 : 12) });
      if (rendered) return;
      shapes.push({
        depth: v[2] + 0.12,
        paint: () => {
          if (minor) dot(ctx, v, radius, palette.body);
          else ball(ctx, v, radius, palette.light, palette.glow, palette.bone);
        },
      });
    }
    for (const [a, b] of links) bone(a, b, b >= 17 ? 5 : a >= 11 ? 20 : a === 5 && b === 6 ? 14 : 13);
    bone("shoulder_center", "pelvis_center", 12);
    const head = project(p.head);
    if (!rendered && head) {
      if (q.shoulder_center) segment(ctx, q.shoulder_center, head, 13 * unit, false, 0.92);
      shapes.push({
        depth: head[2] + 0.12,
        paint: () => {
          ctx.save();
          ctx.translate(head[0], head[1]);
          ctx.scale(0.88, 1.08);
          ball(ctx, [0, 0], scale * 0.105, palette.bone, palette.light, palette.dark);
          ctx.restore();
        },
      });
    }
    for (let i = 0; i <= 4; i++)
      if (q[i]) {
        targets.push({ p: q[i], id: i, r: i === 0 ? 11 : 7 });
        if (state.group === "头颈")
          shapes.push({ depth: q[i][2] + 0.18, paint: () => dot(ctx, q[i], 2 * unit, palette.glow) });
      }
    for (let i = 5; i <= 22; i++) joint(i, i >= 17 ? 4 : i >= 11 ? 11.8 : 9.6);
    joint("shoulder_center", 6);
    joint("pelvis_center", 6);
    for (const base of [91, 112]) {
      bone(base === 91 ? 9 : 10, base, 5);
      joint(base, 4);
      for (let finger = 0; finger < 5; finger++) {
        for (let j = 0; j < 4; j++) {
          const id = base + finger * 4 + j + 1;
          bone(j === 0 ? base : id - 1, id, 2.6);
          joint(id, 2.2, true);
        }
      }
    }
    shapes.sort((a, b) => a.depth - b.depth);
    for (const shape of shapes) shape.paint();
    if (state.allPoints || (state.group === "头颈" && (state.details || state.search))) {
      for (let i = 23; i < 91; i++)
        if (q[i]) {
          dot(ctx, q[i], 1.4 * unit, state.allPoints ? palette.teal : palette.label);
          targets.push({ p: q[i], id: i, r: 4 });
        }
    }
    if (state.allPoints)
      for (const id of model.pointIds) {
        if (!Number.isInteger(id) || (id >= 23 && id < 91) || !q[id]) continue;
        const radius = (id < 23 ? 2.8 : 1.6) * unit;
        dot(ctx, q[id], radius + 0.9, palette.paper);
        dot(ctx, q[id], radius, palette.teal);
      }
    if (state.markers)
      for (const item of points.values()) {
        const v = q[item.id];
        if (item.source !== "SynthPose" || !v) continue;
        dot(ctx, v, 3.4 * unit, palette.paper);
        dot(ctx, v, 2.6 * unit, palette.point);
        targets.push({ p: v, id: item.id, r: 7 });
      }
    const focus = q[selected];
    if (!focus) return;
    ctx.strokeStyle = palette.blue;
    ctx.lineWidth = 2;
    const major = Number.isInteger(selected) && selected >= 5 && selected < 17;
    const ring = Math.max(7, (major ? 14 : 7) * unit);
    ctx.beginPath();
    ctx.arc(focus[0], focus[1], ring + 2, 0, Math.PI * 2);
    ctx.stroke();
    ball(ctx, focus, ring * 0.76, palette.light, palette.glow, palette.blue);
    const text = labelFor(selected) + (definition ? "  " + angleText(frame, selected) : "");
    const font = clamp(14 * unit, 12, 22);
    ctx.font = "600 " + font + 'px "Segoe UI", "Microsoft YaHei UI", sans-serif';
    const bw = Math.min(w - 20, ctx.measureText(text).width + 24),
      bh = font + 15;
    const sign = focus[0] < w / 2 ? -1 : 1;
    let best = Infinity,
      bx = 8,
      by = 10;
    for (const side of [sign, -sign]) {
      for (const dy of [-52, 52, -98, 98, 0]) {
        const x = clamp(focus[0] + side * Math.min(148 * unit, w * 0.3) - bw / 2, 8, w - bw - 8);
        const y = clamp(focus[1] + dy * unit - bh / 2, 48, h - bh - 40);
        let cost = (side === sign ? 0 : 4) + Math.abs(dy + 52) * 0.1;
        for (const { p: v } of targets) {
          const dx = Math.max(x - v[0], v[0] - x - bw, 0),
            offY = Math.max(y - v[1], v[1] - y - bh, 0);
          cost += Math.max(0, 20 - Math.hypot(dx, offY)) * 2;
        }
        if (cost < best) {
          best = cost;
          bx = x;
          by = y;
        }
      }
    }
    const anchor = [bx + bw / 2, by + bh / 2];
    line(ctx, focus, anchor, palette.blue, 1.65, 0.88);
    roundRect(ctx, bx, by, bw, bh, 7, "#0066ec");
    label(ctx, text, ...anchor, "white");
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
    const hip = position(frame, "pelvis_center");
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
      if (target) line(ctx, p, target, color, i === state.camera ? 1.6 : 1, i === state.camera ? 0.9 : 0.38);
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
    const cols = Math.min(cameras.length, w < 520 || cameras[0].size[0] > cameras[0].size[1] ? 2 : 4);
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
      const uv = frame.uv?.[index],
        used = frame.used?.[index],
        [iw, ih] = cam.size;
      const fit = Math.min((tileW - 12) / iw, (tileH - 36) / ih);
      const pts = Array.from({ length: 23 }, (_, i) => {
        const mapped = uvIndices.get(i);
        const u = uv?.[2 * mapped],
          v = uv?.[2 * mapped + 1];
        if (!valid(u) || !valid(v) || u < 0 || v < 0 || u >= iw || v >= ih) return null;
        return [x + tileW / 2 + (u - iw / 2) * fit, y + tileH / 2 + 13 + (v - ih / 2) * fit];
      });
      for (const [a, b] of links) line(ctx, pts[a], pts[b], palette.body, 2.55, 0.85);
      line(ctx, pts[0], mid(pts[5], pts[6]), palette.body, 2.5);
      pts.forEach((p, i) =>
        dot(ctx, p, i >= 5 && i <= 16 ? 2.75 : 1.65, used?.[quality.get(i)] ? palette.blue : palette.point),
      );
    });
  }

  return {
    get validPoints() {
      return validPoints;
    },
    dispose() {
      disposed = true;
      mesh?.dispose();
    },
    draw(frame) {
      lastFrame = frame;
      targets = [];
      if (!scene.clientWidth || !scene.clientHeight) return;
      if (state.mode === "body") drawBody(frame);
      else if (state.mode === "rig") drawRig(frame);
      else drawViews(frame);
    },
    pick(x, y) {
      const hits = targets
        .map((t) => ({ ...t, d: Math.hypot(t.p[0] - x, t.p[1] - y) }))
        .filter((t) => t.d <= t.r);
      hits.sort((a, b) => a.d - b.d || b.p[2] - a.p[2]);
      return hits[0]?.id;
    },
  };
}
