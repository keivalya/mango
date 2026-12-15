// Checks the built site in Chrome: layout at each width, the single link, the scroll story in both
// directions, inspection by pointer, touch and keyboard, every fallback, and the performance
// budgets. Build, run `npm run preview`, then `npm run verify -- [url] [screenshot dir]`.
// HEADED=1 measures frame pacing on the real display; headless Chrome paces frames unevenly.
import { chromium } from "playwright-core";
import fs from "node:fs";

const url = process.argv[2] ?? "http://localhost:4173/mango/";
const shots = process.argv[3];
const browser = await chromium.launch({
  channel: "chrome",
  headless: !process.env.HEADED,
  args: ["--use-angle=metal", "--ignore-gpu-blocklist", "--enable-gpu"],
});
let failures = 0;
const check = (ok, label, detail = "") => {
  if (!ok) failures++;
  console.log(`${ok ? "ok  " : "FAIL"} ${label}${detail ? `  (${detail})` : ""}`);
};
const ready = (page, cls = "live") =>
  page.waitForFunction((c) => document.documentElement.classList.contains(c), cls, { timeout: 45000 }).then(() => true, () => false);
const scrollTo = (page, p) =>
  page.evaluate((p) => {
    const s = document.querySelector(".story");
    window.scrollTo(0, s.offsetTop + (s.offsetHeight - innerHeight) * p);
  }, p);
const MOMENTS = { robot: 0, request: 0.22, geometry: 0.34, parts: 0.56, motion: 0.7565, outputs: 1 };

async function open(options = {}, query = "", setup) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, ...options });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await page.addInitScript(countDraws);
  await page.addInitScript(() => {
    window.__vitals = { lcp: 0, cls: 0 };
    new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__vitals.lcp = e.startTime; }).observe({ type: "largest-contentful-paint", buffered: true });
    new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__vitals.cls += e.value; }).observe({ type: "layout-shift", buffered: true });
  });
  if (setup) await setup(page, context);
  await page.goto(url + query, { waitUntil: "load" });
  return { page, context, errors };
}
// Count draw calls, so a test can wait until the scene has truly come to rest.
function countDraws() {
  const getContext = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (...args) {
    const gl = getContext.apply(this, args);
    if (gl && String(args[0]).startsWith("webgl") && !gl.__counted) {
      gl.__counted = true;
      const draw = gl.drawElements.bind(gl);
      gl.drawElements = (...a) => { window.__draws = (window.__draws ?? 0) + 1; return draw(...a); };
    }
    return gl;
  };
}
// At rest: no WebGL draws and no finite CSS transitions for two windows in a row (a stalled
// compositor can make a single window look quiet while the scene is still moving).
async function rest(page, timeout = 15000) {
  const end = Date.now() + timeout;
  let quiet = 0;
  while (Date.now() < end) {
    const a = await page.evaluate(() => window.__draws ?? 0);
    await page.waitForTimeout(400);
    const settled = await page.evaluate((a) => (window.__draws ?? 0) === a && !document.getAnimations().some((x) => x.playState === "running" && x.effect?.getComputedTiming().iterations !== Infinity), a);
    quiet = settled ? quiet + 1 : 0;
    if (quiet >= 2) return true;
  }
  return false;
}
// A WebGL canvas reads back empty between frames, so compare what is actually on screen. Two
// frames count as the same when under 0.05% of pixels differ visibly at quarter size.
const canvasHash = async (page) => (await page.locator(".scene").screenshot()).toString("base64");
const same = (page, a, b) => page.evaluate(async ([a, b]) => {
  const pixels = async (s) => {
    const bmp = await createImageBitmap(await (await fetch(`data:image/png;base64,${s}`)).blob());
    // Compare at quarter size: the quality governor may re-render at a lower pixel ratio, which
    // changes antialiasing but not the composition.
    const w = Math.ceil(bmp.width / 4), h = Math.ceil(bmp.height / 4);
    const c = new OffscreenCanvas(w, h), g = c.getContext("2d");
    g.imageSmoothingQuality = "high";
    g.drawImage(bmp, 0, 0, w, h);
    return g.getImageData(0, 0, w, h).data;
  };
  const [x, y] = await Promise.all([pixels(a), pixels(b)]);
  if (x.length !== y.length) return false;
  let off = 0;
  for (let i = 0; i < x.length; i += 4) if (Math.abs(x[i] - y[i]) + Math.abs(x[i + 1] - y[i + 1]) + Math.abs(x[i + 2] - y[i + 2]) > 60) off++;
  window.__lastOff = off / (x.length / 4);
  return off / (x.length / 4) < 0.0005;
}, [a, b]);
const lastOff = async (page) => `${(100 * (await page.evaluate(() => window.__lastOff))).toFixed(3)}% of pixels differ`;

