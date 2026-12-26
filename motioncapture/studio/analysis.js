"use strict";
function reconstructionLabel(method) {
  return { joint: "联合优化", robust: "鲁棒逐帧", classic: "原版 DLT" }[method] || "历史版本";
}
function analysisPanel(info) {
  const busy = !!info.job || !!info.recording,
    display = page === "record";
  const current = info.completed.motion,
    result = info.result;
  $("history").hidden = !display;
  $("history").disabled = busy;
  $("demo").disabled = busy;
  $("solve").hidden = busy || !current;
  $("solve").disabled = !info.sync?.timing || !info.motion_rig || !info.capacity.enough ||
    info.motion_placement?.state === "moved";
  $("cancel-solve").hidden = info.job?.kind !== "solve";
  $("summary").hidden = !result || busy;
  $("view-result").hidden = !result || busy;
  for (const item of ["provider", "anatomy", "flip", "reconstruction", "motion-sync"]) $(item).disabled = busy;
  if (busy || !display) return;
  if (info.sync?.timing && !info.motion_rig && !marking) {
    $("record-help").textContent = "录像已对时，但缺少对应标定。请先保存标定再重新录制。";
  }
  if (!info.capacity.enough) $("record-help").textContent = "磁盘空间不足，请释放空间后重试。";
  if (result && !marking && info.capacity.enough) {
    const m = result.metrics;
    const main = m.coverage.main_12;
    $("record-help").textContent =
      m.trial +
      " · 已生成 " +
      m.frames +
      " 帧 · 12 点齐全 " +
      (100 * main.complete_fraction).toFixed(1) +
      "% · " +
      m.provider +
      " · " + reconstructionLabel(m.reconstruction?.method) +
      (m.timing_method === "motion" ? " · 已按动作校正，未经闪光验证" :
        m.timing_method === "host" ? " · 电脑时间粗对齐，未经验证" : "");
  }
}
$("history").onclick = () => {
  const list = $("take-list");
  list.replaceChildren();
  for (const [id, entry] of Object.entries(state.history)) {
    const button = make("button", entry.trial + "　·　" + id + (entry.calibration ? "" : "　未绑定标定"));
    button.onclick = async () => {
      $("library").close();
      $("trial").value = entry.trial;
      await act("open-take", { name: id });
    };
    list.append(button);
  }
  if (!list.children.length) list.append(make("p", "暂无已保存的录像。"));
  $("library").showModal();
};
async function startAnalysis(demo) {
  if (missingComponents(demo).length) {
    showRuntime(demo ? "demo" : "solve");
    return;
  }
  if (demo) {
    $("config").close();
    if (page !== "record") {
      page = "record";
      if (zoomed()) setZoom(selected);
      render(state);
    }
  }
  await act("solve", {
    demo,
    device: $("provider").value,
    anatomy: $("anatomy").value === "anatomical",
    reconstruction: $("reconstruction").value,
    flip: $("flip").checked,
    motion_sync: $("motion-sync").checked,
  });
}
$("solve").onclick = () => startAnalysis(false);
$("demo").onclick = () => startAnalysis(true);
$("cancel-solve").onclick = () => act("cancel-solve");
$("summary").onclick = () => {
  const { id, metrics: m } = state.result;
  const c = m.coverage.main_12;
  const out = $("numbers");
  out.replaceChildren(make("h2", m.trial), make("p", id + " · " + m.source));
  const add = (label, value) => {
    const row = make("div", undefined, "row");
    row.append(make("span", label), make("strong", value));
    out.append(row);
  };
  add("实际后端", m.provider);
  if (m.placement) out.append(make("p", m.placement.message, m.placement.state === "stable" ? "" : "warning"));
  if(m.timing_method==="host") add("对时方式","电脑收帧时间 · 未独立验证");
  if (m.motion_sync) {
    const sync = m.motion_sync;
    add("动作对时", sync.applied ? "已校正 · 未独立验证" : "保留电脑时间");
    out.append(make("p", sync.reason, sync.applied ? "" : "warning"));
    if (sync.applied) {
      for (const [name, dt] of Object.entries(sync.offsets_ms))
        add(cameras.get(name).label + " 校正量", (dt > 0 ? "+" : "") + dt.toFixed(1) + " ms");
      add("复核段运动误差", sync.check_motion_px.map((x) => x.toFixed(2)).join(" → ") + " px");
      out.append(make("p", "正号表示在该路选取稍晚的帧。运动误差反映多视角一致性，不能给出实际曝光时差。"));
    }
  }
  add("解析骨架", m.anatomy ? "解剖 · 168 点" : "基础 · 133 点");
  add("三维重建", reconstructionLabel(m.reconstruction?.method));
  add("重建帧数 / 片长", m.frames + " / " + m.duration_s.toFixed(3) + " s");
  add("解码与推理 / 三维重建", m.decode_and_inference_s + " s / " + m.geometry_s + " s");
  add("全程离线解析", m.total_s + " s");
  add("主要点至少两路支持", c.count_ge_2 + " / " + c.observations + "（缺 " + c.missing + "）");
  add(
    "12 点齐全帧",
    c.complete_frames + " / " + c.frames + "（" + (100 * c.complete_fraction).toFixed(2) + "%）",
  );
  const report = m.reconstruction;
  if (report?.quality) {
    const { before_motion_fit: before, final } = report.quality;
    const downweighted = Object.entries(report.view_weights || {})
      .filter(([, weight]) => weight < 1)
      .map(([name]) => name);
    if (downweighted.length)
      out.append(
        make("p", downweighted.join("、") + " 与其他机位持续不一致，已降低权重。请复核标定、对时和目标遮挡。", "warning"),
      );
    const value = (key) => (before ? before[key] + " → " : "") + final[key] + " 次";
    if (before) out.append(make("p", "本次逐帧重建 → 联合优化，统计相邻有效帧。"));
    add("左右髋位移超过 10 cm", value("hip_over_10cm"));
    add("左右膝弯曲角变化超过 15°", value("knee_over_15deg"));
    if (final.median_limb_std_over_median !== null)
      add("四肢相对长度波动中位数", (final.median_limb_std_over_median * 100).toFixed(2) + "%");
    out.append(make("p", "快速动作也会产生较大变化。请结合原片确认抬腿和下蹲幅度。"));
  }
  const init = m.initialization;
  if (init) {
    add("站姿初始化", { ready: "通过", review: "需复查", insufficient: "证据不足" }[init.status]);
    if (init.windows) {
      out.append(make("p", "自动选择的稳定区间 · 时间相对参考机位首帧，保留原始坐标和几何角。"));
      for (const [key, title] of [["neutral", "垂臂站立"], ["a_pose", "A 字姿势"]]) {
        const sample = init.windows[key];
        add(title, sample.start_s.toFixed(2) + " 至 " + sample.end_s.toFixed(2) + " s");
        add("最少可见率 / 位移 P90", (100 * sample.min_visibility).toFixed(0) + "% / " +
          (100 * sample.p90_displacement_m).toFixed(1) + " cm");
      }
    }
    for (const warning of init.warnings) out.append(make("p", warning));
    if (init.pelvis_center_m) {
      add("骨盆中心 (m)", init.pelvis_center_m.join(", "));
      add("双臂展开角", init.arm_spread_deg.join("° / ") + "°");
      const lengths = init.segment_lengths_m;
      if (lengths) {
        for (const [seg, label] of Object.entries({upper_arm: "上臂", forearm: "前臂", thigh: "大腿", shank: "小腿"}))
          add(label + "长 · 左 / 右", ["left", "right"].map((s) =>
            (lengths[s + "_" + seg] * 100).toFixed(1)).join(" / ") + " cm");
      }
    }
  }
  out.append(make("p", "角度为无符号几何量。覆盖率及重投影误差不能代表真人关节的定位精度。"));
  $("metrics").showModal();
};
$("open-output").onclick = () => act("open-output", { name: state.result.id });
$("view-result").onclick = () => {
  selectResult(state.result.id);
  go("playback");
};
