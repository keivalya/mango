// The live scene: builds the mango, lights it, and turns pointer, drag and tap input into
// damped motion. It renders only while something is moving.

import {
  BackSide,
  CanvasTexture,
  CatmullRomCurve3,
  Color,
  DirectionalLight,
  DoubleSide,
  Group,
  HemisphereLight,
  MathUtils,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  NeutralToneMapping,
  PerspectiveCamera,
  PlaneGeometry,
  PointLight,
  Quaternion,
  Raycaster,
  Scene,
  SRGBColorSpace,
  TubeGeometry,
  Vector2,
  Vector3,
  WebGLRenderer,
} from "three";
import { panelGeometry, seamFrame, seamWalls, shellGeometry } from "./geometry";
import { leafGeometry, leafMaterials } from "./leaf";
import { mechanism } from "./mechanism";
import { stemBase } from "./shape";
import { skinMaterial, type SkinUniforms } from "./skin";
import { studioEnvironment } from "./studio";

const { damp, clamp, degToRad } = MathUtils;

export type StageOptions = {
  canvas: HTMLCanvasElement;
  reducedMotion: boolean;
  onFirstFrame: () => void;
  onLight: (lit: number, px: number, py: number) => void;
};

export type Stage = { poster: (size: number) => string; dispose: () => void };

/** The camera and composition both the live scene and the poster use. */
const FRAME = { fov: 15, radius: 2.42, target: new Vector3(0.14, 0.22, 0), tiltZ: -0.4, turnY: 0.2, tiltX: 0.05 };

