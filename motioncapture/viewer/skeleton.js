"use strict";

// Loader for the self-contained Blender export from tools/build_skeleton.py.
// Only rigid, single-bone skinned triangles are accepted. No external resources.
function loadMotionSkeleton(buffer, expectedIds) {
  const view = new DataView(buffer);
  const u32 = (offset) => view.getUint32(offset, true);
  if (u32(0) !== 0x46546c67 || u32(4) !== 2 || u32(8) !== buffer.byteLength || u32(16) !== 0x4e4f534a)
    throw Error("Invalid skeleton GLB header");
  const jsonSize = u32(12),
    bin = 28 + jsonSize;
  const file = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 20, jsonSize)));
  if (
    u32(bin - 4) !== 0x004e4942 ||
    bin + u32(bin - 8) !== buffer.byteLength ||
    file.buffers.length !== 1 ||
    file.buffers[0].uri
  )
    throw Error("Invalid skeleton buffer");
  const node = file.nodes.find((n) => n.mesh !== undefined && n.skin !== undefined);
  const specs = JSON.parse(node.extras.mc_bindings);
  const pointIds = JSON.parse(node.extras.mc_point_ids),
    segments = JSON.parse(node.extras.mc_segments);
  if (
    pointIds.length !== expectedIds.length ||
    pointIds.some((id, i) => id !== expectedIds[i]) ||
    new Set(pointIds).size !== pointIds.length
  )
    throw Error("骨架与解析结果的点位编号不一致，请检查模型文件。");
  function accessor(id, shape) {
    const a = file.accessors[id],
      bb = file.bufferViews[a.bufferView];
    const channels = { SCALAR: 1, VEC3: 3, VEC4: 4 }[shape];
    const type = { 5121: Uint8Array, 5123: Uint16Array, 5125: Uint32Array, 5126: Float32Array }[
      a.componentType
    ];
    const offset = a.byteOffset || 0,
      count = a.count * channels;
    if (
      !channels ||
      a.type !== shape ||
      !type ||
      bb.buffer !== 0 ||
      a.sparse ||
      bb.byteStride ||
      offset + count * type.BYTES_PER_ELEMENT > bb.byteLength
    )
      throw Error("Unsupported skeleton accessor");
    return new type(buffer, bin + (bb.byteOffset || 0) + offset, count);
  }
  const joints = file.skins[node.skin].joints.map((i) => {
    const name = file.nodes[i].name,
      b = specs[name];
    if (!b) throw Error("Unmapped Blender bone: " + name);
    return { ...b, name };
  });
  const bound = new Set(joints.map((j) => j.from));
  if (joints.length !== pointIds.length || !pointIds.every((id) => bound.has(id)))
    throw Error("骨架存在缺失或重复的点位绑定。");
  for (const [index, segment] of segments.entries()) {
    if (segment.index !== index + 1 || !bound.has(segment.owner))
      throw Error("Invalid Blender segment index");
    for (const d of segment.drivers) {
      d.axis = motionBasis(d.start, d.end);
      for (const r of d.refs) r.basis = motionBasis(d.start, d.end, r.rest);
    }
  }
  // All vertices stay in the same metric Z-up rest space. Zero in the
  // custom attribute denotes the observation itself, not a derived segment.
  const fromGLTF = (v, k) => [v[k], -v[k + 2], v[k + 1]];
  const primitives = file.meshes[node.mesh].primitives.map((prim) => {
    const att = prim.attributes;
    const position = accessor(att.POSITION, "VEC3"),
      normal = accessor(att.NORMAL, "VEC3");
    const bone = accessor(att.JOINTS_0, "VEC4"),
      weights = accessor(att.WEIGHTS_0, "VEC4");
    const indices = accessor(prim.indices, "SCALAR"),
      parts = accessor(att._MC_SEGMENT, "SCALAR");
    if (
      (prim.mode ?? 4) !== 4 ||
      position.length !== normal.length ||
      bone.length !== weights.length ||
      weights.length * 3 !== position.length * 4 ||
      parts.length * 3 !== position.length ||
      !(indices instanceof Uint16Array)
    )
      throw Error("Unexpected skeleton topology");
    const vertex = new Float32Array((position.length / 3) * 7);
    for (let i = 0; i < position.length / 3; i++) {
      const index = bone[i * 4],
        part = parts[i];
      if (
        !joints[index] ||
        weights[i * 4] !== 1 ||
        (part !== 0 && segments[part - 1]?.owner !== joints[index].from)
      )
        throw Error("Invalid Blender vertex binding");
      vertex.set(fromGLTF(position, 3 * i), 7 * i);
      vertex.set(fromGLTF(normal, 3 * i), 7 * i + 3);
      vertex[7 * i + 6] = part ? joints.length + part - 1 : index;
    }
    const material = file.materials[prim.material].pbrMetallicRoughness;
    return {
      vertex,
      indices,
      color: material.baseColorFactor.slice(0, 3),
      roughness: material.roughnessFactor,
    };
  });
  return { joints, segments, primitives, anatomy: pointIds.length === 168 };
}
function motionSubtract(a, b) {
  return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
}
// Display pivots only. Never append these points to the measured catalogue.
function motionPivots(p) {
  const mid = (a, b) => a && b && a.map((v, i) => (v + b[i]) / 2);
  p.head = mid(p[3], p[4]) || mid(p[1], p[2]) || p[0];
  p.asis_center = mid(p["synthpose:l_ASIS"], p["synthpose:r_ASIS"]);
  p.psis_center = mid(p["synthpose:l_PSIS"], p["synthpose:r_PSIS"]);
}
function motionCross(a, b) {
  return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}
