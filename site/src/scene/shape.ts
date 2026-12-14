// The mango's shape, as one function from a point on the unit sphere to the fruit's surface.
//
// Reference: a ripe mango is an oblong drupe, longer than wide and flattened side to side into two
// broad "cheeks". Seen from a cheek it is kidney-shaped: the dorsal edge (here −x) is a full convex
// curve, the ventral edge (+x) is flatter and carries a small "beak" about a third of the way up
// from the apex. The shoulders beside the stem are uneven and the stem sits in a shallow cavity.
// The lower body is fuller than the shoulders.

import { MathUtils, Vector3 } from "three";

export const LENGTH = 1.32; // half-length along y, in scene units

const smooth = MathUtils.smoothstep;

/** Surface point for the unit direction (x, y, z). Writes into `out`. */
export function surface(x: number, y: number, z: number, out: Vector3): Vector3 {
  // Fuller below, narrower at the shoulders.
  const girth = 1.06 - 0.13 * y;
  let px = x * 0.7 * girth;
  let py = y;
  let pz = z * 0.56 * (1.03 - 0.1 * y);

  // Uneven shoulders: the dorsal one rises and rounds over; the ventral one drops away.
  const top = smooth(y, 0.15, 1);
  py += 0.075 * top * -x;
  px -= 0.035 * top * top;

  // Kidney bend: both ends curve toward the ventral side.
  px += 0.2 * y * y - 0.07;
  // The dorsal edge is a full convex curve.
  px -= 0.07 * (1 - y * y) * smooth(-x, 0, 1);

  // The apex leans ventral, and the beak is a small pointed nub on the ventral edge.
  const low = smooth(-y, 0.55, 1);
  px += 0.07 * low;
  const beak = Math.exp(-((y + 0.52) ** 2) / 0.0045 - (z * z) / 0.02) * smooth(x, 0.2, 0.9);
  px += 0.07 * beak;
  py -= 0.012 * beak;

  // Stem cavity: a shallow recess at the top.
  const r2 = x * x + z * z;
  py -= 0.045 * Math.exp(-r2 / 0.01) * smooth(y, 0.8, 1);

  return out.set(px * LENGTH, py * LENGTH, pz * LENGTH);
}

/** Where the stem leaves the fruit, and the direction it grows. */
export function stemBase(out: Vector3): Vector3 {
  return surface(0, 1, 0, out);
}

// The seam: a narrow lens-shaped segment of the right cheek. Parameters are the sphere angle
// theta (around y, theta = π/2 faces +z) and v from 0 at the apex to 1 at the stem.
export const SEAM = { v0: 0.3, v1: 0.76, width: 0.2 };

export function seamCentre(v: number): number {
  return Math.PI / 2 + 0.34 + 0.22 * (v - 0.5);
}

export function seamHalfWidth(v: number): number {
  const t = (v - SEAM.v0) / (SEAM.v1 - SEAM.v0);
  if (t <= 0 || t >= 1) return 0;
  return SEAM.width * Math.pow(Math.sin(Math.PI * t), 0.62);
}

/** Unit-sphere direction for (theta, v). */
export function direction(theta: number, v: number, out: Vector3): Vector3 {
  const phi = Math.PI * (1 - v);
  const s = Math.sin(phi);
  return out.set(s * Math.cos(theta), Math.cos(phi), s * Math.sin(theta));
}