// --- Layout at each width, and the story at each moment -----------------------------------------
for (const [width, height] of [[320, 640], [390, 844], [768, 1024], [1024, 768], [1440, 900], [1920, 1080]]) {
  const { page, context, errors } = await open({ viewport: { width, height } });
  const live = await ready(page);
  await page.waitForTimeout(600);
  const first = await page.evaluate(() => {
    const box = (s) => document.querySelector(s).getBoundingClientRect();
    const h1 = document.querySelector("h1");
    return {
      overflowX: document.documentElement.scrollWidth > innerWidth,
      clipped: ["header .brand", "header .github", "h1"].filter((s) => { const r = box(s); return r.left < 0 || r.right > innerWidth; }),
      links: [...document.querySelectorAll("a[href^='http']")].map((a) => a.href),
      text: h1.textContent.trim(),
      size: parseFloat(getComputedStyle(h1).fontSize),
      button: box(".github").height,
    };
  });
  check(live && !first.overflowX && !first.clipped.length && first.text === "From idea to robot." && first.size >= 42 && first.size <= 104 && errors.length === 0,
    `${width}×${height} first frame`, `h1 ${first.size}px, button ${first.button}px${first.clipped.length ? `, clipped ${first.clipped}` : ""}${errors.length ? `, ${errors}` : ""}`);
  check(first.links.length === 1 && first.links[0] === "https://github.com/keivalya/mango", `${width} single outbound link`, first.links.join(", "));
  if (shots) await page.screenshot({ path: `${shots}/v-${width}-robot.png` });
  const seen = {};
  for (const [name, p] of Object.entries(MOMENTS).slice(1)) {
    await scrollTo(page, p);
    await page.waitForTimeout(500);
    seen[name] = await page.evaluate(() => ({
      request: getComputedStyle(document.querySelector(".request")).opacity,
      corner: document.querySelector(".readout-corner").textContent,
      outputs: getComputedStyle(document.querySelector(".outputs")).opacity,
      overflowX: document.documentElement.scrollWidth > innerWidth,
    }));
    if (shots) await page.screenshot({ path: `${shots}/v-${width}-${name}.png` });
  }
  check(seen.request.request === "1" && seen.motion.corner.includes("Corner 3") && seen.motion.corner.includes("0.08 mm") && seen.outputs.outputs === "1" && !Object.values(seen).some((s) => s.overflowX),
    `${width} story moments`, seen.motion.corner);
  await scrollTo(page, 0);
  await page.waitForTimeout(500);
  const back = await page.evaluate(() => getComputedStyle(document.querySelector("h1")).opacity);
  check(back === "1" && errors.length === 0, `${width} scrolls back to the first frame`, errors.join(" | "));
  await context.close();
}