export function createStage(opts: StageOptions): Stage {
  const { canvas, reducedMotion } = opts;
  const renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "high-performance" });
  renderer.outputColorSpace = SRGBColorSpace;
  renderer.toneMapping = NeutralToneMapping;
  renderer.toneMappingExposure = 1.0;
  renderer.setClearColor(0x000000, 0);
  const maxDpr = Math.min(window.devicePixelRatio || 1, 2);
  let dpr = maxDpr;
  renderer.setPixelRatio(dpr);

  const scene = new Scene();
  scene.environment = studioEnvironment(renderer);
  scene.environmentIntensity = 0.7;

  const camera = new PerspectiveCamera(FRAME.fov, 1, 1, 60);
  const distance = FRAME.radius / Math.sin(degToRad(FRAME.fov / 2));
  camera.position.set(0, distance * 0.12, distance).add(FRAME.target);
  camera.lookAt(FRAME.target);

  // Light: a large warm key from the upper left, a restrained cool-warm rim from behind right.
  const key = new DirectionalLight(new Color("#fff0d6"), 3.1);
  key.position.set(-4, 5, 4.5);
  const rim = new DirectionalLight(new Color("#ffe9c7"), 1.0);
  rim.position.set(4.5, 2.5, -4);
  const fill = new HemisphereLight(new Color("#fff4e2"), new Color("#f4a64a"), 0.35);
  scene.add(key, rim, fill);

  // --- The fruit -----------------------------------------------------------------------------
  const uniforms: SkinUniforms = { uReveal: { value: 0 }, uSeam: { value: 0 }, uBump: { value: 0.0009 }, uSun: { value: new Vector3() } };
  const shellMat = skinMaterial("shell", uniforms);
  const panelMat = skinMaterial("panel", uniforms);
  const flesh = new MeshStandardMaterial({ color: new Color("#f3a019"), roughness: 0.55, emissive: new Color("#5a2a00"), emissiveIntensity: 0.15 });
  const cavity = new MeshStandardMaterial({ color: new Color("#7a3c0b"), roughness: 0.85, side: BackSide });

  const root = new Group(); // pointer and drag rotation
  const pose = new Group(); // the fixed composition
  pose.rotation.set(FRAME.tiltX, FRAME.turnY, FRAME.tiltZ, "YXZ");
  root.add(pose);
  // The blush sits where the sun would have reached: the upper-left of the cheek we see.
  pose.updateMatrixWorld();
  uniforms.uSun.value.set(-0.5, 0.6, 0.65).normalize().applyQuaternion(pose.quaternion.clone().invert());
  scene.add(root);

  const shellGeo = shellGeometry(220, 150);
  const shell = new Mesh(shellGeo, shellMat);
  const inside = new Mesh(shellGeo, cavity);
  inside.visible = false;
  pose.add(shell, inside);

  const rimWall = new Mesh(seamWalls(), flesh);
  rimWall.material = flesh;
  rimWall.visible = false;
  pose.add(rimWall);

  // The panel turns about the dorsal edge of the lens and lifts a little along the normal.
  const frame = seamFrame();
  const hinge = new Group();
  hinge.position.copy(frame.hingeA);
  const panel = new Mesh(panelGeometry(), [panelMat, flesh]);
  panel.position.copy(frame.hingeA).negate();
  hinge.add(panel);
  pose.add(hinge);
  const hingeAxis = frame.hingeB.clone().sub(frame.hingeA).normalize();
  // Pick the turning direction that lifts the free edge outward.
  const probe = frame.origin.clone().addScaledVector(frame.across, 0.1).sub(frame.hingeA);
  const lifted = probe.clone().applyAxisAngle(hingeAxis, 0.2).sub(probe);
  const openSign = lifted.dot(frame.normal) > 0 ? 1 : -1;
  const panelTurn = new Quaternion();

  const mech = mechanism();
  const basis = new Matrix4().makeBasis(frame.across, frame.along, frame.normal);
  mech.group.quaternion.setFromRotationMatrix(basis);
  mech.group.position.copy(frame.origin).addScaledVector(frame.normal, -0.055);
  mech.group.scale.setScalar(1.3);
  mech.group.visible = false;
  pose.add(mech.group);
  // A soft light that reaches into the opening as it widens, so the metal reads.
  const peek = new PointLight(new Color("#fff3df"), 0, 1.4, 1.6);
  peek.position.copy(frame.origin).addScaledVector(frame.normal, 0.45).addScaledVector(frame.across, -0.15);
  pose.add(peek);

  // Stem and leaves, pivoting together so they can lag behind the fruit.
  const top = stemBase(new Vector3());
  const crown = new Group();
  crown.position.copy(top);
  pose.add(crown);
  const stemMat = new MeshStandardMaterial({ color: new Color("#5a4a26"), roughness: 0.7 });
  const stem = new Mesh(
    new TubeGeometry(new CatmullRomCurve3([new Vector3(0, -0.03, 0), new Vector3(0.01, 0.06, 0), new Vector3(0.05, 0.13, 0.01)]), 10, 0.024, 10, false),
    stemMat,
  );
  crown.add(stem);
  const leafPivot = new Group();
  leafPivot.position.set(0.05, 0.13, 0.01);
  crown.add(leafPivot);
  const leafMats = leafMaterials();
  const leafA = new Mesh(leafGeometry({ length: 1.6, width: 0.27, sag: 0.1, fold: 0.12, twist: 0.32, seed: 1.3 }), leafMats);
  leafA.rotation.set(-0.55, 0.2, 0.62);
  const leafB = new Mesh(leafGeometry({ length: 1.22, width: 0.23, sag: 0.14, fold: 0.14, twist: -0.3, seed: 4.1 }), leafMats);
  leafB.rotation.set(-0.35, 0.55, 2.25);
  leafPivot.add(leafA, leafB);

  // Contact shadow on the surface beneath, softer and lighter as the fruit rises.
  const shadowTex = (() => {
    const c = document.createElement("canvas");
    c.width = c.height = 256;
    const g = c.getContext("2d")!;
    const layer = (r: number, a: number) => {
      const grad = g.createRadialGradient(128, 128, 0, 128, 128, r);
      grad.addColorStop(0, `rgba(92, 46, 8, ${a})`);
      grad.addColorStop(1, "rgba(92, 46, 8, 0)");
      g.fillStyle = grad;
      g.fillRect(0, 0, 256, 256);
    };
    layer(128, 0.26);
    layer(80, 0.22);
    layer(44, 0.16);
    const t = new CanvasTexture(c);
    t.colorSpace = SRGBColorSpace;
    return t;
  })();
  const shadow = new Mesh(
    new PlaneGeometry(2.9, 2.9),
    new MeshBasicMaterial({ map: shadowTex, transparent: true, depthWrite: false, toneMapped: false }),
  );
  shadow.rotation.x = -Math.PI / 2;
  shadow.position.set(0.1, -1.7, 0.1);
  shadow.scale.set(1.1, 0.5, 1);
  shadow.renderOrder = -1;
  scene.add(shadow);

  // A low-resolution copy of the shell for pointer tests.
  const proxy = new Mesh(shellGeometry(40, 28), new MeshBasicMaterial({ side: DoubleSide }));
  proxy.visible = false;
  pose.add(proxy);

  // --- Motion --------------------------------------------------------------------------------
  const s = {
    aimX: 0, aimY: 0, // pointer, −1..1
    rotX: 0, rotY: 0,
    dragX: 0, dragY: 0, dragVX: 0, dragVY: 0, dragging: false, released: 0,
    leafX: 0, leafY: 0, leafVX: 0, leafVY: 0,
    hover: 0, hoverTarget: 0,
    reveal: 0, revealTarget: 0, pinned: false,
    seam: 0,
    intro: reducedMotion ? 1 : 0,
    time: 0,
  };
  let dwell = 0, leave = 0;

  const ray = new Raycaster();
  const ndc = new Vector2();
  let pointerInCanvas = false;

  function overFruit(clientX: number, clientY: number): boolean {
    const r = canvas.getBoundingClientRect();
    if (clientX < r.left || clientX > r.right || clientY < r.top || clientY > r.bottom) return false;
    ndc.set(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, camera);
    return ray.intersectObject(proxy, false).length > 0;
  }

  function setReveal(open: boolean) {
    s.revealTarget = open ? 1 : 0;
    invalidate();
  }

  const onMove = (e: PointerEvent) => {
    if (e.pointerType === "touch") return;
    s.aimX = clamp((e.clientX / window.innerWidth) * 2 - 1, -1, 1);
    s.aimY = clamp((e.clientY / window.innerHeight) * 2 - 1, -1, 1);
    const over = overFruit(e.clientX, e.clientY);
    if (over !== pointerInCanvas) {
      pointerInCanvas = over;
      s.hoverTarget = over ? 1 : 0;
      window.clearTimeout(dwell);
      window.clearTimeout(leave);
      if (over) dwell = window.setTimeout(() => setReveal(true), 420);
      else if (!s.pinned) leave = window.setTimeout(() => setReveal(false), 260);
    }
    invalidate();
  };
  window.addEventListener("pointermove", onMove, { passive: true });

  let down: { x: number; y: number; t: number; id: number; type: string } | null = null;
  let lastX = 0, lastY = 0, lastT = 0;
  canvas.addEventListener("pointerdown", (e) => {
    down = { x: e.clientX, y: e.clientY, t: performance.now(), id: e.pointerId, type: e.pointerType };
    lastX = e.clientX; lastY = e.clientY; lastT = down.t;
    if (e.pointerType !== "touch") canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!down || e.pointerId !== down.id) return;
    const dx = e.clientX - down.x, dy = e.clientY - down.y;
    if (!s.dragging && Math.hypot(dx, dy) > 6) {
      s.dragging = true;
      canvas.classList.add("dragging");
    }
    if (!s.dragging) return;
    const now = performance.now(), dt = Math.max(1, now - lastT) / 1000;
    const mx = (e.clientX - lastX) / canvas.clientWidth, my = e.pointerType === "touch" ? 0 : (e.clientY - lastY) / canvas.clientHeight;
    // Bounded inspection with a soft resistance near the limits.
    const limitY = 0.75, limitX = 0.3;
    s.dragY += mx * 3.2 * (1 - (Math.abs(s.dragY) / limitY) ** 2 * 0.85);
    s.dragX += my * 1.8 * (1 - (Math.abs(s.dragX) / limitX) ** 2 * 0.85);
    s.dragY = clamp(s.dragY, -limitY, limitY);
    s.dragX = clamp(s.dragX, -limitX, limitX);
    s.dragVY = (mx * 3.2) / dt;
    s.dragVX = (my * 1.8) / dt;
    lastX = e.clientX; lastY = e.clientY; lastT = now;
    invalidate();
  });
  const end = (e: PointerEvent) => {
    if (!down || e.pointerId !== down.id) return;
    const tap = !s.dragging && performance.now() - down.t < 500;
    if (s.dragging) { s.released = performance.now(); canvas.classList.remove("dragging"); }
    s.dragging = false;
    if (tap && e.type === "pointerup" && overFruit(e.clientX, e.clientY)) {
      // A deliberate tap or click opens the seam and keeps it open; a second one closes it.
      window.clearTimeout(dwell);
      const open = s.revealTarget === 0;
      s.pinned = open;
      setReveal(open);
    }
    down = null;
    invalidate();
  };
  canvas.addEventListener("pointerup", end);
  canvas.addEventListener("pointercancel", end);

  // --- Loop ----------------------------------------------------------------------------------
  let running = false, frame0 = true, last = 0;
  let slowFrames = 0, sampled = 0;
  let visible = !document.hidden;

  function settled(): boolean {
    const e = 1e-3;
    return (
      !s.dragging &&
      s.intro >= 1 &&
      Math.abs(s.rotX - (s.aimY * degToRad(6) + s.dragX)) < e &&
      Math.abs(s.rotY - (s.aimX * degToRad(10) + s.dragY)) < e &&
      Math.abs(s.dragX) < e && Math.abs(s.dragY) < e &&
      Math.abs(s.leafVX) < e && Math.abs(s.leafVY) < e &&
      Math.abs(s.hover - s.hoverTarget) < e &&
      Math.abs(s.reveal - s.revealTarget) < e &&
      s.reveal < e // the mechanism idles while open
    );
  }

  function invalidate() {
    if (running || !visible) return;
    running = true;
    last = performance.now();
    requestAnimationFrame(tick);
  }

  function step(dt: number) {
    s.time += dt;
    if (s.intro < 1) s.intro = Math.min(1, s.intro + dt / 0.8);

    // Drag: carry the release velocity, then ease home.
    if (!s.dragging) {
      const coasting = performance.now() - s.released < 260;
      if (coasting) {
        s.dragY = clamp(s.dragY + s.dragVY * dt, -0.75, 0.75);
        s.dragX = clamp(s.dragX + s.dragVX * dt, -0.3, 0.3);
        s.dragVY *= Math.exp(-dt * 7);
        s.dragVX *= Math.exp(-dt * 7);
      } else {
        s.dragY = damp(s.dragY, 0, 3.2, dt);
        s.dragX = damp(s.dragX, 0, 3.2, dt);
      }
    }

    const targetX = s.aimY * degToRad(6) + s.dragX;
    const targetY = s.aimX * degToRad(10) + s.dragY;
    const prevX = s.rotX, prevY = s.rotY;
    s.rotX = damp(s.rotX, targetX, s.dragging ? 18 : 4.5, dt);
    s.rotY = damp(s.rotY, targetY, s.dragging ? 18 : 4.5, dt);
    const velX = (s.rotX - prevX) / dt, velY = (s.rotY - prevY) / dt;

    // Leaves: a lightly damped spring driven by the fruit's angular velocity, so they trail it.
    const sub = 4, h = dt / sub;
    for (let i = 0; i < sub; i++) {
      s.leafVX += (-70 * s.leafX - 7 * s.leafVX - velX * 3.2) * h;
      s.leafVY += (-70 * s.leafY - 7 * s.leafVY - velY * 3.2) * h;
      s.leafX += s.leafVX * h;
      s.leafY += s.leafVY * h;
    }

    s.hover = damp(s.hover, s.hoverTarget, 6, dt);
    s.reveal = damp(s.reveal, s.revealTarget, s.revealTarget > s.reveal ? 4.2 : 5.5, dt);
    if (Math.abs(s.reveal - s.revealTarget) < 1e-4) s.reveal = s.revealTarget;
    s.seam = damp(s.seam, Math.max(s.hoverTarget * 0.6, s.revealTarget), 7, dt);
  }

  function apply() {
    // Intro: a short float that settles.
    const t = s.intro;
    const float = reducedMotion ? 0 : (1 - t) ** 3 * 0.16 * Math.cos(t * Math.PI * 1.2);
    root.rotation.set(s.rotX, s.rotY, 0);
    root.position.set(s.aimX * 0.035, -s.aimY * 0.025 + float, 0);
    shadow.position.x = 0.1 + s.aimX * 0.015;
    const lift = float * 2.2;
    shadow.scale.set(1.1 * (1 - lift * 0.6), 0.5 * (1 - lift * 0.6), 1);
    (shadow.material as MeshBasicMaterial).opacity = clamp(1 - lift * 1.6, 0.3, 1);
    leafPivot.rotation.set(s.leafX * 0.6, s.leafY * 0.8, s.leafY * 0.3);

    // Light warms and lifts a touch while the pointer rests on the fruit.
    key.intensity = 3.1 + 0.5 * s.hover;
    key.color.setRGB(1, 0.94 - 0.03 * s.hover, 0.84 - 0.06 * s.hover);
    rim.intensity = 1.0 + 0.4 * s.hover;

    // The seam: a crease first, then the panel swings out and the inside appears.
    const r = s.reveal;
    uniforms.uReveal.value = r;
    uniforms.uSeam.value = s.seam;
    const open = r > 0.002;
    panel.visible = open;
    rimWall.visible = open;
    inside.visible = open;
    mech.group.visible = open;
    const ease = r * r * (3 - 2 * r);
    panelTurn.setFromAxisAngle(hingeAxis, openSign * 1.35 * ease);
    hinge.quaternion.copy(panelTurn);
    hinge.position.copy(frame.hingeA).addScaledVector(frame.normal, 0.05 * ease);
    mech.update(ease, s.time);
  peek.intensity = 1.6 * ease;

    opts.onLight(s.hover, s.aimX + s.dragY, s.aimY);
  }

  function resize() {
    const w = canvas.clientWidth, hgt = canvas.clientHeight;
    if (!w || !hgt) return;
    renderer.setPixelRatio(dpr);
    renderer.setSize(w, hgt, false);
    camera.aspect = w / hgt;
    camera.updateProjectionMatrix();
  }

  function tick(now: number) {
    if (!visible) { running = false; return; }
    const dt = Math.min(0.05, Math.max(0.001, (now - last) / 1000));
    last = now;
    step(dt);
    apply();
    renderer.render(scene, camera);
    if (frame0) { frame0 = false; opts.onFirstFrame(); }

    // Quality: if frames run long while moving, render fewer pixels.
    sampled++;
    if (dt > 1 / 40) slowFrames++;
    if (sampled >= 90) {
      if (slowFrames > 30 && dpr > 1) { dpr = Math.max(1, dpr - 0.35); resize(); }
      sampled = 0; slowFrames = 0;
    }

    if (settled() && !s.dragging) { running = false; return; }
    requestAnimationFrame(tick);
  }

  const observer = new ResizeObserver(() => { resize(); invalidate(); });
  observer.observe(canvas);
  document.addEventListener("visibilitychange", () => {
    visible = !document.hidden;
    if (visible) invalidate();
  });

  // Compile shaders before the first visible frame so the crossfade never stutters.
  // The opened parts are hidden at rest; show them for the compile so the first reveal is smooth.
  resize();
  const hidden = [panel, rimWall, inside, mech.group];
  for (const o of hidden) o.visible = true;
  renderer.compile(scene, camera);
  for (const o of hidden) o.visible = false;
  invalidate();

  /** Render the resting composition at a fixed square size and return it as WebP. */
  function poster(size: number): string {
    const saved = { ...s };
    Object.assign(s, { aimX: 0, aimY: 0, rotX: 0, rotY: 0, dragX: 0, dragY: 0, leafX: 0, leafY: 0, hover: 0, reveal: 0, seam: 0, intro: 1 });
    apply();
    renderer.setPixelRatio(1);
    renderer.setSize(size, size, false);
    camera.aspect = 1;
    camera.updateProjectionMatrix();
    renderer.render(scene, camera);
    const url = canvas.toDataURL("image/webp", 0.88);
    Object.assign(s, saved);
    resize();
    invalidate();
    return url;
  }

  return {
    poster,
    dispose() {
      observer.disconnect();
      window.removeEventListener("pointermove", onMove);
      renderer.dispose();
    },
  };
}
