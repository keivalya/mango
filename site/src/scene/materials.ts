// Physically based materials for Doodle's parts. Surface detail (print layers, brushing, the
// wheel's rubber tread) is drawn in the shader from each part's own CAD coordinates, so it needs
// no textures and stays sharp at any distance.

import { Color, MeshPhysicalMaterial, type Material, type WebGLProgramParametersWithUniforms } from "three";

const NOISE = /* glsl */ `
varying vec3 vCad;
float mg_hash(vec3 p) { p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float mg_noise(vec3 x) {
  vec3 i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(mg_hash(i), mg_hash(i + vec3(1,0,0)), f.x), mix(mg_hash(i + vec3(0,1,0)), mg_hash(i + vec3(1,1,0)), f.x), f.y),
             mix(mix(mg_hash(i + vec3(0,0,1)), mg_hash(i + vec3(1,0,1)), f.x), mix(mg_hash(i + vec3(0,1,1)), mg_hash(i + vec3(1,1,1)), f.x), f.y), f.z);
}
`;

type Detail = {
  /** GLSL that may change diffuseColor.rgb, roughnessFactor and the float mgBump (height, mm). */
  surface: string;
  bump?: number;
};

/** Hooks a MeshPhysicalMaterial so its fragment shader can read the CAD-space position. */
function detailed(material: MeshPhysicalMaterial, detail: Detail, key: string): MeshPhysicalMaterial {
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nvarying vec3 vCad;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvCad = position;");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>\n${NOISE}`)
      .replace(
        "#include <roughnessmap_fragment>",
        `#include <roughnessmap_fragment>
        float mgBump = 0.0;
        ${detail.surface}`,
      )
      .replace(
        "#include <normal_fragment_maps>",
        `#include <normal_fragment_maps>
        {
          // Perturb the normal by the screen-space slope of the height.
          vec3 dpx = dFdx(-vViewPosition), dpy = dFdy(-vViewPosition);
          float hx = dFdx(mgBump), hy = dFdy(mgBump);
          vec3 r1 = cross(dpy, normal), r2 = cross(normal, dpx);
          float det = dot(dpx, r1);
          vec3 grad = sign(det) * (hx * r1 + hy * r2);
          normal = normalize(abs(det) * normal - grad * ${((detail.bump ?? 0) * 0.01).toFixed(5)}); // heights are in mm, the scene in 100 mm units
        }`,
      );
  };
  material.customProgramCacheKey = () => key;
  return material;
}

export type DoodleMaterials = { [key: string]: Material | Material[]; all: Material[] };

export function doodleMaterials(): DoodleMaterials {
  // Printed PLA in mango yellow: fine layer lines along the build axis, slightly satin.
  const deck = detailed(
    new MeshPhysicalMaterial({ color: new Color("#ffb51b"), roughness: 0.5, sheen: 0.25, sheenRoughness: 0.6, sheenColor: new Color("#fff0c8"), clearcoat: 0.08, clearcoatRoughness: 0.6 }),
    {
      surface: /* glsl */ `
        float layer = vCad.z / 0.2;
        float lines = smoothstep(0.0, 1.0, abs(fract(layer) - 0.5) * 2.0);
        float fade = 1.0 - smoothstep(0.12, 0.45, fwidth(layer));
        mgBump = lines * 0.03 * fade;
        diffuseColor.rgb *= 1.0 - 0.03 * lines * fade;
        diffuseColor.rgb *= 0.985 + 0.03 * mg_noise(vCad * 0.35);
        roughnessFactor = clamp(roughnessFactor + 0.05 * (mg_noise(vCad * 1.7) - 0.5), 0.0, 1.0);
      `,
      bump: 1,
    },
    "deck",
  );

  // Brushed aluminium gearmotor cans, brushed along the shaft.
  const motor = detailed(
    new MeshPhysicalMaterial({ color: new Color("#c9ccce"), metalness: 1, roughness: 0.3 }),
    {
      surface: /* glsl */ `
        float brush = mg_noise(vec3(vCad.x * 0.2, vCad.y * 9.0, vCad.z * 9.0));
        roughnessFactor = clamp(0.26 + 0.08 * brush, 0.0, 1.0);
        diffuseColor.rgb *= 0.97 + 0.05 * brush;
        // The output shaft: plain ground steel.
        float shaft = step(39.0, abs(vCad.x));
        diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.62, 0.62, 0.6), shaft);
        roughnessFactor = mix(roughnessFactor, 0.18, shaft);
        mgBump = 0.0;
      `,
      bump: 1,
    },
    "motor",
  );

  // Wheel: warm white polymer hub with a natural rubber tread on the outer rim.
  const wheel = detailed(
    new MeshPhysicalMaterial({ color: new Color("#f1eee6"), roughness: 0.42, clearcoat: 0.2, clearcoatRoughness: 0.4 }),
    {
      surface: /* glsl */ `
        float r = length(vCad.yz - vec2(0.0, 20.0));
        float tread = smoothstep(16.9, 17.2, r);
        vec3 rubber = vec3(0.034, 0.034, 0.032) * (0.96 + 0.08 * mg_noise(vCad * 2.0));
        diffuseColor.rgb = mix(diffuseColor.rgb, rubber, tread);
        roughnessFactor = mix(roughnessFactor, 0.62 + 0.06 * mg_noise(vCad * 1.5), tread);
        mgBump = 0.0;
      `,
      bump: 1,
    },
    "wheel",
  );
  wheel.clearcoat = 0.12;

  const battery = detailed(
    new MeshPhysicalMaterial({ color: new Color("#2d2e2b"), roughness: 0.5, clearcoat: 0.35, clearcoatRoughness: 0.35 }),
    { surface: /* glsl */ `diffuseColor.rgb *= 0.98 + 0.04 * mg_noise(vCad * 0.6); mgBump = mg_noise(vCad * 14.0) * 0.0008;`, bump: 1 },
    "battery",
  );

  // The controller envelope in a botanical green solder-mask finish.
  const controller = detailed(
    new MeshPhysicalMaterial({ color: new Color("#1f4a34"), roughness: 0.38, clearcoat: 0.55, clearcoatRoughness: 0.22 }),
    { surface: /* glsl */ `diffuseColor.rgb *= 0.95 + 0.1 * mg_noise(vCad * 1.3);`, bump: 0 },
    "controller",
  );

  const skid = new MeshPhysicalMaterial({ color: new Color("#f3f1ea"), roughness: 0.28, clearcoat: 0.3, clearcoatRoughness: 0.3 });

  // Marker: graphite barrel, black felt tip below 6 mm.
  const marker = detailed(
    new MeshPhysicalMaterial({ color: new Color("#262724"), roughness: 0.34, clearcoat: 0.6, clearcoatRoughness: 0.18 }),
    {
      surface: /* glsl */ `
        float tip = 1.0 - step(6.0, vCad.z);
        diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.02), tip);
        roughnessFactor = mix(roughnessFactor, 0.9, tip);
      `,
    },
    "marker",
  );

  const tie = new MeshPhysicalMaterial({ color: new Color("#1d1d1b"), roughness: 0.48, clearcoat: 0.2 });

  const all = [deck, motor, wheel, battery, controller, skid, marker, tie];
  return { deck, left_motor: motor, right_motor: motor, left_wheel: wheel, right_wheel: wheel, battery, controller, skid, marker, tie, all };
}