// --- Performance and inspection at desktop ------------------------------------------------------
{
  const { page, context, errors } = await open();
  await ready(page);
  await page.waitForTimeout(1500);

  // Frame pacing while scrolling through the story.
  const fps = await (async () => {
    await page.evaluate(() => { window.__f = []; const f = (t) => { window.__f.push(t); if (window.__f.length < 240) requestAnimationFrame(f); }; requestAnimationFrame(f); });
    for (let i = 0; i < 40; i++) await page.mouse.wheel(0, 90);
    await page.waitForFunction(() => window.__f.length >= 240, null, { timeout: 20000 });
    return page.evaluate(() => {
      const d = window.__f.slice(1).map((t, i) => t - window.__f[i]).sort((a, b) => a - b);
      return { median: 1000 / d[Math.floor(d.length / 2)], p95: d[Math.floor(d.length * 0.95)] };
    });
  })();
  await scrollTo(page, 0);
  await page.waitForTimeout(800);

  // Click the robot: it opens; click again: it closes to exactly where it was.
  await page.mouse.move(10, 10);
  await rest(page);
  const before = await canvasHash(page);
  const robot = { x: 720, y: 560 };
  await page.mouse.click(robot.x, robot.y);
  await page.waitForTimeout(1600);
  const opened = await canvasHash(page);
  if (shots) await page.screenshot({ path: `${shots}/v-click-open.png` });
  await page.mouse.click(robot.x, robot.y);
  await page.mouse.move(10, 10);
  await rest(page);
  const closed = await canvasHash(page);
  check(!(await same(page, opened, before)) && (await same(page, closed, before)), "click opens the assembly and returns to the composed view");

  // Drag to orbit, then let it settle back to the composed view.
  await page.mouse.move(robot.x, robot.y);
  await page.mouse.down();
  for (let i = 1; i <= 12; i++) await page.mouse.move(robot.x + i * 22, robot.y - i * 3);
  await page.mouse.up();
  await page.waitForTimeout(300);
  const turned = await canvasHash(page);
  if (shots) await page.screenshot({ path: `${shots}/v-drag.png` });
  await page.mouse.move(10, 10);
  await rest(page);
  const settled = await canvasHash(page);
  check(!(await same(page, turned, before)) && (await same(page, settled, before)), "drag orbits, then returns to the composed view");

  const vitals = await page.evaluate(() => window.__vitals);
  // INP from a clean page: real clicks, a drag and keys, with no test screenshots in between
  // (a forced screenshot frame would be billed to whichever event is waiting to paint).
  {
    const clean = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    await clean.addInitScript(countDraws);
    await clean.addInitScript(() => {
      window.__inp = {};
      new PerformanceObserver((l) => { for (const e of l.getEntries()) if (e.interactionId) window.__inp[e.interactionId] = Math.max(window.__inp[e.interactionId] ?? 0, e.duration); }).observe({ type: "event", durationThreshold: 16 });
    });
    await clean.goto(url);
    await ready(clean);
    await rest(clean);
    for (let i = 0; i < 2; i++) {
      await clean.mouse.click(robot.x, robot.y);
      await clean.waitForTimeout(700);
      await clean.mouse.click(robot.x, robot.y);
      await rest(clean);
    }
    await clean.mouse.move(robot.x, robot.y);
    await clean.mouse.down();
    for (let i = 1; i <= 12; i++) await clean.mouse.move(robot.x + i * 22, robot.y - i * 3);
    await clean.mouse.up();
    await rest(clean);
    await clean.focus(".scene");
    await clean.keyboard.press("Enter");
    await clean.waitForTimeout(700);
    await clean.keyboard.press("Enter");
    await rest(clean);
    const all = Object.values(await clean.evaluate(() => window.__inp)).sort((a, b) => a - b);
    Object.assign(vitals, { inp: all[all.length >> 1] ?? 0, slow: `${all.length} interactions, worst ${all.at(-1)?.toFixed(0)} ms` });
    await clean.close();
  }
  const sizes = await page.evaluate(() => {
    const nav = performance.getEntriesByType("navigation")[0];
    const res = performance.getEntriesByType("resource");
    const size = (e) => e.transferSize || e.encodedBodySize;
    const sum = (l) => l.reduce((n, e) => n + size(e), 0);
    const critical = res.filter((e) => e.startTime < nav.loadEventEnd && !/three|stage|doodle\.glb/.test(e.name));
    return { critical: (nav.transferSize + sum(critical)) / 1024, total: (nav.transferSize + sum(res)) / 1024, files: res.map((e) => `${e.name.split("/").pop().split("?")[0]} ${(size(e) / 1024).toFixed(0)}`) };
  });
  check(vitals.lcp < 2500, "LCP", `${vitals.lcp.toFixed(0)} ms`);
  check(vitals.cls < 0.1, "CLS", vitals.cls.toFixed(4));
  check(vitals.inp < 200, "INP, median interaction (clicks, drag and keys)", `${vitals.inp.toFixed(0)} ms (${vitals.slow})`);
  check(fps.median >= 55, "frame rate while scrolling the story", `median ${fps.median.toFixed(0)} fps, p95 frame ${fps.p95.toFixed(1)} ms`);
  check(sizes.critical < 500, "critical transfer", `${sizes.critical.toFixed(0)} KB`);
  check(sizes.total < 3072, "total transfer", `${sizes.total.toFixed(0)} KB`);
  console.log("      ", sizes.files.join(" · "));
  const idle = await rest(page);
  check(idle, "renders on demand (idle canvas unchanged)");
  check(errors.length === 0, "no console errors", errors.join(" | "));
  await context.close();
}

