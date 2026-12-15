"use strict";

function motionDownload(blob, name) {
  const link = document.createElement("a");
  link.download = name;
  const url = URL.createObjectURL(blob);
  link.href = url;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

function configureMotionExports(el, host, model, qualityAt, pause) {
  const { points, metrics, frames, state, position, angleValue } = model;
  const dialog = el("save");
  const report = (msg) => {
    el("save-state").textContent = msg;
  };
  const number = (v) => (Number.isFinite(v) ? String(+v.toPrecision(12)) : "");
  const quote = (value) => {
    const text = String(value);
    const safe = /^[=+@\t\r-]/.test(text) ? "'" + text : text;
    return '"' + safe.replaceAll('"', '""') + '"';
  };
  async function csv(one) {
    const items = one ? [frames[state.index]] : frames;
    const parts = [
      "\uFEFFtime_s,point_id,label,source,x_m,y_m,z_m,valid,views,inlier_cameras,rms_px,ray_angle_deg,angle_name,angle_deg\r\n",
    ];
    el("current").disabled = el("series").disabled = true;
    try {
      for (let i = 0; i < items.length; i++) {
        const f = items[i],
          rows = [];
        for (const item of points.values()) {
          const p = position(f, item.id),
            m = qualityAt(f, item.id);
          const derived = item.source === "derived";
          const definition = metrics.get(item.id);
          rows.push(
            [
              number(f.source_s),
              quote(item.id),
              quote(item.label),
              quote(item.source),
              number(p?.[0]),
              number(p?.[1]),
              number(p?.[2]),
              p ? 1 : 0,
              derived ? "" : number(m.views),
              derived ? "" : quote(m.names.join("|")),
              number(m.rms),
              number(m.ray),
              quote(definition?.column || ""),
              number(angleValue(f, item.id)),
            ].join(","),
          );
        }
        parts.push(rows.join("\r\n") + "\r\n");
        if (i % 100 === 99) {
          report("正在整理第 " + (i + 1) + " / " + items.length + " 帧");
          await new Promise((resolve) => setTimeout(resolve, 0));
        }
      }
      motionDownload(
        new Blob(parts, { type: "text/csv;charset=utf-8" }),
        "motion-" + (one ? "frame-" + (state.index + 1) : "all-frames") + ".csv",
      );
      report("已生成 " + items.length + " 帧、每帧 " + points.size + " 个点位的 CSV。");
    } catch (exc) {
      report(exc.message);
    } finally {
      el("current").disabled = el("series").disabled = false;
    }
  }
  el("export").onclick = () => {
    pause();
    report("");
    el("save-note").textContent =
      "当前第 " +
      (state.index + 1) +
      " 帧。CSV 包含所有点位和已定义角度，缺测留空。" +
      (host?.archive
        ? "完整结果含原始精度的 CSV、NPZ、说明和离线回放，不含视频。"
        : "完整分析结果请查看原导出目录中的 CSV、NPZ 和说明文件。");
    dialog.showModal();
  };
  el("current").onclick = () => csv(true);
  el("series").onclick = () => csv(false);
  el("directory").hidden = !host?.directory;
  el("archive").hidden = !host?.archive;
  el("directory").onclick = async () => {
    try {
      await host.directory();
      dialog.close();
    } catch (exc) {
      report(exc.message);
    }
  };
  el("archive").onclick = async () => {
    el("archive").disabled = true;
    report("正在整理完整结果…");
    try {
      await host.archive();
      report("已生成完整结果 ZIP。");
    } catch (exc) {
      report(exc.message);
    } finally {
      el("archive").disabled = false;
    }
  };
}
