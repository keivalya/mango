// Start-up. The header, headline and first frame need none of this. It adds the scroll story,
// the live scene, and the still sequence used when the live scene is not a good idea.

import { MOMENTS, overlaysAt, type MomentName } from "./story";
import type { Label, Readout, Stage } from "./scene/stage";

const root = document.documentElement;
root.classList.add("js");
const story = document.querySelector<HTMLElement>(".story")!;
const stage = document.querySelector<HTMLElement>(".stage")!;
const canvas = document.querySelector<HTMLCanvasElement>(".scene")!;
const stills = document.querySelector<HTMLElement>(".stills")!;
const labels = new Map([...document.querySelectorAll<HTMLElement>(".label")].map((el) => [el.dataset.id!, el]));
const requestText = document.querySelector<HTMLElement>(".request-text")!;
const fullRequest = requestText.dataset.text ?? "";
const corner = document.querySelector<HTMLElement>(".readout-corner")!;
const timeText = document.querySelector<HTMLElement>(".readout-time .time")!;

const params = new URLSearchParams(location.search);
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const nav = navigator as Navigator & { connection?: { saveData?: boolean }; deviceMemory?: number };
const lowPower = (nav.hardwareConcurrency ?? 8) <= 2 || (nav.deviceMemory ?? 8) <= 2;
const base = import.meta.env.BASE_URL;

// --- Scroll progress through the story. ---------------------------------------------------------
let progress = 0;
function measure(): number {
  const r = story.getBoundingClientRect();
  const span = r.height - window.innerHeight;
  return span > 0 ? Math.min(1, Math.max(0, -r.top / span)) : 0;
}

// --- Overlays. -----------------------------------------------------------------------------------
const fmt = (v: number) => (Math.abs(v) < 0.005 ? 0 : v).toFixed(2).replace("-", "−");
function setReadout(r: Readout) {
  if (r.corner) {
    const c = r.corner;
    corner.innerHTML = `<b>Corner ${c.index}</b> · Fine marker at (${fmt(c.x)}, ${fmt(c.y)}) mm · ${c.error.toFixed(2)} mm from the requested path`;
  } else corner.innerHTML = `<b>Start</b> · Fine marker at (0.00, 0.00) mm`;
  timeText.textContent = `${r.time.toFixed(2)} s / 8.00 s`;
  stage.style.setProperty("--t", (r.time / 8).toFixed(4));
  // Opening the robot by hand lets the headline step back.
  stage.style.setProperty("--opened", (r.opened ?? 0).toFixed(3));
}

let lastTyped = -1;
function setOverlays(p: number) {
  const o = overlaysAt(p);
  stage.style.setProperty("--headline", o.headline.toFixed(3));
  stage.style.setProperty("--headline-y", (-(1 - o.headline) * 18).toFixed(1));
  stage.style.setProperty("--request", o.request.toFixed(3));
  stage.style.setProperty("--motion", o.motion.toFixed(3));
  stage.style.setProperty("--outputs", o.outputs.toFixed(3));
  stage.style.setProperty("--ready", o.typed >= 1 ? "1" : "0");
  const typed = Math.round(o.typed * fullRequest.length);
  if (typed !== lastTyped) {
    requestText.textContent = fullRequest.slice(0, typed);
    lastTyped = typed;
  }
  for (const [id, el] of labels) {
    const group = el.dataset.group as "dimensions" | "parts" | "outputs";
    el.style.opacity = o[group].toFixed(3);
    const leader = leaders.get(id);
    if (leader) leader.group.style.opacity = o[group].toFixed(3);
  }
}

// Part labels hang off a short leader on the outer side of their anchor.
const SVG = "http://www.w3.org/2000/svg";
const leaderLayer = document.querySelector<SVGSVGElement>(".leaders")!;
const leaders = new Map<string, { line: SVGPolylineElement; dot: SVGCircleElement; group: SVGGElement }>();
for (const [id, el] of labels) {
  if (!el.classList.contains("part")) continue;
  const group = document.createElementNS(SVG, "g");
  group.dataset.id = id;
  const line = document.createElementNS(SVG, "polyline");
  const dot = document.createElementNS(SVG, "circle");
  dot.setAttribute("r", "2.5");
  group.append(line, dot);
  leaderLayer.append(group);
  leaders.set(id, { line, dot, group });
}

// Label widths, measured once fonts are in and on resize, so placing them never forces layout.
const widths = new Map<string, number>();
const measureLabels = () => { for (const [id, el] of labels) widths.set(id, el.offsetWidth); };
document.fonts.ready.then(measureLabels);
window.addEventListener("resize", measureLabels);

