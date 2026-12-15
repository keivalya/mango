// The scroll story as pure functions of progress p (0 at the top, 1 at the end). The live scene,
// the overlays and the still images all read the same numbers, so every state is reproducible
// and scrolling back plays everything in reverse.

export const clamp01 = (x: number) => Math.min(1, Math.max(0, x));
export const smooth = (x: number) => { const t = clamp01(x); return t * t * (3 - 2 * t); };
/** 0 before a, 1 after b, eased between. */
export const ramp = (p: number, a: number, b: number) => smooth((p - a) / (b - a));
/** Rises over [a, b], holds, falls over [c, d]. */
export const window4 = (p: number, a: number, b: number, c: number, d: number) => Math.min(ramp(p, a, b), 1 - ramp(p, c, d));

/** The moments, by name, with the progress at which each one is fully composed. */
export const MOMENTS = {
  robot: 0,
  request: 0.22,
  geometry: 0.34, // the line drawing, before the solid rises
  parts: 0.56,
  motion: 0.7565, // 3.4 s into the replay, just past the third corner
  outputs: 1,
} as const;
export type MomentName = keyof typeof MOMENTS;

export type StoryState = {
  /** Finished solid, 0 = gone, 1 = whole. Drawn as a sweep along the height. */
  solid: number;
  /** Feature edges of every part. */
  edges: number;
  /** Construction lines and dimensions. */
  construction: number;
  explode: number;
  /** Seconds into the replayed motion. */
  motionTime: number;
  /** Paper, requested path and simulated path. */
  paths: number;
  layout: number;
  camera: CameraKey;
};

export type CameraKey = { azimuth: number; elevation: number; distance: number; tx: number; ty: number; tz: number; lift: number };

// Camera compositions. Azimuth is around the vertical from the robot's front, in degrees;
// target in world units (1 unit = 100 mm); lift shifts the frame so the subject sits low.
const CAMERAS: [number, CameraKey][] = [
  [0, { azimuth: -46, elevation: 17, distance: 7.0, tx: 0, ty: 0.26, tz: 0, lift: 0 }],
  [0.2, { azimuth: -30, elevation: 24, distance: 7.6, tx: 0, ty: 0.24, tz: 0, lift: 0 }],
  [0.4, { azimuth: -32, elevation: 26, distance: 7.4, tx: 0, ty: 0.22, tz: 0, lift: 0 }],
  [0.55, { azimuth: -40, elevation: 18, distance: 10.2, tx: 0, ty: 0.42, tz: 0, lift: 0 }],
  [0.66, { azimuth: -18, elevation: 60, distance: 9.4, tx: -0.25, ty: -0.04, tz: -0.25, lift: 0 }],
  [0.86, { azimuth: -18, elevation: 60, distance: 9.4, tx: -0.25, ty: -0.04, tz: -0.25, lift: 0 }],
  [1, { azimuth: -12, elevation: 50, distance: 11.4, tx: 0.42, ty: -0.05, tz: 0.06, lift: 0 }],
];

function cameraAt(p: number): CameraKey {
  let i = 0;
  while (i < CAMERAS.length - 2 && p > CAMERAS[i + 1][0]) i++;
  const [p0, a] = CAMERAS[i], [p1, b] = CAMERAS[i + 1];
  const t = smooth((p - p0) / (p1 - p0));
  const out = {} as CameraKey;
  for (const k of Object.keys(a) as (keyof CameraKey)[]) out[k] = a[k] + (b[k] - a[k]) * t;
  return out;
}

export const MOTION_SECONDS = 8;

export function storyAt(p: number): StoryState {
  // Request: the robot dissolves back into an idea while the request is written.
  const gone = ramp(p, 0.07, 0.15);
  // Geometry: construction lines, then edges, then the solid rises.
  const construction = window4(p, 0.27, 0.32, 0.44, 0.5);
  const edges = window4(p, 0.3, 0.34, 0.42, 0.47);
  const rebuilt = ramp(p, 0.34, 0.42);
  const solid = Math.min(1, 1 - gone + rebuilt);
  return {
    solid,
    edges,
    construction,
    explode: window4(p, 0.47, 0.55, 0.59, 0.65),
    motionTime: clamp01((p - 0.68) / 0.18) * MOTION_SECONDS, // linear, so scrolling scrubs time
    paths: window4(p, 0.63, 0.67, 0.88, 0.92),
    layout: ramp(p, 0.89, 0.98),
    camera: cameraAt(p),
  };
}

/** Overlay opacities, by element. */
export function overlaysAt(p: number) {
  return {
    headline: 1 - ramp(p, 0.02, 0.07),
    request: window4(p, 0.09, 0.13, 0.25, 0.29),
    typed: ramp(p, 0.12, 0.2),
    dimensions: window4(p, 0.3, 0.34, 0.43, 0.47),
    parts: window4(p, 0.51, 0.55, 0.59, 0.62),
    motion: window4(p, 0.65, 0.68, 0.88, 0.91),
    outputs: ramp(p, 0.93, 0.98),
  };
}
