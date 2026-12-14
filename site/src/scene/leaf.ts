// Mango leaves: long, narrow and pointed, folded slightly along the midrib, with a wavy edge,
// a real (thin) thickness, a glossy dark top and a paler underside with raised veins.

import {
  BufferGeometry,
  CatmullRomCurve3,
  Color,
  Float32BufferAttribute,
  MeshPhysicalMaterial,
  TubeGeometry,
  Vector3,
  type WebGLProgramParametersWithUniforms,
} from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import { NOISE } from "./skin";

export type LeafSpec = { length: number; width: number; sag: number; fold: number; twist: number; seed: number };

const THICK = 0.006;

function leafPoint(spec: LeafSpec, s: number, t: number, side: number): Vector3 {
  const { length, width, sag, fold, twist, seed } = spec;
  const irregular = 1 + 0.045 * Math.sin(s * 37 + seed) + 0.025 * Math.sin(s * 91 + seed * 2.3);
  const half = width * Math.pow(Math.sin(Math.PI * Math.pow(s, 0.82)), 0.78) * irregular * (1 - 0.18 * s);
  const a = twist * s;
  const across = t * half;
  const z = -sag * s * s * length - fold * Math.pow(Math.abs(t), 1.4) * half + 0.012 * Math.sin(s * 19 + seed) * Math.abs(t);
  return new Vector3(s * length, across * Math.cos(a), across * Math.sin(a) + z + side * THICK * 0.5 * (1 - s * 0.6));
}

function surface(spec: LeafSpec, side: number, cols: number, rows: number): BufferGeometry {
  const pos: number[] = [], uv: number[] = [], index: number[] = [];
  for (let j = 0; j <= rows; j++) {
    for (let i = 0; i <= cols; i++) {
      const s = j / rows, t = (i / cols) * 2 - 1;
      pos.push(...leafPoint(spec, s, t, side).toArray());
      uv.push(s, i / cols);
    }
  }
  for (let j = 0; j < rows; j++) {
    for (let i = 0; i < cols; i++) {
      const a = j * (cols + 1) + i, b = a + 1, c = a + cols + 1, e = c + 1;
      if (side > 0) index.push(a, b, c, b, e, c);
      else index.push(a, c, b, b, c, e);
    }
  }
  const g = new BufferGeometry();
  g.setAttribute("position", new Float32BufferAttribute(pos, 3));
  g.setAttribute("uv", new Float32BufferAttribute(uv, 2));
  g.setIndex(index);
  g.computeVertexNormals();
  return g.toNonIndexed();
}

function edges(spec: LeafSpec, rows: number): BufferGeometry {
  const pos: number[] = [], uv: number[] = [];
  for (const t of [-1, 1]) {
    for (let j = 0; j < rows; j++) {
      const s0 = j / rows, s1 = (j + 1) / rows;
      const a = leafPoint(spec, s0, t, 1), b = leafPoint(spec, s1, t, 1);
      const c = leafPoint(spec, s0, t, -1), e = leafPoint(spec, s1, t, -1);
      const quad = t > 0 ? [a, c, b, b, c, e] : [a, b, c, b, e, c];
      for (const p of quad) { pos.push(...p.toArray()); uv.push(0.5, 0.5); }
    }
  }
  const g = new BufferGeometry();
  g.setAttribute("position", new Float32BufferAttribute(pos, 3));
  g.setAttribute("uv", new Float32BufferAttribute(uv, 2));
  g.computeVertexNormals();
  return g;
}

/** Leaf blade plus its stalk. Groups: 0 top, 1 underside, 2 edge and stalk. */
export function leafGeometry(spec: LeafSpec): BufferGeometry {
  const top = surface(spec, 1, 14, 90), bottom = surface(spec, -1, 14, 90), rim = edges(spec, 90);
  const stalk = new TubeGeometry(
    new CatmullRomCurve3([new Vector3(-0.16, 0, -0.03), new Vector3(-0.08, 0, 0.0), new Vector3(0.01, 0, 0)]),
    8, 0.011, 6, false,
  ).toNonIndexed();
  const merged = mergeGeometries([top, bottom, mergeGeometries([rim, stalk])!], true)!;
  return merged;
}

const VEINS = /* glsl */ `
float mgVein(vec2 uv) {
  float s = uv.x, t = uv.y * 2.0 - 1.0;
  float mid = 1.0 - smoothstep(0.0, 0.05 * (1.0 - 0.7 * s) + 0.008, abs(t));
  float q = (s - abs(t) * 0.16) * 17.0;
  float lateral = 1.0 - smoothstep(0.015, 0.075, abs(fract(q + 0.5) - 0.5));
  lateral *= smoothstep(0.03, 0.12, abs(t)) * (1.0 - smoothstep(0.78, 0.97, abs(t))) * smoothstep(0.03, 0.1, s);
  return max(mid, lateral * 0.55);
}
`;

function leafMaterial(face: "top" | "under"): MeshPhysicalMaterial {
  const top = face === "top";
  const m = new MeshPhysicalMaterial({
    color: new Color(top ? "#2f6a33" : "#86ab62"),
    roughness: top ? 0.36 : 0.62,
    clearcoat: top ? 0.45 : 0,
    clearcoatRoughness: 0.3,
    sheen: top ? 0 : 0.3,
    sheenColor: new Color("#c9e0a0"),
  });
  m.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>\n${NOISE}\n${VEINS}\nfloat mgV;`)
      .replace("#include <color_fragment>", `#include <color_fragment>
        mgV = mgVein(vUv);
        vec3 veinCol = ${top ? "vec3(0.36, 0.5, 0.16)" : "vec3(0.62, 0.72, 0.36)"};
        float tone = 0.88 + 0.12 * snoise(vec3(vUv * vec2(6.0, 3.0), 1.7)) + 0.1 * vUv.x;
        diffuseColor.rgb = mix(diffuseColor.rgb * tone, veinCol, mgV * ${top ? "0.55" : "0.7"});`)
      .replace("#include <normal_fragment_maps>", `#include <normal_fragment_maps>
        {
          float h = mgV * ${top ? "-1.0" : "1.0"};
          normal = mg_perturb(-vViewPosition, normal, vec2(dFdx(h), dFdy(h)) * 0.0028, faceDirection);
        }`);
  };
  m.customProgramCacheKey = () => `mango-leaf-${face}`;
  m.defines = { USE_UV: "" };
  return m;
}

export function leafMaterials() {
  const edge = new MeshPhysicalMaterial({ color: new Color("#3d6a33"), roughness: 0.6 });
  return [leafMaterial("top"), leafMaterial("under"), edge];
}
