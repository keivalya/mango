// Page start-up. The headline, the link and the poster need none of this; it only adds the live
// scene, the loader and the backdrop's response to the pointer.


const root = document.documentElement;
const poster = document.querySelector<HTMLImageElement>(".poster")!;
const canvas = document.querySelector<HTMLCanvasElement>(".scene")!;
const loader = document.querySelector<HTMLElement>(".loader")!;
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const saveData = (navigator as Navigator & { connection?: { saveData?: boolean } }).connection?.saveData === true;

// --- Real progress for the loader: the poster, the fonts and the scene's first frame. ----------
const tasks = { poster: false, fonts: false, scene: false };
let loaderShown = false;

function progress() {
  const done = Object.values(tasks).filter(Boolean).length / Object.keys(tasks).length;
  loader.style.setProperty("--progress", String(done));
  // Once something real is on screen, the loader has done its job.
  if (tasks.poster || tasks.scene) finishLoader();
}

function finishLoader() {
  if (!loaderShown) return;
  root.classList.add("loaded");
  window.setTimeout(() => root.classList.remove("loading"), 380);
}

const posterReady = () => { tasks.poster = true; progress(); };
if (poster.complete && poster.naturalWidth > 0) tasks.poster = true;
else if (poster.complete && poster.currentSrc) root.classList.add("no-poster"); // already failed
else {
  poster.addEventListener("load", posterReady, { once: true });
  poster.addEventListener("error", () => root.classList.add("no-poster"), { once: true });
}
document.fonts.ready.then(() => { tasks.fonts = true; progress(); });

// Show the loader only if, after a short moment, there is still nothing in the stage.
window.setTimeout(() => {
  if (tasks.poster || tasks.scene || root.classList.contains("no-poster")) return;
  loaderShown = true;
  root.classList.add("loading");
  progress();
}, 220);

// --- Backdrop parallax, shared by the poster and the live scene. ------------------------------
let frame = 0, px = 0, py = 0;
if (!reducedMotion) {
  window.addEventListener("pointermove", (e) => {
    if (e.pointerType === "touch") return;
    px = (e.clientX / window.innerWidth) * 2 - 1;
    py = (e.clientY / window.innerHeight) * 2 - 1;
    if (!frame) frame = requestAnimationFrame(() => {
      frame = 0;
      root.style.setProperty("--px", px.toFixed(3));
      root.style.setProperty("--py", py.toFixed(3));
    });
  }, { passive: true });
}

// --- Live scene. --------------------------------------------------------------------------------
function webglAvailable(): boolean {
  try {
    const probe = document.createElement("canvas");
    return !!(probe.getContext("webgl2") || probe.getContext("webgl"));
  } catch {
    return false;
  }
}

async function startScene() {
  if (saveData || !webglAvailable() || new URLSearchParams(location.search).has("static")) {
    root.classList.add("no-webgl");
    return;
  }
  try {
    const { createStage } = await import("./scene/stage");
    const stage = createStage({
      canvas,
      reducedMotion,
      onFirstFrame: () => {
        tasks.scene = true;
        progress();
        requestAnimationFrame(() => root.classList.add("live"));
      },
      onLight: (lit) => root.style.setProperty("--lit", lit.toFixed(3)),
    });
    if (new URLSearchParams(location.search).has("capture")) {
      (window as unknown as { __mango: unknown }).__mango = stage;
    }
  } catch (error) {
    console.warn("Mango: showing the still image.", error);
    root.classList.add("no-webgl");
  }
}

// Let the page paint first, then build the scene.
if (document.readyState === "complete") requestAnimationFrame(() => startScene());
else window.addEventListener("load", () => requestAnimationFrame(() => startScene()), { once: true });
