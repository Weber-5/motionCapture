"use strict";

// Loader for the self-contained Blender export from tools/build_skeleton.py.
// Only rigid, single-bone skinned triangles are accepted. No external resources.
function loadMotionSkeleton(buffer) {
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
    return { ...b, name, rest: motionBasis(b.start, b.end) };
  });
  // The GLB mesh has identity node transforms. Convert glTF Y-up to the same
  // Z-up metric system as the cameras, then express each vertex in its bind frame.
  const fromGLTF = (v, k) => [v[k], -v[k + 2], v[k + 1]];
  const primitives = file.meshes[node.mesh].primitives.map((prim) => {
    const att = prim.attributes;
    const position = accessor(att.POSITION, "VEC3"),
      normal = accessor(att.NORMAL, "VEC3");
    const bone = accessor(att.JOINTS_0, "VEC4"),
      weights = accessor(att.WEIGHTS_0, "VEC4");
    const indices = accessor(prim.indices, "SCALAR");
    if (
      (prim.mode ?? 4) !== 4 ||
      position.length !== normal.length ||
      bone.length !== weights.length ||
      weights.length * 3 !== position.length * 4 ||
      !(indices instanceof Uint16Array)
    )
      throw Error("Unexpected skeleton topology");
    const vertex = new Float32Array((position.length / 3) * 7);
    for (let i = 0; i < position.length / 3; i++) {
      const index = bone[i * 4],
        bind = joints[index];
      if (!bind || weights[i * 4] !== 1) throw Error("Expected one bone per rigid vertex");
      const p = fromGLTF(position, 3 * i).map((n, k) => n - bind.start[k]),
        v = fromGLTF(normal, 3 * i);
      for (let j = 0; j < 3; j++) {
        const axis = bind.rest.axes[j];
        vertex[7 * i + j] = motionDot(p, axis);
        vertex[7 * i + 3 + j] = motionDot(v, axis);
      }
      vertex[7 * i + 6] = index;
    }
    const material = file.materials[prim.material].pbrMetallicRoughness;
    return {
      vertex,
      indices,
      color: material.baseColorFactor.slice(0, 3),
      roughness: material.roughnessFactor,
    };
  });
  return { joints, primitives };
}
function motionDot(a, b) {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}
function motionSubtract(a, b) {
  return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
}
function motionBasis(a, b, reference = null) {
  const delta = motionSubtract(b, a),
    len = Math.hypot(...delta);
  if (len < 1e-6) return null;
  const axis = delta.map((v) => v / len);
  const lateral = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  let side = lateral(axis, reference || [0, 0, 1]);
  if (Math.hypot(...side) < 0.01) side = lateral(axis, Math.abs(axis[2]) > 0.9 ? [0, 1, 0] : [0, 0, 1]);
  const norm = Math.hypot(...side);
  side = side.map((v) => v / norm);
  return { axes: [side, lateral(side, axis), axis], len };
}

function createBlenderRenderer(asset) {
  const { joints, primitives } = loadMotionSkeleton(asset);
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2", { alpha: true, antialias: true, premultipliedAlpha: true });
  if (!gl) return null;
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
      "  vec4 z=texelFetch(transforms,ivec2(2,j),0);",
      "  mat3 basis=mat3(texelFetch(transforms,ivec2(0,j),0).xyz,",
      "                  texelFetch(transforms,ivec2(1,j),0).xyz,z.xyz);",
      "  vec3 p=camera(origin.xyz+basis*vec3(point.xy,point.z*z.w)-center);",
      "  n=camera(basis*vec3(normal.xy,normal.z/z.w));",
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
  const rows = new Float32Array(joints.length * 16);
  const texture = gl.createTexture();
  gl.activeTexture(gl.TEXTURE0);
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA32F, 4, joints.length);
  gl.uniform1i(uniforms.transforms, 0);
  gl.enable(gl.DEPTH_TEST);
  gl.clearColor(0, 0, 0, 0);
  function pose(coordinates, focus, definition) {
    const head = coordinates.head,
      nose = coordinates[0];
    for (let j = 0; j < joints.length; j++) {
      const bone = joints[j],
        a = coordinates[bone.from],
        b = coordinates[bone.to],
        offset = j * 16;
      rows[offset + 15] = -1;
      if (!a || (bone.to !== null && !b)) continue;
      let stretch = 1,
        frame = bone.rest;
      if (bone.kind === "head" && coordinates.shoulder_center) {
        frame = motionBasis(coordinates.shoulder_center, head, nose ? motionSubtract(nose, head) : [0, 1, 0]);
      } else if (bone.to !== null) {
        frame = motionBasis(a, b);
        if (frame) stretch = frame.len / bone.rest.len;
      }
      if (!frame) continue;
      const active =
        bone.kind === "joint"
          ? focus === bone.from
          : definition
            ? definition.vectors.some((v) => v.includes(bone.from) && v.includes(bone.to))
            : bone.from === focus || bone.to === focus;
      for (let k = 0; k < 3; k++) rows.set(frame.axes[k], offset + 4 * k);
      rows[offset + 11] = stretch;
      rows.set(a, offset + 12);
      rows[offset + 15] = active ? 1 : 0;
    }
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, 4, joints.length, gl.RGBA, gl.FLOAT, rows);
  }
  return {
    count: joints.length,
    draw(ctx, w, h, frame, selected, metric, center, scale, rotation, dark) {
      if (gl.isContextLost()) return false;
      const width = ctx.canvas.width,
        height = ctx.canvas.height;
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      gl.viewport(0, 0, width, height);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      pose(frame, selected, metric);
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
      for (const m of meshes) gl.deleteVertexArray(m.vao);
      for (const buffer of buffers) gl.deleteBuffer(buffer);
      gl.deleteTexture(texture);
      gl.deleteProgram(program);
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}
