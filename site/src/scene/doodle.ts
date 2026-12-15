// Doodle, assembled from its CAD parts. Everything below `cad` is in the CAD frame: millimetres,
// +Y forward, +Z up, marker tip at the origin. The assembly can be exploded along its real
// assembly axes, driven along a replayed path, and laid out part by part.

import {
  BufferAttribute,
  BufferGeometry,
  CatmullRomCurve3,
  Group,
  LineBasicMaterial,
  LineSegments,
  Mesh,
  Quaternion,
  TubeGeometry,
  Vector3,
  type Material,
} from "three";
import type { GLTF } from "three/examples/jsm/loaders/GLTFLoader.js";
import { doodleMaterials } from "./materials";
import type { Motion, Params } from "./kinematics";

export type PartKey = "deck" | "left_motor" | "right_motor" | "left_wheel" | "right_wheel" | "skid" | "battery" | "controller" | "marker";

type Part = {
  key: PartKey;
  /** Moves the part away from its seat and back. */
  holder: Group;
  /** Spins about the part's axle (wheels only). */
  spinner: Group;
  mesh: Mesh;
  edges: LineSegments;
  bounds: [Vector3, Vector3];
  /** Direction and distance (mm) of the exploded position, along the assembly axis. */
  explode: Vector3;
  /** Laid-out position and orientation for the parts arrangement. */
  layout: { position: Vector3; rotation: Quaternion };
};

// Assembly axes: wheels slide off their shafts, motors drop out of their ties, the marker lifts
// out of the collar, the electronics lift off the deck and the glide drops away.
const EXPLODE: Record<PartKey, [number, number, number]> = {
  deck: [0, 0, 0],
  left_wheel: [-52, 0, -10],
  right_wheel: [52, 0, -10],
  left_motor: [-14, 0, -38],
  right_motor: [14, 0, -38],
  marker: [0, 0, 96],
  battery: [0, -10, 42],
  controller: [0, 10, 42],
  skid: [0, -6, -46],
};

/** Back to float millimetres: the shaders read CAD coordinates straight from the positions. */
function dequantize(mesh: Mesh) {
  mesh.updateMatrix();
  const g = mesh.geometry;
  for (const name of ["position", "normal"]) {
    const a = g.getAttribute(name);
    const out = new Float32Array(a.count * 3);
    for (let i = 0; i < a.count; i++) out.set([a.getX(i), a.getY(i), a.getZ(i)], i * 3);
    g.setAttribute(name, new BufferAttribute(out, 3));
  }
  g.applyMatrix4(mesh.matrix);
  mesh.position.set(0, 0, 0);
  mesh.quaternion.identity();
  mesh.scale.set(1, 1, 1);
}

const q = (x: number, y: number, z: number) => new Quaternion().setFromAxisAngle(new Vector3(x, y, z).normalize(), Math.PI / 2);
const NONE = new Quaternion();

export type Doodle = Awaited<ReturnType<typeof buildDoodle>>;

