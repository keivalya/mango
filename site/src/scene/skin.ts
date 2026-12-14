// Mango skin: a physical material whose colour, roughness and micro-relief are painted in the
// shader from the fruit's own coordinates, so there is no texture to download and no seam.
//
// Layers, from the bottom up: golden-orange ground colour that deepens toward the apex, a faint
// green cast around the stem, patchy coral-red blush on the side that faced the sun, fine mottling,
// and lenticels (the tiny pale pores of a real mango). Roughness follows the layers: waxier on the
// blush, drier at the stem and on each lenticel.

import { Color, MeshPhysicalMaterial, Vector3, type WebGLProgramParametersWithUniforms } from "three";
import { LENGTH, SEAM } from "./shape";

export const NOISE = /* glsl */ `
vec3 mg_mod289(vec3 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec4 mg_mod289(vec4 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec4 mg_perm(vec4 x) { return mg_mod289(((x * 34.0) + 10.0) * x); }
// 3D simplex noise, after Ashima Arts and Stefan Gustavson (MIT).
float snoise(vec3 v) {
  const vec2 C = vec2(1.0 / 6.0, 1.0 / 3.0);
  vec3 i = floor(v + dot(v, C.yyy));
  vec3 x0 = v - i + dot(i, C.xxx);
  vec3 g = step(x0.yzx, x0.xyz);
  vec3 l = 1.0 - g;
  vec3 i1 = min(g.xyz, l.zxy);
  vec3 i2 = max(g.xyz, l.zxy);
  vec3 x1 = x0 - i1 + C.xxx;
  vec3 x2 = x0 - i2 + C.yyy;
  vec3 x3 = x0 - 0.5;
  i = mg_mod289(i);
  vec4 p = mg_perm(mg_perm(mg_perm(i.z + vec4(0.0, i1.z, i2.z, 1.0)) + i.y + vec4(0.0, i1.y, i2.y, 1.0)) + i.x + vec4(0.0, i1.x, i2.x, 1.0));
  vec4 j = p - 49.0 * floor(p * (1.0 / 49.0));
  vec4 x_ = floor(j * (1.0 / 7.0));
  vec4 y_ = floor(j - 7.0 * x_);
  vec4 x = (x_ * 2.0 + 0.5) / 7.0 - 1.0;
  vec4 y = (y_ * 2.0 + 0.5) / 7.0 - 1.0;
  vec4 h = 1.0 - abs(x) - abs(y);
  vec4 b0 = vec4(x.xy, y.xy);
  vec4 b1 = vec4(x.zw, y.zw);
  vec4 s0 = floor(b0) * 2.0 + 1.0;
  vec4 s1 = floor(b1) * 2.0 + 1.0;
  vec4 sh = -step(h, vec4(0.0));
  vec4 a0 = b0.xzyw + s0.xzyw * sh.xxyy;
  vec4 a1 = b1.xzyw + s1.xzyw * sh.zzww;
  vec3 g0 = vec3(a0.xy, h.x), g1 = vec3(a0.zw, h.y), g2 = vec3(a1.xy, h.z), g3 = vec3(a1.zw, h.w);
  vec4 norm = inversesqrt(vec4(dot(g0, g0), dot(g1, g1), dot(g2, g2), dot(g3, g3)));
  g0 *= norm.x; g1 *= norm.y; g2 *= norm.z; g3 *= norm.w;
  vec4 m = max(0.5 - vec4(dot(x0, x0), dot(x1, x1), dot(x2, x2), dot(x3, x3)), 0.0);
  m = m * m;
  return 105.0 * dot(m * m, vec4(dot(g0, x0), dot(g1, x1), dot(g2, x2), dot(g3, x3)));
}
float fbm(vec3 p) {
  return 0.55 * snoise(p) + 0.28 * snoise(p * 2.07 + 11.3) + 0.17 * snoise(p * 4.13 - 7.1);
}
// Distance to the nearest of a jittered lattice of points: one lenticel per cell.
float cells(vec3 p) {
  vec3 b = floor(p), f = fract(p);
  float best = 8.0;
  for (int k = -1; k <= 1; k++) for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) {
    vec3 o = vec3(float(i), float(j), float(k));
    vec3 h = fract(sin(vec3(dot(b + o, vec3(127.1, 311.7, 74.7)), dot(b + o, vec3(269.5, 183.3, 246.1)), dot(b + o, vec3(113.5, 271.9, 124.6)))) * 43758.5453);
    vec3 r = o + 0.15 + 0.7 * h - f;
    best = min(best, dot(r, r));
  }
  return sqrt(best);
}
// Bump mapping from a procedural height, after three.js's perturbNormalArb.
vec3 mg_perturb(vec3 pos, vec3 n, vec2 dh, float face) {
  vec3 sx = dFdx(pos), sy = dFdy(pos);
  vec3 r1 = cross(sy, n), r2 = cross(n, sx);
  float det = dot(sx, r1) * face;
  vec3 grad = sign(det) * (dh.x * r1 + dh.y * r2);
  return normalize(abs(det) * n - grad);
}
`;

export const SEAM_GLSL = /* glsl */ `
float mg_centre(float v) { return 1.5707963 + 0.34 + 0.22 * (v - 0.5); }
float mg_half(float v) {
  float t = (v - ${SEAM.v0.toFixed(4)}) / ${(SEAM.v1 - SEAM.v0).toFixed(4)};
  if (t <= 0.0 || t >= 1.0) return 0.0;
  return ${SEAM.width.toFixed(4)} * pow(sin(3.14159265 * t), 0.62);
}
// Signed distance in radians from the seam edge: positive inside the lens.
float mg_seam(vec2 param) { return mg_half(param.y) - abs(param.x - mg_centre(param.y)); }
`;