// --- Keyboard --------------------------------------------------------------------------------------
{
  const { page, context } = await open();
  await ready(page);
  const order = [];
  for (let i = 0; i < 3; i++) {
    await page.keyboard.press("Tab");
    order.push(await page.evaluate(() => {
      const el = document.activeElement, s = getComputedStyle(el);
      const ring = s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0 || s.boxShadow !== "none";
      return `${el.tagName.toLowerCase()}${el.className ? "." + el.className.split(" ")[0] : ""}${ring ? "" : " (no ring)"}`;
    }));
    if (i === 1 && shots) await page.screenshot({ path: `${shots}/v-focus.png`, clip: { x: 1100, y: 0, width: 340, height: 90 } });
  }
  const before = await canvasHash(page);
  await page.keyboard.press("Enter");
  await page.waitForTimeout(1600);
  const after = await canvasHash(page);
  check(order.join(" → ") === "a.brand → a.github → canvas.scene" && !(await same(page, after, before)), "keyboard order, focus rings, Enter opens the assembly", order.join(" → "));
  await context.close();
}

// --- Fallbacks -------------------------------------------------------------------------------------
async function stillStory(page, label) {
  const ok = await ready(page, "static");
  await page.waitForTimeout(800);
  const states = {};
  for (const [name, p] of Object.entries(MOMENTS)) {
    await scrollTo(page, p);
    await page.waitForTimeout(450);
    states[name] = await page.evaluate(() => ({
      on: document.querySelector(".stills img.on")?.src.split("/").pop(),
      loaded: document.querySelector(".stills img.on")?.naturalWidth > 0,
      corner: document.querySelector(".readout-corner").textContent,
    }));
  }
  const three = await page.evaluate(() => performance.getEntriesByType("resource").some((e) => /three|doodle\.glb/.test(e.name)));
  const all = Object.entries(states).every(([n, s]) => s.loaded && s.on.includes(n));
  check(ok && all && states.motion.corner.includes("0.08 mm"), label, `${Object.values(states).map((s) => s.on).join(", ")}; 3D downloaded ${three}`);
  return three;
}
{
  const { page, context } = await open({ reducedMotion: "reduce" });
  await stillStory(page, "reduced motion: still sequence with the same moments");
  if (shots) { await scrollTo(page, MOMENTS.parts); await page.waitForTimeout(500); await page.screenshot({ path: `${shots}/v-static-parts.png` }); }
  await context.close();
}
{
  const { page, context } = await open({}, "?static");
  const three = await stillStory(page, "no WebGL: still sequence");
  check(!three, "no WebGL: 3D code and model never downloaded");
  await context.close();
}
{
  const { page, context } = await open({}, "", (p) => p.route(/doodle\.glb/, (r) => r.abort()));
  await stillStory(page, "model fails to load: falls back to the still sequence");
  await context.close();
}
{
  const { page, context } = await open({ javaScriptEnabled: false });
  const state = await page.evaluate(() => ({
    h1: document.querySelector("h1").textContent,
    poster: document.querySelector(".poster").naturalWidth,
    height: document.querySelector(".story").offsetHeight / innerHeight,
    link: document.querySelector(".github").href,
  }));
  check(state.h1 === "From idea to robot." && state.poster > 0 && Math.abs(state.height - 1) < 0.01, "without JavaScript: one complete frame", JSON.stringify(state));
  if (shots) await page.screenshot({ path: `${shots}/v-nojs.png` });
  await context.close();
}