function placeLabels(list: Label[]) {
  const w = stage.clientWidth, mid = w / 2, margin = 12;
  for (const l of list) {
    const el = labels.get(l.id);
    if (!el) continue;
    const leader = leaders.get(l.id);
    if (!leader) {
      // Dimension labels: centred under their line, kept inside the frame.
      const lw = widths.get(l.id) ?? 120;
      const x = l.id === "wheel"
        ? Math.min(w - margin - lw - 12, l.x) // set beside its line
        : Math.min(w - margin - lw / 2, Math.max(margin + lw / 2, l.x));
      el.style.setProperty("--x", x.toFixed(1));
      el.style.setProperty("--y", l.y.toFixed(1));
      continue;
    }
    let side = l.x < mid ? -1 : 1;
    const need = (widths.get(l.id) ?? 160) + 54;
    // Keep the label on screen: flip it, or shorten the run, near the edges.
    if (side < 0 && l.x - need < margin && l.x + need < w - margin) side = 1;
    if (side > 0 && l.x + need > w - margin && l.x - need > margin) side = -1;
    const ex = l.x + side * 22, ey = l.y - 22, tx = ex + side * 26;
    leader.line.setAttribute("points", `${l.x.toFixed(1)},${l.y.toFixed(1)} ${ex.toFixed(1)},${ey.toFixed(1)} ${tx.toFixed(1)},${ey.toFixed(1)}`);
    leader.dot.setAttribute("cx", l.x.toFixed(1));
    leader.dot.setAttribute("cy", l.y.toFixed(1));
    // If neither side has room, slide the text inward rather than crop it.
    const lw = widths.get(l.id) ?? 160;
    let lx = tx + side * 6;
    if (side < 0) lx = Math.max(lx, margin + lw);
    else lx = Math.min(lx, w - margin - lw);
    el.style.setProperty("--x", lx.toFixed(1));
    el.style.setProperty("--y", ey.toFixed(1));
    el.style.setProperty("--side", String(side));
  }
}

// --- Live scene. -----------------------------------------------------------------------------------
let live: Stage | null = null;

function webgl(): boolean {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

async function startLive() {
  const loaderTimer = window.setTimeout(() => root.classList.add("loading"), 700);
  try {
    const { createStage } = await import("./scene/stage");
    live = await createStage({
      canvas,
      url: `${base}doodle.glb`,
      reducedMotion,
      onProgress: (f) => stage.style.setProperty("--progress", f.toFixed(3)),
      onFirstFrame: () => {
        window.clearTimeout(loaderTimer);
        requestAnimationFrame(() => {
          root.classList.add("live");
          root.classList.remove("loading");
        });
      },
      onFrame: (list, readout) => {
        placeLabels(list);
        setReadout(readout);
      },
    });
    live.setProgress(progress);
    if (params.has("capture")) Object.assign(window, { __mango: { stage: live, MOMENTS } });
  } catch (error) {
    window.clearTimeout(loaderTimer);
    root.classList.remove("loading");
    console.warn("Mango: showing still images.", error);
    startStill();
  }
}

// --- Still sequence: the same moments, pre-rendered from the live scene. ----------------------------
type StillData = Record<"wide" | "tall", Record<MomentName, { labels: Label[] }>> & { readout: Record<MomentName, Readout> };
let still: { data: StillData; layout: "wide" | "tall"; images: Map<MomentName, HTMLImageElement> } | null = null;
const names = Object.keys(MOMENTS) as MomentName[];

async function startStill() {
  root.classList.add("static");
  const data = (await (await fetch(`${base}stills/stills.json`)).json()) as StillData;
  still = { data, layout: layoutNow(), images: new Map() };
  buildStills();
  update();
}

const layoutNow = () => (window.innerWidth / window.innerHeight >= 0.9 ? "wide" : "tall");
function buildStills() {
  if (!still) return;
  stills.replaceChildren();
  still.images.clear();
  for (const name of names) {
    const img = new Image();
    img.decoding = "async";
    img.alt = "";
    img.src = `${base}stills/${still.layout}-${name}.webp`;
    stills.append(img);
    still.images.set(name, img);
  }
}

function nearestMoment(p: number): MomentName {
  let best = names[0];
  for (const n of names) if (Math.abs(MOMENTS[n] - p) < Math.abs(MOMENTS[best] - p)) best = n;
  return best;
}

function showStill(p: number) {
  if (!still) return;
  const name = nearestMoment(p);
  for (const [n, img] of still.images) img.classList.toggle("on", n === name);
  // Labels: from the still's own projection, through the same cover crop as the image.
  const W = still.layout === "wide" ? 2400 : 900, H = still.layout === "wide" ? 1200 : 2100;
  const w = stage.clientWidth, h = stage.clientHeight;
  const k = Math.max(w / W, h / H), ox = (w - W * k) / 2, oy = (h - H * k) / 2;
  placeLabels(still.data[still.layout][name].labels.map((l) => ({ id: l.id, x: ox + l.x * W * k, y: oy + l.y * H * k })));
  setReadout(still.data.readout[name]);
  setOverlays(MOMENTS[name]);
}

// --- One update path for scroll and resize. --------------------------------------------------------
let queued = false;
function update() {
  queued = false;
  progress = measure();
  if (still) showStill(progress);
  else {
    setOverlays(progress);
    live?.setProgress(progress);
  }
}
const queue = () => { if (!queued) { queued = true; requestAnimationFrame(update); } };
window.addEventListener("scroll", queue, { passive: true });
window.addEventListener("resize", () => {
  if (still && layoutNow() !== still.layout) { still.layout = layoutNow(); buildStills(); }
  queue();
});
update();

const useStill = reducedMotion || lowPower || nav.connection?.saveData === true || !webgl() || params.has("static");
const begin = () => (useStill ? startStill() : startLive());
if (document.readyState === "complete") requestAnimationFrame(begin);
else window.addEventListener("load", () => requestAnimationFrame(begin), { once: true });