function motionBasis(a, b, reference = null) {
  const delta = motionSubtract(b, a),
    len = Math.hypot(...delta);
  if (!Number.isFinite(len) || len < 1e-6) return null;
  const axis = delta.map((v) => v / len);
  let side = motionCross(axis, reference || (Math.abs(axis[2]) > 0.9 ? [0, 1, 0] : [0, 0, 1]));
  const norm = Math.hypot(...side);
  if (reference && norm < Math.max(1e-5, 0.05 * Math.hypot(...reference))) return null;
  side = side.map((v) => v / norm);
  return { axes: [side, motionCross(axis, side), axis], len };
}

// Select only frames supported by the current observations. A second reference
// has its own neutral basis, so switching references preserves the rest pose.
function motionSegment(segment, points) {
  for (const driver of segment.drivers) {
    const a = points[driver.from],
      b = points[driver.to];
    if (!a || !b) continue;
    const fallback = motionBasis(a, b);
    if (!fallback) continue;
    for (const ref of driver.refs) {
      const [u, v] = ref.pair;
      if (!points[u] || !points[v] || !ref.basis) continue;
      const frame = motionBasis(a, b, motionSubtract(points[v], points[u]));
      if (frame) return { a, driver, frame, rest: ref.basis, pair: ref.pair };
    }
    return { a, driver, frame: fallback, rest: driver.axis, pair: [] };
  }
  return null;
}

function poseMotionSkeleton(rig, points, focus, definition, rows, showPoints, showMarkers) {
  const { joints, segments } = rig;
  for (const [i, bone] of joints.entries()) {
    const key = bone.from,
      p = points[key],
      offset = i * 16;
    const extra = typeof key === "string";
    const primary = !rig.anatomy && ((key >= 5 && key <= 16) || key >= 91);
    rows[offset + 15] = -1;
    if (!p || !(extra ? showMarkers : primary || showPoints)) continue;
    rows.set([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0], offset);
    rows.set(motionSubtract(p, bone.start), offset + 12);
    rows[offset + 15] = key === focus ? 1 : 0;
  }
  for (const [i, segment] of segments.entries()) {
    const offset = (joints.length + i) * 16;
    rows[offset + 15] = -1;
    const pose = motionSegment(segment, points);
    if (!pose) continue;
    const { a, driver, frame, rest, pair } = pose;
    const stretch = segment.rigid ? 1 : frame.len / rest.len;
    // R = current_basis * diag(1, 1, stretch) * transpose(bind_basis).
    // Translate the transformed bind origin to the observed proximal point.
    for (let row = 0; row < 3; row++) {
      let origin = a[row];
      for (let col = 0; col < 3; col++) {
        const v =
          frame.axes[0][row] * rest.axes[0][col] +
          frame.axes[1][row] * rest.axes[1][col] +
          frame.axes[2][row] * rest.axes[2][col] * stretch;
        rows[offset + col * 4 + row] = v;
        origin -= v * driver.start[col];
      }
      rows[offset + 12 + row] = origin;
    }
    const active = definition
      ? definition.vectors.some((v) => v.includes(driver.from) && v.includes(driver.to))
      : driver.from === focus || driver.to === focus || pair.includes(focus) || segment.owner === focus;
    rows[offset + 15] = active ? 1 : 0;
  }
}