// --- Slow and throttled loads ------------------------------------------------------------------------
async function throttled(label, net, cpu, viewport, mobile) {
  const context = await browser.newContext({ viewport, isMobile: mobile, hasTouch: mobile, deviceScaleFactor: mobile ? 2 : 1 });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
  await cdp.send("Network.emulateNetworkConditions", { offline: false, ...net });
  if (cpu) await cdp.send("Emulation.setCPUThrottlingRate", { rate: cpu });
  await page.addInitScript(() => {
    window.__v = { lcp: 0, cls: 0, classes: [] };
    new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__v.lcp = e.startTime; }).observe({ type: "largest-contentful-paint", buffered: true });
    new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__v.cls += e.value; }).observe({ type: "layout-shift", buffered: true });
    let last = "";
    setInterval(() => { const c = document.documentElement.className; if (c !== last) window.__v.classes.push((last = c)); }, 40);
  });
  await page.goto(url, { waitUntil: "domcontentloaded" });
  const linkAt = await page.waitForSelector(".github", { state: "visible" }).then(() => page.evaluate(() => performance.now()));
  if (shots) { await page.waitForTimeout(1200); await page.screenshot({ path: `${shots}/v-${label.split(" ")[0]}-loading.png` }); }
  const live = await page.waitForFunction(() => document.documentElement.classList.contains("live"), null, { timeout: 120000, polling: 100 }).then(() => page.evaluate(() => performance.now()), () => 0);
  const v = await page.evaluate(() => window.__v);
  check(v.lcp < 2500 && v.cls < 0.1 && live > 0, label, `GitHub link usable at ${(linkAt / 1000).toFixed(2)} s, LCP ${v.lcp.toFixed(0)} ms, CLS ${v.cls.toFixed(4)}, live at ${(live / 1000).toFixed(1)} s, loader shown ${v.classes.some((c) => c.includes("loading"))}`);
  await context.close();
}
await throttled("mobile (1.6 Mbps, 150 ms, 4x CPU)", { latency: 150, downloadThroughput: (1.6 * 1024 * 1024) / 8, uploadThroughput: (750 * 1024) / 8 }, 4, { width: 390, height: 844 }, true);
await throttled("slow (750 kbps, 300 ms)", { latency: 300, downloadThroughput: (750 * 1024) / 8, uploadThroughput: (250 * 1024) / 8 }, 0, { width: 1440, height: 900 }, false);

// --- Touch -----------------------------------------------------------------------------------------
{
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 });
  const page = await context.newPage();
  await page.addInitScript(countDraws);
  await page.goto(url);
  await ready(page);
  await rest(page);
  const at = { x: 195, y: 470 };
  const still = await canvasHash(page);
  const w0 = await page.evaluate(() => document.querySelector(".scene").width);
  await page.touchscreen.tap(at.x, at.y);
  await rest(page);
  const opened = await canvasHash(page);
  if (shots) await page.screenshot({ path: `${shots}/v-touch-open.png` });
  await page.touchscreen.tap(at.x, at.y);
  await rest(page);
  const closed = await canvasHash(page);
  const touchAction = await page.evaluate(() => getComputedStyle(document.querySelector(".scene")).touchAction);
  const changed = !(await same(page, still, opened));
  check(changed && (await same(page, still, closed)), "touch: tap opens, a second tap closes", changed ? `closed: ${await lastOff(page)}, canvas ${w0} -> ${await page.evaluate(() => document.querySelector(".scene").width)} px` : "did not open");
  if (shots) for (const [n, b] of [["rest", still], ["open", opened], ["closed", closed]]) fs.writeFileSync(`${shots}/touch-${n}.png`, Buffer.from(b, "base64"));
  check(touchAction === "pan-y", "touch: vertical swipes over the robot scroll the page", touchAction);
  await context.close();
}

await browser.close();
console.log(failures ? `\n${failures} check(s) failed` : "\nall checks passed");
process.exit(failures ? 1 : 0);
