// The engineering inside: a small machined bracket under the seam, carrying a brass gear pair
// that drives a two-link arm, held down by recessed cap screws. Built in a local frame where
// x runs across the seam, y along it and z points out through the opening.

import {
  BoxGeometry,
  Color,
  CylinderGeometry,
  ExtrudeGeometry,
  Group,
  Mesh,
  MeshPhysicalMaterial,
  Shape,
  type Material,
} from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";

function gearShape(teeth: number, r: number, depth: number, bore: number): Shape {
  const shape = new Shape();
  const steps = teeth * 4;
  for (let i = 0; i <= steps; i++) {
    const a = (i / steps) * Math.PI * 2;
    const phase = i % 4;
    const rr = phase === 1 || phase === 2 ? r : r - depth;
    const x = Math.cos(a) * rr, y = Math.sin(a) * rr;
    if (i === 0) shape.moveTo(x, y);
    else shape.lineTo(x, y);
  }
  const hole = new Shape();
  hole.absarc(0, 0, bore, 0, Math.PI * 2, true);
  shape.holes.push(hole);
  return shape;
}

export type Mechanism = { group: Group; update: (open: number, time: number) => void; materials: Material[] };

export function mechanism(): Mechanism {
  const aluminium = new MeshPhysicalMaterial({
    color: new Color("#d4d6d9"), metalness: 1, roughness: 0.34, anisotropy: 0.8, anisotropyRotation: Math.PI / 2,
    clearcoat: 0.2, clearcoatRoughness: 0.2,
  });
  const brass = new MeshPhysicalMaterial({ color: new Color("#d3a24e"), metalness: 1, roughness: 0.26 });
  const steel = new MeshPhysicalMaterial({ color: new Color("#5b5f66"), metalness: 1, roughness: 0.4 });
  const dark = new MeshPhysicalMaterial({ color: new Color("#1d1f22"), metalness: 0.4, roughness: 0.55 });

  const group = new Group();

  // Bracket: a long, narrow machined plate with a raised boss.
  const plate = new Mesh(new RoundedBoxGeometry(0.15, 0.62, 0.022, 3, 0.008), aluminium);
  group.add(plate);
  const rail = new Mesh(new RoundedBoxGeometry(0.03, 0.5, 0.016, 2, 0.004), aluminium);
  rail.position.set(-0.045, 0, 0.018);
  group.add(rail);

  // Recessed cap screws at the four corners.
  for (const [x, y] of [[-0.05, -0.27], [0.05, -0.27], [-0.05, 0.27], [0.05, 0.27]]) {
    const counterbore = new Mesh(new CylinderGeometry(0.012, 0.012, 0.004, 20), dark);
    counterbore.rotation.x = Math.PI / 2;
    counterbore.position.set(x, y, 0.0095);
    const head = new Mesh(new CylinderGeometry(0.0085, 0.0085, 0.006, 20), steel);
    head.rotation.x = Math.PI / 2;
    head.position.set(x, y, 0.009);
    const socket = new Mesh(new CylinderGeometry(0.0036, 0.0036, 0.004, 6), dark);
    socket.rotation.x = Math.PI / 2;
    socket.position.set(x, y, 0.0115);
    group.add(counterbore, head, socket);
  }

  // Gear pair.
  const extrude = { depth: 0.01, bevelEnabled: true, bevelThickness: 0.0015, bevelSize: 0.0012, bevelSegments: 2, curveSegments: 4 };
  const big = new Mesh(new ExtrudeGeometry(gearShape(18, 0.05, 0.007, 0.008), extrude), brass);
  big.position.set(0.012, -0.08, 0.013);
  const small = new Mesh(new ExtrudeGeometry(gearShape(10, 0.029, 0.006, 0.005), extrude), brass);
  small.position.set(0.012, 0.0, 0.013);
  const hub = new Mesh(new CylinderGeometry(0.009, 0.009, 0.026, 16), steel);
  hub.rotation.x = Math.PI / 2;
  hub.position.set(0.012, -0.08, 0.02);
  group.add(big, small, hub);

  // Two-link arm driven by the small gear's shaft.
  const shoulder = new Group();
  shoulder.position.set(0.012, 0.0, 0.032);
  const link1 = new Mesh(new RoundedBoxGeometry(0.022, 0.13, 0.01, 2, 0.004), aluminium);
  link1.position.y = 0.055;
  const pin1 = new Mesh(new CylinderGeometry(0.008, 0.008, 0.016, 16), steel);
  pin1.rotation.x = Math.PI / 2;
  const elbow = new Group();
  elbow.position.y = 0.11;
  const pin2 = new Mesh(new CylinderGeometry(0.0065, 0.0065, 0.022, 16), brass);
  pin2.rotation.x = Math.PI / 2;
  const link2 = new Mesh(new RoundedBoxGeometry(0.018, 0.1, 0.008, 2, 0.003), brass);
  link2.position.set(0, 0.045, 0.009);
  const tip = new Mesh(new BoxGeometry(0.03, 0.008, 0.008), steel);
  tip.position.set(0, 0.095, 0.009);
  elbow.add(pin2, link2, tip);
  shoulder.add(pin1, link1, elbow);
  group.add(shoulder);

  const update = (open: number, time: number) => {
    const sweep = open * (0.35 + 0.08 * Math.sin(time * 1.4));
    shoulder.rotation.z = -0.2 + sweep;
    elbow.rotation.z = 0.25 - sweep * 1.4;
    small.rotation.z = sweep * 3.2;
    big.rotation.z = -sweep * 3.2 * (10 / 18);
  };
  update(0, 0);
  return { group, update, materials: [aluminium, brass, steel, dark] };
}