export function buildDoodle(gltf: GLTF) {
  const extras = gltf.scene.userData as { parameters: Params & Record<string, number>; motion: Motion; edges: Record<string, number[]> };
  const params = extras.parameters;
  const axle = params.wheel_diameter / 2;
  const materials = doodleMaterials();
  const edgeMaterial = new LineBasicMaterial({ color: 0x191a18, transparent: true, opacity: 0, depthWrite: false });

  const cad = new Group(); // CAD frame inside the world
  cad.rotation.x = -Math.PI / 2;
  cad.scale.setScalar(0.01);
  const body = new Group(); // follows the replayed pose
  cad.add(body);

  const parts = new Map<PartKey, Part>();
  const found: Mesh[] = [];
  gltf.scene.traverse((node) => { if ((node as Mesh).isMesh) found.push(node as Mesh); });
  for (const node of found) {
    const key = node.name as PartKey;
    const mesh = node as Mesh;
    dequantize(mesh);
    mesh.material = materials[key] as Material;
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    const [lo, hi] = (mesh.userData.bounds ?? (mesh.parent?.userData.bounds as number[][])) as number[][];
    const bounds: [Vector3, Vector3] = [new Vector3(...lo), new Vector3(...hi)];
    // The CAD's own feature edges, exported alongside the surfaces.
    const edgeGeometry = new BufferGeometry();
    edgeGeometry.setAttribute("position", new BufferAttribute(new Float32Array(extras.edges[key] ?? []), 3));
    const edges = new LineSegments(edgeGeometry, edgeMaterial);
    edges.renderOrder = 2;

    const holder = new Group();
    const spinner = new Group();
    // Wheels turn about their own axle line.
    if (key.endsWith("wheel")) spinner.position.set(0, 0, axle);
    const inner = new Group();
    inner.position.copy(spinner.position).negate();
    inner.add(mesh, edges);
    spinner.add(inner);
    holder.add(spinner);
    body.add(holder);
    parts.set(key, { key, holder, spinner, mesh, edges, bounds, explode: new Vector3(...EXPLODE[key]), layout: { position: new Vector3(), rotation: new Quaternion() } });
  }

  // Cable ties: two per motor, through the deck's slot pairs and under the motor body.
  const deckBottom = axle + (params.deck_rise ?? 5);
  const deckTop = deckBottom + params.deck_thickness;
  const ties: Group[] = [];
  for (const [side, sign] of [["left", -1], ["right", 1]] as const) {
    const group = new Group();
    for (const x of [19, 32]) {
      const top = deckTop + 0.55, bottom = axle - 5 - 0.55, half = 8;
      const pts = [
        [-half, top], [-half + 2.5, top + 0.15], [half - 2.5, top + 0.15], [half, top],
        [half, deckBottom - 1], [6.4, bottom + 1.2], [0, bottom], [-6.4, bottom + 1.2], [-half, deckBottom - 1],
      ].map(([y, z]) => new Vector3(sign * x, y, z));
      const curve = new CatmullRomCurve3(pts, true, "catmullrom", 0.1);
      const tie = new Mesh(new TubeGeometry(curve, 120, 0.55, 6, true), materials.tie as Material);
      tie.castShadow = true;
      group.add(tie);
      // The locking head sits on top of the deck.
      const head = new Mesh(new TubeGeometry(new CatmullRomCurve3([new Vector3(sign * x, -half + 1, top + 0.4), new Vector3(sign * x, -half + 4.2, top + 0.4)]), 2, 1.25, 8, false), materials.tie as Material);
      head.castShadow = true;
      group.add(head);
    }
    group.userData.side = side;
    parts.get(`${side}_motor` as PartKey)!.spinner.add(group);
    ties.push(group);
  }

  // Layout for the outputs moment: each part resting on the ground in a natural pose (mm).
  const lay = (key: PartKey, x: number, y: number, rotation: Quaternion = NONE) => {
    const part = parts.get(key)!;
    // Work out the lowest point after rotation, so the part rests on the ground.
    const corners: Vector3[] = [];
    const [lo, hi] = part.bounds;
    for (const cx of [lo.x, hi.x]) for (const cy of [lo.y, hi.y]) for (const cz of [lo.z, hi.z]) corners.push(new Vector3(cx, cy, cz));
    const centre = lo.clone().add(hi).multiplyScalar(0.5);
    const turned = corners.map((c) => c.sub(centre).applyQuaternion(rotation));
    const minZ = Math.min(...turned.map((c) => c.z));
    // position = where the part's seat origin goes so that its centre lands at (x, y) on the ground
    const offset = centre.clone().applyQuaternion(rotation).negate();
    part.layout.position.set(x, y, -minZ).add(offset);
    part.layout.rotation.copy(rotation);
  };
  lay("deck", 0, 4);
  lay("marker", 0, -72, q(0, 1, 0));
  lay("left_wheel", -96, 34, q(0, 1, 0));
  lay("right_wheel", -96, -18, q(0, 1, 0));
  lay("left_motor", 92, 36);
  lay("right_motor", 92, 14);
  lay("battery", 92, -22);
  lay("controller", 92, -58);
  lay("skid", -96, 80);

  return { cad, body, parts, ties, params, motion: extras.motion, materials, edgeMaterial, deckTop };
}
