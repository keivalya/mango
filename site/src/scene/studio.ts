// A small photographic studio rendered once into an environment map: a large warm softbox
// upper left, a broad dim fill to the right, a narrow strip light behind for the rim, and a
// warm floor bounce. Reflections in the skin's wax and the brass come from here.

import {
  BackSide,
  Color,
  Mesh,
  MeshBasicMaterial,
  PlaneGeometry,
  PMREMGenerator,
  Scene,
  SphereGeometry,
  type Texture,
  type WebGLRenderer,
} from "three";

function panel(w: number, h: number, colour: string, power: number, x: number, y: number, z: number): Mesh {
  const m = new Mesh(new PlaneGeometry(w, h), new MeshBasicMaterial({ color: new Color(colour).multiplyScalar(power) }));
  m.position.set(x, y, z);
  m.lookAt(0, 0, 0);
  return m;
}

export function studioEnvironment(renderer: WebGLRenderer): Texture {
  const scene = new Scene();
  const room = new Mesh(new SphereGeometry(20, 32, 16), new MeshBasicMaterial({ color: new Color("#8a6a4a").multiplyScalar(0.55), side: BackSide }));
  scene.add(room);
  scene.add(panel(9, 7, "#fff1dc", 9, -8, 7, 7)); // key softbox
  scene.add(panel(10, 6, "#ffe2b8", 1.4, 9, 1, 6)); // fill
  scene.add(panel(1.6, 9, "#fff6ea", 6, 6, 3, -9)); // rim strip
  scene.add(panel(26, 26, "#ffc66b", 0.35, 0, -9, 0)); // warm floor bounce
  scene.add(panel(14, 3, "#ffffff", 2.2, 0, 12, 0)); // overhead
  const pmrem = new PMREMGenerator(renderer);
  const texture = pmrem.fromScene(scene, 0.035).texture;
  pmrem.dispose();
  scene.traverse((o) => {
    if (o instanceof Mesh) { o.geometry.dispose(); (o.material as MeshBasicMaterial).dispose(); }
  });
  return texture;
}
