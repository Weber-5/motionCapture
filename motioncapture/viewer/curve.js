"use strict";
function createMotionCurve(canvas, model) {
  const { state, frames, palette, position, angleValue, metrics, labelFor } = model;
  const base = document.createElement("canvas");
  const end = frames.length - 1;
  const duration = frames[end].t || 1;
  const intervals = frames
    .slice(1)
    .map((frame, i) => frame.t - frames[i].t)
    .sort((a, b) => a - b);
  const gap = 1.6 * (intervals[Math.floor(intervals.length / 2)] || Infinity);
  let cacheKey = "",
    series = [],
    colors = [],
    domain = [0, 1],
    w = 0,
    h = 0,
    left = 45,
    top = 12;
  const x = (t) => left + ((w - left - 10) * t) / duration;
  const y = (v) => h - top - ((h - 2 * top) * (v - domain[0])) / (domain[1] - domain[0]);
  function paintBase(dpr) {
    base.width = canvas.width;
    base.height = canvas.height;
    const ctx = base.getContext("2d");
    ctx.scale(dpr, dpr);
    const xyz = state.quantity === "position";
    colors = xyz ? [palette.blue, palette.teal, palette.point] : [palette.blue];
    series = frames.map((f) => (xyz ? position(f, state.id) : [angleValue(f, state.id)]));
    let min = Infinity,
      max = -Infinity;
    for (const row of series)
      if (row)
        for (const value of row)
          if (Number.isFinite(value)) {
            min = Math.min(min, value);
            max = Math.max(max, value);
          }
    if (!Number.isFinite(min)) {
      min = 0;
      max = xyz ? 1 : 30;
    }
    if (xyz) {
      const span = Math.max(0.02, max - min);
      domain = [min - 0.08 * span, max + 0.08 * span];
    } else {
      domain = [0, Math.max(30, Math.ceil(max / 15) * 15)];
    }
    const steps = Math.min(6, Math.max(2, Math.floor((h - 2 * top) / 25)));
    ctx.font = "500 " + Math.max(11, Math.min(15, w / 28)) + 'px "Segoe UI",sans-serif';
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.strokeStyle = palette.rule;
    ctx.fillStyle = palette.label;
    ctx.lineWidth = 1;
    left = xyz ? 52 : 42;
    for (let i = 0; i <= steps; i++) {
      const v = domain[0] + ((domain[1] - domain[0]) * i) / steps;
      ctx.beginPath();
      ctx.moveTo(left, y(v));
      ctx.lineTo(w - 10, y(v));
      ctx.stroke();
      ctx.fillText(xyz ? v.toFixed(2) : v.toFixed(0) + "°", left - 7, y(v));
    }
    ctx.lineCap = ctx.lineJoin = "round";
    for (let j = 0; j < colors.length; j++) {
      ctx.strokeStyle = colors[j];
      ctx.lineWidth = xyz ? 1.7 : 2.35;
      ctx.beginPath();
      let last = null;
      for (let i = 0; i < frames.length; i++) {
        const value = series[i]?.[j];
        if (!Number.isFinite(value)) {
          last = null;
          continue;
        }
        const stamp = frames[i].t;
        if (last === null || stamp - last > gap) ctx.moveTo(x(stamp), y(value));
        else ctx.lineTo(x(stamp), y(value));
        last = stamp;
      }
      ctx.stroke();
    }
    canvas.setAttribute(
      "aria-label",
      xyz ? labelFor(state.id) + " X / Y / Z 轨迹（米）" : metrics.get(state.id).label + "（度）",
    );
  }
  return {
    draw() {
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      if (w < 70 || h < 30) return;
      const dpr = Math.min(2.5, window.devicePixelRatio || 1);
      const key = [state.id, state.quantity, w, h, dpr, palette.paper].join("/");
      if (key !== cacheKey) {
        cacheKey = key;
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        paintBase(dpr);
      }
      const ctx = canvas.getContext("2d");
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(base, 0, 0);
      ctx.scale(dpr, dpr);
      const cx = x(frames[state.index].t);
      ctx.strokeStyle = palette.label;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(cx, 4);
      ctx.lineTo(cx, h - 4);
      ctx.stroke();
      for (let j = 0; j < colors.length; j++) {
        const value = series[state.index]?.[j];
        if (!Number.isFinite(value)) continue;
        ctx.fillStyle = colors[j];
        ctx.strokeStyle = palette.paper;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(cx, y(value), 4.5, 0, 2 * Math.PI);
        ctx.fill();
        ctx.stroke();
      }
    },
    seek(clientX) {
      const rect = canvas.getBoundingClientRect();
      const wanted = duration * Math.max(0, Math.min(1, (clientX - rect.left - left) / (w - left - 10)));
      let low = 0,
        high = end;
      while (low < high) {
        const middle = (low + high) >> 1;
        if (frames[middle].t < wanted) low = middle + 1;
        else high = middle;
      }
      return low && wanted - frames[low - 1].t < frames[low].t - wanted ? low - 1 : low;
    },
  };
}