export type SkinUniforms = { uReveal: { value: number }; uSeam: { value: number }; uBump: { value: number }; uSun: { value: Vector3 } };

/**
 * `role` is "shell" for the fruit (it hides the lens while the panel is out), or "panel" for the
 * lens itself, which shares the skin exactly.
 */
export function skinMaterial(role: "shell" | "panel", shared: SkinUniforms): MeshPhysicalMaterial {
  const m = new MeshPhysicalMaterial({
    color: new Color("#ffffff"),
    roughness: 0.5,
    metalness: 0,
    clearcoat: 0.45,
    clearcoatRoughness: 0.26,
    sheen: 0.18,
    sheenRoughness: 0.55,
    sheenColor: new Color("#fff1cf"),
    specularIntensity: 0.55,
  });
  m.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    Object.assign(shader.uniforms, shared);
    const shell = role === "shell";
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", `#include <common>
        varying vec3 vSkin;
        ${shell ? "attribute vec2 aParam; varying vec2 vParam;" : ""}`)
      .replace("#include <begin_vertex>", `#include <begin_vertex>
        vSkin = position / ${LENGTH.toFixed(4)};
        ${shell ? "vParam = aParam;" : ""}`);
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>
        uniform float uReveal; uniform float uSeam; uniform float uBump; uniform vec3 uSun;
        varying vec3 vSkin;
        ${shell ? "varying vec2 vParam;" : ""}
        ${NOISE}
        ${SEAM_GLSL}
        float mgLenticel; float mgBlush; float mgStem; float mgSeamLine;`)
      .replace("#include <clipping_planes_fragment>", `#include <clipping_planes_fragment>
        ${shell ? "float mgInside = mg_seam(vParam); if (uReveal > 0.002 && mgInside > 0.0) discard;" : ""}`)
      .replace("#include <color_fragment>", `#include <color_fragment>
        {
          vec3 p = vSkin;
          vec3 n = normalize(p / vec3(0.72, 1.0, 0.58));
          // Ground colour: ripe gold, deepening to orange toward the apex and the dorsal edge.
          vec3 gold = vec3(1.0, 0.5, 0.018);
          vec3 orange = vec3(0.95, 0.27, 0.012);
          float away = 1.0 - smoothstep(-0.4, 0.7, dot(n, uSun));
          float deep = smoothstep(-0.1, -1.1, p.y) * 0.55 + away * 0.3;
          deep += 0.16 * fbm(p * 1.4 + 3.0);
          vec3 col = mix(gold, orange, clamp(deep, 0.0, 1.0));
          // A green cast near the stem, broken up so it fades unevenly.
          mgStem = smoothstep(0.74, 1.02, p.y + 0.1 * fbm(p * 2.3));
          col = mix(col, vec3(0.3, 0.37, 0.035), mgStem * 0.75);
          // Blush where the sun fell: the upper-left cheek, in patches.
          float facing = smoothstep(-0.25, 0.95, dot(n, uSun));
          float patches = 0.62 + 0.38 * smoothstep(-0.6, 0.6, fbm(p * 0.85 + vec3(4.2, 1.3, 0.0)));
          float streaks = 0.06 * snoise(p * vec3(3.0, 14.0, 3.0));
          mgBlush = clamp(facing * patches + streaks * facing, 0.0, 1.0) * (1.0 - mgStem);
          col = mix(col, vec3(0.86, 0.15, 0.045), smoothstep(0.12, 0.8, mgBlush) * 0.72);
          col = mix(col, vec3(0.55, 0.035, 0.022), smoothstep(0.62, 1.0, mgBlush) * 0.32);
          // Mottling.
          col *= 1.0 + 0.05 * snoise(p * 9.0);
          // Lenticels: tiny pale pores, a little greener on yellow skin and creamier on the blush.
          float c = cells(p * 30.0);
          mgLenticel = 1.0 - smoothstep(0.07, 0.15, c);
          vec3 pore = mix(vec3(0.9, 0.78, 0.32), vec3(1.0, 0.75, 0.42), mgBlush);
          col = mix(col, pore, mgLenticel * 0.55);
          // A fine crease along the seam that darkens as the panel is about to move.
          ${shell ? "mgSeamLine = 1.0 - smoothstep(0.0, 0.0045, abs(mgInside));" : "mgSeamLine = 1.0 - smoothstep(0.0, 0.045, min(vUv.x, 1.0 - vUv.x));"}
          col *= 1.0 - mgSeamLine * uSeam * 0.55;
          diffuseColor.rgb = col;
        }`)
      .replace("#include <roughnessmap_fragment>", `#include <roughnessmap_fragment>
        roughnessFactor = 0.5 - 0.12 * mgBlush + 0.14 * mgStem + 0.16 * mgLenticel + 0.05 * snoise(vSkin * 14.0);`)
      .replace("#include <normal_fragment_maps>", `#include <normal_fragment_maps>
        {
          float h = mgLenticel * 0.7 + 0.18 * snoise(vSkin * 48.0) + 0.06 * snoise(vSkin * 120.0);
          // Height in scene units, so the relief keeps its real size at any zoom.
          vec2 dh = vec2(dFdx(h), dFdy(h)) * uBump;
          normal = mg_perturb(-vViewPosition, normal, dh, faceDirection);
        }`);
  };
  m.customProgramCacheKey = () => `mango-skin-${role}`;
  if (role === "panel") m.defines = { USE_UV: "" };
  return m;
}
