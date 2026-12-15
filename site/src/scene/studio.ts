// A small photographic studio for reflections: a warm porcelain room lit by large rectangular
// softboxes, prefiltered once into an environment map.

import {
  BackSide,
  BoxGeometry,
  Color,
  Mesh,
  MeshBasicMaterial,
  PlaneGeometry,
  PMREMGenerator,
  Scene,
  type Texture,
  type WebGLRenderer,
} from "three";

export function studioEnvironment(renderer: WebGLRenderer): Texture {
  const room = new Scene();
  const walls = new Mesh(new BoxGeometry(30, 16, 30), new MeshBasicMaterial({ color: new Color("#a7a49c"), side: BackSide }));
  walls.position.y = 6;
  room.add(walls);
  const floor = new Mesh(new PlaneGeometry(30, 30), new MeshBasicMaterial({ color: new Color("#d8d5cc") }));
  floor.rotation.x = -Math.PI / 2;
  floor.position.y = -1.9;
  room.add(floor);

  const box = (w: number, h: number, power: number, tint: string, x: number, y: number, z: number) => {
    const panel = new Mesh(new PlaneGeometry(w, h), new MeshBasicMaterial({ color: new Color(tint).multiplyScalar(power) }));
    panel.position.set(x, y, z);
    panel.lookAt(0, 0, 0);
    room.add(panel);
  };
  box(7, 4.5, 7, "#fff6ea", 6, 6.5, -7); // key, upper left of the camera
  box(4, 7, 2.2, "#f4f2ee", -9, 3, -3); // fill, right of the camera
  box(10, 1.2, 4, "#fff1dc", 2, 4, 10); // rim strip behind
  box(9, 9, 2.4, "#fbf8f2", 0, 9.5, 0); // overhead
  box(14, 2, 0.8, "#f7f6f2", -4, 0.6, -12); // a low bounce card in front

  const pmrem = new PMREMGenerator(renderer);
  const env = pmrem.fromScene(room, 0.03).texture;
  pmrem.dispose();
  return env;
}