function createBlenderRenderer(rig, onLost) {
  const { joints, segments, primitives } = rig;
  const transforms = joints.length + segments.length;
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2", { alpha: true, antialias: true, premultipliedAlpha: true });
  if (!gl) return null;
  canvas.addEventListener("webglcontextlost", onLost, { once: true });
  const vertexShader =
    "#version 300 es\n" +
    [
      "precision highp float;",
      "layout(location=0) in vec3 point;",
      "layout(location=1) in vec3 normal;",
      "layout(location=2) in float bone;",
      "uniform highp sampler2D transforms;",
      "uniform vec4 rotation;",
      "uniform vec2 scale;",
      "uniform vec3 center;",
      "out vec3 n;",
      "flat out float focus;",
      "vec3 camera(vec3 p) {",
      "  float u=rotation.x*p.x+rotation.y*p.y;",
      "  float d=rotation.y*p.x-rotation.x*p.y;",
      "  return vec3(u,rotation.w*p.z-rotation.z*d,rotation.w*d+rotation.z*p.z);",
      "}",
      "void main(){",
      "  int j=int(bone);",
      "  vec4 origin=texelFetch(transforms,ivec2(3,j),0);",
      "  focus=origin.w;",
      "  if (focus<0.) {gl_Position=vec4(3.,3.,3.,1.);n=vec3(0.);return;}",
      "  mat3 basis=mat3(texelFetch(transforms,ivec2(0,j),0).xyz,",
      "                  texelFetch(transforms,ivec2(1,j),0).xyz,",
      "                  texelFetch(transforms,ivec2(2,j),0).xyz);",
      "  vec3 p=camera(origin.xyz+basis*point-center);",
      "  n=camera(transpose(inverse(basis))*normal);",
      "  float w=max(2.6,5.-p.z);",
      "  gl_Position=vec4(p.xy*scale-vec2(0.,.04*w),-p.z*.62,w);",
      "}",
    ].join("\n");
  const fragmentShader =
    "#version 300 es\n" +
    [
      "precision highp float;",
      "in vec3 n;",
      "flat in float focus;",
      "uniform vec3 albedo;",
      "uniform float roughness;",
      "uniform float dark;",
      "out vec4 pixel;",
      "void main(){",
      "  vec3 N=normalize(n);",
      "  vec3 key=normalize(vec3(-.52,.83,.72));",
      "  vec3 view=vec3(0.,0.,1.);",
      "  float diff=max(0.,dot(N,key));",
      "  float spec=pow(max(0.,dot(N,normalize(key+view))),mix(95.,17.,roughness));",
      "  float rim=pow(1.-clamp(N.z,0.,1.),2.4);",
      "  vec3 base=mix(albedo,vec3(.002,.185,1.),focus);",
      "  vec3 color=base*(.22+.77*diff+.20*max(0.,N.y)+.1*dark);",
      "  color+=vec3(.62,.78,1.)*(rim*(.09+.12*dark)+.34*spec)*(1.-.66*focus);",
      "  pixel=vec4(pow(max(color,vec3(0.)),vec3(.454545)),1.);",
      "}",
    ].join("\n");
  const program = gl.createProgram();
  for (const [type, source] of [
    [gl.VERTEX_SHADER, vertexShader],
    [gl.FRAGMENT_SHADER, fragmentShader],
  ]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(shader));
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  const uniforms = Object.fromEntries(
    ["transforms", "rotation", "scale", "center", "albedo", "roughness", "dark"].map((name) => [
      name,
      gl.getUniformLocation(program, name),
    ]),
  );
  const buffers = [];
  function upload(type, data) {
    const buffer = gl.createBuffer();
    buffers.push(buffer);
    gl.bindBuffer(type, buffer);
    gl.bufferData(type, data, gl.STATIC_DRAW);
  }
  const meshes = primitives.map(({ vertex, indices, color, roughness }) => {
    const vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    upload(gl.ARRAY_BUFFER, vertex);
    for (const [index, count, offset] of [
      [0, 3, 0],
      [1, 3, 12],
      [2, 1, 24],
    ]) {
      gl.enableVertexAttribArray(index);
      gl.vertexAttribPointer(index, count, gl.FLOAT, false, 28, offset);
    }
    upload(gl.ELEMENT_ARRAY_BUFFER, indices);
    return { vao, count: indices.length, color, roughness };
  });
  const rows = new Float32Array(transforms * 16);
  const texture = gl.createTexture();
  gl.activeTexture(gl.TEXTURE0);
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA32F, 4, transforms);
  gl.uniform1i(uniforms.transforms, 0);
  gl.enable(gl.DEPTH_TEST);
  gl.clearColor(0, 0, 0, 0);
  return {
    count: joints.length,
    draw(ctx, w, h, frame, state, metric, center, scale, rotation, dark) {
      if (gl.isContextLost()) return false;
      const width = ctx.canvas.width,
        height = ctx.canvas.height;
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      gl.viewport(0, 0, width, height);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      poseMotionSkeleton(rig, frame, state.id, metric, rows, state.allPoints, state.markers);
      gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, 4, transforms, gl.RGBA, gl.FLOAT, rows);
      gl.uniform3fv(uniforms.center, center);
      gl.uniform4fv(uniforms.rotation, rotation);
      gl.uniform2f(uniforms.scale, (10 * scale) / w, (10 * scale) / h);
      gl.uniform1f(uniforms.dark, dark ? 1 : 0);
      for (const m of meshes) {
        gl.bindVertexArray(m.vao);
        gl.uniform3fv(uniforms.albedo, m.color);
        gl.uniform1f(uniforms.roughness, m.roughness);
        gl.drawElements(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, 0);
      }
      ctx.drawImage(canvas, 0, 0, w, h);
      return true;
    },
    dispose() {
      canvas.removeEventListener("webglcontextlost", onLost);
      if (gl.isContextLost()) return;
      for (const m of meshes) gl.deleteVertexArray(m.vao);
      for (const buffer of buffers) gl.deleteBuffer(buffer);
      gl.deleteTexture(texture);
      gl.deleteProgram(program);
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}
