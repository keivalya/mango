// Meshes built from the shape function: the shell, the seam panel with real thickness, and the
// wall of the opening the panel leaves behind.

import { BufferGeometry, Float32BufferAttribute, Vector3 } from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import { direction, seamCentre, seamHalfWidth, SEAM, surface } from "./shape";

const d = new Vector3();

function point(theta: number, v: number, out = new Vector3()): Vector3 {
  return surface(...direction(theta, v, d).toArray(), out);
}

/** Outward surface normal by central differences in (theta, v). */
function normalAt(theta: number, v: number, out = new Vector3()): Vector3 {
  const e = 1e-3;
  const a = point(theta + e, v), b = point(theta - e, v);
  const c = point(theta, Math.min(1, v + e)), f = point(theta, Math.max(0, v - e));
  const du = a.sub(b), dv = c.sub(f);
  return out.crossVectors(dv, du).normalize();
}

/**
 * The closed shell as one indexed grid that wraps around, with a single vertex at each pole so
 * normals stay smooth everywhere. Each vertex carries (theta, v) for the skin shader and the seam.
 */
export function shellGeometry(segU: number, segV: number): BufferGeometry {
  const pos: number[] = [], param: number[] = [], index: number[] = [];
  const p = new Vector3();
  pos.push(...point(0, 0, p).toArray()); param.push(0, 0); // apex
  for (let j = 1; j < segV; j++) {
    const v = j / segV;
    for (let i = 0; i < segU; i++) {
      const theta = (i / segU) * Math.PI * 2;
      pos.push(...point(theta, v, p).toArray());
      param.push(theta, v);
    }
  }
  pos.push(...point(0, 1, p).toArray()); param.push(0, 1); // stem end
  const row = (j: number, i: number) => 1 + (j - 1) * segU + (i % segU);
  const last = pos.length / 3 - 1;
  for (let i = 0; i < segU; i++) index.push(0, row(1, i), row(1, i + 1));
  for (let j = 1; j < segV - 1; j++) {
    for (let i = 0; i < segU; i++) {
      const a = row(j, i), b = row(j, i + 1), c = row(j + 1, i), e = row(j + 1, i + 1);
      index.push(a, c, b, b, c, e);
    }
  }
  for (let i = 0; i < segU; i++) index.push(row(segV - 1, i), last, row(segV - 1, i + 1));
  const g = new BufferGeometry();
  g.setAttribute("position", new Float32BufferAttribute(pos, 3));
  g.setAttribute("aParam", new Float32BufferAttribute(param, 2));
  g.setIndex(index);
  g.computeVertexNormals();
  return g;
}

function grid(cols: number, rows: number, at: (s: number, t: number) => Vector3, flip = false) {
  const pos: number[] = [], uv: number[] = [], index: number[] = [];
  for (let j = 0; j <= rows; j++) {
    for (let i = 0; i <= cols; i++) {
      pos.push(...at(i / cols, j / rows).toArray());
      uv.push(i / cols, j / rows);
    }
  }
  for (let j = 0; j < rows; j++) {
    for (let i = 0; i < cols; i++) {
      const a = j * (cols + 1) + i, b = a + 1, c = a + cols + 1, e = c + 1;
      if (flip) index.push(a, c, b, b, c, e);
      else index.push(a, b, c, b, e, c);
    }
  }
  const g = new BufferGeometry();
  g.setAttribute("position", new Float32BufferAttribute(pos, 3));
  g.setAttribute("uv", new Float32BufferAttribute(uv, 2));
  g.setIndex(index);
  g.computeVertexNormals();
  return g.toNonIndexed();
}

export const THICKNESS = 0.028;

/** Seam coordinates: s across the lens (0..1), t along it (0..1). */
function seamParam(s: number, t: number) {
  const v = SEAM.v0 + t * (SEAM.v1 - SEAM.v0);
  return { theta: seamCentre(v) + (2 * s - 1) * seamHalfWidth(v), v };
}

function seamPoint(s: number, t: number, depth: number) {
  const { theta, v } = seamParam(s, t);
  const out = point(theta, v);
  if (depth) out.addScaledVector(normalAt(theta, v), -depth);
  return out;
}

/** A solid lens: outer skin, inner face and the two side walls. Groups: 0 skin, 1 cut faces. */
export function panelGeometry(cols = 10, rows = 72): BufferGeometry {
  const outer = grid(cols, rows, (s, t) => seamPoint(s, t, 0));
  const inner = grid(cols, rows, (s, t) => seamPoint(s, t, THICKNESS), true);
  const walls = seamWalls(rows, false);
  const parts = [outer, inner, walls];
  for (const g of parts) {
    if (!g.getAttribute("uv")) g.setAttribute("uv", new Float32BufferAttribute(new Float32Array(g.getAttribute("position").count * 2), 2));
  }
  const merged = mergeGeometries(parts, true)!;
  // Two material groups: skin for the outer face, cut flesh for the inner face and walls.
  merged.clearGroups();
  const nOuter = outer.getAttribute("position").count;
  merged.addGroup(0, nOuter, 0);
  merged.addGroup(nOuter, merged.getAttribute("position").count - nOuter, 1);
  return merged;
}

/** The walls along both long edges of the lens, from the skin down to the inner face. */
export function seamWalls(rows = 72, inward = true): BufferGeometry {
  const sides = [0, 1].map((s) =>
    grid(1, rows, (k, t) => seamPoint(s, t, k * THICKNESS), (s === 0) !== inward),
  );
  return mergeGeometries(sides)!;
}

/** A frame at the middle of the seam: origin on the skin, x across, y along, z outward. */
export function seamFrame() {
  const mid = seamParam(0.5, 0.5);
  const origin = point(mid.theta, mid.v);
  const normal = normalAt(mid.theta, mid.v);
  const along = point(mid.theta, mid.v + 0.01).sub(point(mid.theta, mid.v - 0.01)).normalize();
  const across = new Vector3().crossVectors(along, normal).normalize();
  // The hinge runs along the dorsal edge of the lens.
  const hingeA = seamPoint(0, 0.2, 0), hingeB = seamPoint(0, 0.8, 0);
  return { origin, normal, along, across, hingeA, hingeB };
}
