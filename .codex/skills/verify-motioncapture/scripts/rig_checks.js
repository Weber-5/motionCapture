// Execute in the freshly generated offline page. Synthetic perturbations stay
// in separate local arrays; no saved coordinates or displayed frames change.
() => {
  const check = (ok, why) => {
    if (!ok) throw Error(why);
  };
  const data = JSON.parse(document.getElementById("mc-payload").textContent);
  const ids = data.point_ids.quality;
  const { skeleton, ...legacy } = data;
  check(motionAsset(legacy) === skeleton, "Old schema-2 result selected the wrong asset");
  for (const invalid of [
    { ...data, anatomy: !data.anatomy },
    { ...data, skeleton: "other.glb" },
    { ...data, point_ids: { ...data.point_ids, p: data.point_ids.p.slice(1) } },
  ]) {
    let refused = false;
    try {
      motionAsset(invalid);
    } catch {
      refused = true;
    }
    check(refused, "Mismatched profile or omitted control was silently accepted");
  }
  const rig = loadMotionSkeleton(embeddedSkeleton(), ids);
  const count = rig.joints.length,
    base = count * 16;
  const neutral = Object.fromEntries(rig.joints.map((j) => [j.from, j.start]));
  const pose = (points, dots = true) => {
    const p = { ...points };
    for (const [key, i] of [
      ["pelvis_center", 11],
      ["shoulder_center", 5],
    ])
      p[key] = p[i] && p[i + 1] && p[i].map((x, j) => (x + p[i + 1][j]) / 2);
    motionPivots(p);
    const rows = new Float32Array((count + rig.segments.length) * 16);
    poseMotionSkeleton(rig, p, null, null, rows, dots, dots);
    check(rows.every(Number.isFinite), "Non-finite pose matrix");
    return rows;
  };
  const transformed = (rows, offset, v) =>
    [0, 1, 2].map((j) => v.reduce((sum, x, k) => sum + x * rows[offset + 4 * k + j], rows[offset + 12 + j]));
  const equal = (x, y) => x.every((v, i) => Math.abs(y[i] - v) < 2e-6);
  const ref = pose(neutral);
  const rotate = ([x, y, z]) => [0.5 - y, 0.1 + x, z - 0.12];
  const rotated = Object.fromEntries(ids.map((id) => [id, rotate(neutral[id])]));
  const rows = pose(rotated);
  for (const [i, j] of rig.joints.entries()) {
    const at = i * 16;
    check(rows[at + 15] === 0, "Missing marker " + j.name);
    check(equal(transformed(rows, at, j.start), rotated[j.from]), "Drift at " + j.name);
  }
  for (const [i, s] of rig.segments.entries()) {
    const at = base + i * 16;
    check(ref[at + 15] === 0 && rows[at + 15] === 0, "Invisible " + s.name);
    const d = s.drivers[0];
    const sample = d.start.map((v, i) => v + [0.04, -0.02, 0.01][i]);
    check(equal(transformed(ref, at, sample), sample), "Incorrect bind frame " + s.name);
    for (const p of [d.start, ...(s.rigid ? [] : [d.end]), ...(d.refs.length ? [sample] : [])])
      check(equal(transformed(rows, at, p), rotate(p)), "Incorrect rotation " + s.name);
  }
  const markers = ids.filter((id) => typeof id === "string");
  const hidden = pose(neutral, false);
  check(equal(hidden.slice(base), ref.slice(base)), "Marker switch altered a bone");
  for (const id of markers) {
    const v = neutral[id].map((x, j) => x + [0.012, -0.011, 0.013][j]);
    const moved = pose({ ...neutral, [id]: v }, false);
    check(!equal(moved.slice(base), hidden.slice(base)), "Marker only decorates the mesh: " + id);
  }
  const sparse = { ...neutral };
  for (const id of markers) sparse[id] = null;
  const reduced = pose(sparse);
  for (const [i, s] of rig.segments.entries())
    check(reduced[base + i * 16 + 15] === 0, "No RTMW fallback for " + s.name);
  for (const [i, j] of rig.joints.entries())
    if (typeof j.from === "string") check(reduced[16 * i + 15] < 0, "Imputed missing marker");
  const missing = pose({ ...neutral, 13: null });
  for (const [i, s] of rig.segments.entries()) {
    if (s.drivers.every((d) => d.from === 13 || d.to === 13))
      check(missing[base + i * 16 + 15] < 0, "Bridged a missing knee: " + s.name);
  }
  const degenerate = pose({ ...neutral, 15: neutral[13] });
  const shin = rig.segments.findIndex((s) => s.name === "Shank.L");
  check(shin >= 0 && degenerate[base + shin * 16 + 15] < 0, "Zero-length shin");
  let rejected = false;
  try {
    loadMotionSkeleton(embeddedSkeleton(), ids.slice().reverse());
  } catch {
    rejected = true;
  }
  check(rejected, "Accepted a mismatched rig");
  return { bones: count, segments: rig.segments.length, marker_drivers: markers.length };
};
