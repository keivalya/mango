// Checks the built page in Chrome: layout at each width, the single link, fallbacks, input modes,
// and the performance budgets. Build first, then `npm run preview` and `npm run verify -- [url]`.
import { chromium } from "playwright-core";

const url = process.argv[2] ?? "http://localhost:4173/mango/";
const shots = process.argv[3];
const browser = await chromium.launch({
  channel: "chrome",
  headless: !process.env.HEADED, // HEADED=1 measures frame pacing on the real display
  args: ["--use-angle=metal", "--ignore-gpu-blocklist", "--enable-gpu"],
});
let failures = 0;
const check = (ok, label, detail = "") => {
  if (!ok) failures++;
  console.log(`${ok ? "ok  " : "FAIL"} ${label}${detail ? `  (${detail})` : ""}`);
};
const isLive = (page) =>
  page.waitForFunction(() => document.documentElement.classList.contains("live"), null, { timeout: 30000 }).then(() => true, () => false);

async function open(options = {}, query = "", setup) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, ...options });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await page.addInitScript(() => {
    window.__vitals = { lcp: 0, cls: 0, inp: 0 };
    new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__vitals.lcp = e.startTime; }).observe({ type: "largest-contentful-paint", buffered: true });
    new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__vitals.cls += e.value; }).observe({ type: "layout-shift", buffered: true });
    new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__vitals.inp = Math.max(window.__vitals.inp, e.duration); }).observe({ type: "event", durationThreshold: 16, buffered: true });
  });
  if (setup) await setup(page, context);
  await page.goto(url + query, { waitUntil: "load" });
  return { page, context, errors };
}

// --- Layout at each width --------------------------------------------------------------------
for (const [width, height] of [[320, 640], [390, 844], [768, 1024], [1024, 768], [1440, 900], [1920, 1080]]) {
  const { page, context, errors } = await open({ viewport: { width, height } });
  const live = await isLive(page);
  await page.waitForTimeout(900);
  const layout = await page.evaluate(() => {
    const box = (s) => document.querySelector(s).getBoundingClientRect();
    const items = ["header.brand", "h1", ".copy p", ".action", ".figure"].map((s) => [s, box(s)]);
    return {
      overflowX: document.documentElement.scrollWidth > innerWidth,
      clipped: items.filter(([, r]) => r.left < -1 || r.right > innerWidth + 1).map(([s]) => s),
      links: [...document.querySelectorAll("main a")].map((a) => a.href),
      button: box(".action").height,
      h1: parseFloat(getComputedStyle(document.querySelector("h1")).fontSize),
      foldCTA: box(".action").bottom <= innerHeight,
    };
  });
  const ok = live && !layout.overflowX && !layout.clipped.length && errors.length === 0;
  check(ok, `${width}×${height} layout`, `h1 ${layout.h1}px, button ${layout.button}px, CTA above fold ${layout.foldCTA}${layout.clipped.length ? `, clipped ${layout.clipped}` : ""}${errors.length ? `, errors ${errors}` : ""}`);
  check(layout.links.length === 1 && layout.links[0] === "https://github.com/keivalya/mango", `${width} single CTA`, layout.links.join(", "));
  if (shots) await page.screenshot({ path: `${shots}/verify-${width}.png` });
  await context.close();
}

// --- Performance at desktop, with the transfer split into first load and the scene --------------
{
  const { page, context, errors } = await open();
  await isLive(page);
  await page.waitForTimeout(1200);
  // Move the pointer across and over the fruit and count frames while it animates.
  const fps = await (async () => {
    await page.evaluate(() => { window.__frames = []; const f = (t) => { window.__frames.push(t); if (window.__frames.length < 400) requestAnimationFrame(f); }; requestAnimationFrame(f); });
    for (let i = 0; i <= 40; i++) await page.mouse.move(200 + i * 25, 300 + Math.sin(i / 4) * 120);
    await page.waitForFunction(() => window.__frames.length >= 400, null, { timeout: 20000 });
    return page.evaluate(() => {
      const d = window.__frames.slice(1).map((t, i) => t - window.__frames[i]).sort((a, b) => a - b);
      return { median: 1000 / d[Math.floor(d.length / 2)], p95: d[Math.floor(d.length * 0.95)] };
    });
  })();
  // Interaction latency: open and close the seam with a click, once the page has settled.
  await page.mouse.move(5, 5);
  await page.waitForTimeout(1500);
  await page.evaluate(() => (window.__vitals.inp = 0));
  for (let i = 0; i < 2; i++) {
    await page.click(".figure", { position: { x: 400, y: 450 } });
    await page.waitForTimeout(1200);
  }
  const vitals = await page.evaluate(() => window.__vitals);
  const sizes = await page.evaluate(() => {
    const nav = performance.getEntriesByType("navigation")[0];
    const res = performance.getEntriesByType("resource");
    const sum = (list) => list.reduce((n, e) => n + (e.transferSize || e.encodedBodySize), 0);
    const critical = res.filter((e) => !/three|stage/.test(e.name) && e.startTime < nav.loadEventEnd);
    return { critical: (nav.transferSize + sum(critical)) / 1024, total: (nav.transferSize + sum(res)) / 1024, files: res.map((e) => `${e.name.split("/").pop()} ${(e.transferSize / 1024).toFixed(1)}`) };
  });
  check(vitals.lcp < 2500, "LCP", `${vitals.lcp.toFixed(0)} ms`);
  check(vitals.cls < 0.1, "CLS", vitals.cls.toFixed(4));
  check(vitals.inp < 200, "INP (longest interaction)", `${vitals.inp.toFixed(0)} ms`);
  check(fps.median >= 55, "frame rate while moving", `median ${fps.median.toFixed(0)} fps, p95 frame ${fps.p95.toFixed(1)} ms`);
  check(sizes.critical < 500, "critical transfer", `${sizes.critical.toFixed(0)} KB`);
  check(sizes.total < 3072, "total transfer", `${sizes.total.toFixed(0)} KB`);
  console.log("     ", sizes.files.join(" · "));
  check(errors.length === 0, "no console errors", errors.join(" | "));
  // Settled: after the pointer leaves, the loop stops rendering.
  await page.mouse.move(5, 5);
  await page.waitForTimeout(3000);
  const idle = await page.evaluate(async () => {
    const gl = document.querySelector(".scene");
    const a = gl.toDataURL();
    await new Promise((r) => setTimeout(r, 500));
    return a === gl.toDataURL();
  });
  check(idle, "renders on demand (idle canvas unchanged)");
  await context.close();
}

// --- Keyboard ----------------------------------------------------------------------------------
{
  const { page, context } = await open();
  await page.keyboard.press("Tab");
  const first = await page.evaluate(() => document.activeElement.textContent.trim());
  await page.keyboard.press("Tab");
  const focus = await page.evaluate(() => {
    const el = document.activeElement;
    const s = getComputedStyle(el);
    return { text: el.textContent.trim(), outline: s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0 };
  });
  check(first === "Mango" && focus.text === "View on GitHub" && focus.outline, "keyboard order and visible focus", `${first} → ${focus.text}`);
  if (shots) await page.screenshot({ path: `${shots}/verify-focus.png`, clip: { x: 0, y: 500, width: 720, height: 300 } });
  await context.close();
}

// --- Reduced motion ----------------------------------------------------------------------------
{
  const { page, context, errors } = await open({ reducedMotion: "reduce" });
  const live = await isLive(page);
  const t = await page.evaluate(() => getComputedStyle(document.querySelector(".action")).transitionDuration);
  check(live && errors.length === 0, "reduced motion", `live ${live}, button transition ${t}`);
  await context.close();
}

// --- Without WebGL, without the poster, without JavaScript --------------------------------------
{
  const { page, context } = await open({}, "?static");
  await page.waitForTimeout(1500);
  const state = await page.evaluate(() => ({
    noGL: document.documentElement.classList.contains("no-webgl"),
    poster: getComputedStyle(document.querySelector(".poster")).opacity,
    loaded: document.querySelector(".poster").naturalWidth,
    threeLoaded: performance.getEntriesByType("resource").some((e) => /three/.test(e.name)),
  }));
  check(state.noGL && state.poster === "1" && state.loaded > 0 && !state.threeLoaded, "no WebGL: poster shown, 3D code not downloaded", JSON.stringify(state));
  if (shots) await page.screenshot({ path: `${shots}/verify-static.png` });
  await context.close();
}
{
  const { page, context, errors } = await open({}, "", (p) => p.route(/poster-\d+\.webp/, (r) => r.abort()));
  const live = await isLive(page);
  const fallback = await page.evaluate(() => document.documentElement.classList.contains("no-poster"));
  check(fallback && live, "poster fails: drawn fallback, then live scene", `no-poster ${fallback}, live ${live}`);
  await context.close();
}
{
  const { page, context } = await open({}, "?static", (p) => p.route(/poster-\d+\.webp/, (r) => r.abort()));
  await page.waitForTimeout(800);
  const shown = await page.evaluate(() => getComputedStyle(document.querySelector(".poster-fallback")).display);
  check(shown === "block", "no WebGL and no poster: drawn mango shown", shown);
  if (shots) await page.screenshot({ path: `${shots}/verify-nothing.png` });
  await context.close();
}
{
  const { page, context } = await open({ javaScriptEnabled: false });
  const state = await page.evaluate(() => ({ h1: document.querySelector("h1").innerText.replace(/\s+/g, " "), poster: document.querySelector(".poster").naturalWidth }));
  check(state.h1 === "Describe a robot. Build it." && state.poster > 0, "without JavaScript", JSON.stringify(state));
  if (shots) await page.screenshot({ path: `${shots}/verify-nojs.png` });
  await context.close();
}

// --- Slow network: the loader shows real progress, then the scene arrives ----------------------
{
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.emulateNetworkConditions", { offline: false, latency: 300, downloadThroughput: (750 * 1024) / 8, uploadThroughput: (250 * 1024) / 8 });
  await page.addInitScript(() => {
    window.__seen = [];
    let last = "";
    setInterval(() => { const c = document.documentElement.className; if (c !== last) window.__seen.push((last = c) || "(none)"); }, 30);
  });
  const t0 = Date.now();
  await page.goto(url, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(700);
  if (shots) await page.screenshot({ path: `${shots}/verify-slow.png` });
  const live = await page.waitForFunction(() => document.documentElement.classList.contains("live"), null, { timeout: 90000 }).then(() => true, () => false);
  const seen = await page.evaluate(() => window.__seen.join(" → "));
  check(live, "slow 3G-like network", `live after ${((Date.now() - t0) / 1000).toFixed(1)} s; classes ${seen}`);
  await context.close();
}

// --- Throttled mobile load (1.6 Mbps, 150 ms latency, 4x slower CPU), as lab tools model it ----
{
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
  await cdp.send("Network.emulateNetworkConditions", { offline: false, latency: 150, downloadThroughput: (1.6 * 1024 * 1024) / 8, uploadThroughput: (750 * 1024) / 8 });
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
  await page.addInitScript(() => {
    window.__v = { lcp: 0, cls: 0 };
    new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__v.lcp = e.startTime; }).observe({ type: "largest-contentful-paint", buffered: true });
    new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__v.cls += e.value; }).observe({ type: "layout-shift", buffered: true });
  });
  await page.goto(url, { waitUntil: "load" });
  const live = await page.waitForFunction(() => document.documentElement.classList.contains("live"), null, { timeout: 90000, polling: 50 }).then(() => page.evaluate(() => performance.now()), () => 0);
  const v = await page.evaluate(() => window.__v);
  check(v.lcp < 2500 && v.cls < 0.1, "throttled mobile: LCP and CLS", `LCP ${v.lcp.toFixed(0)} ms, CLS ${v.cls.toFixed(4)}, live scene at ${(live / 1000).toFixed(1)} s`);
  await context.close();
}

// --- Touch: tap opens, a second tap closes, the page still scrolls -----------------------------
{
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 });
  const page = await context.newPage();
  await page.goto(url);
  await isLive(page);
  await page.waitForTimeout(1200);
  const fig = await page.locator(".figure").boundingBox();
  const at = { x: fig.x + fig.width * 0.46, y: fig.y + fig.height * 0.55 };
  const grab = () => page.locator(".figure").screenshot();
  const rest = await grab();
  await page.touchscreen.tap(at.x, at.y);
  await page.waitForTimeout(1600);
  const opened = await grab();
  if (shots) await page.locator(".figure").screenshot({ path: `${shots}/verify-touch-open.png` });
  await page.touchscreen.tap(at.x, at.y);
  await page.waitForTimeout(1600);
  const closed = await grab();
  const diff = (a, b) => !a.equals(b);
  const touchAction = await page.evaluate(() => getComputedStyle(document.querySelector(".scene")).touchAction);
  if (shots) await page.locator(".figure").screenshot({ path: `${shots}/verify-touch-closed.png` });
  check(diff(rest, opened) && diff(opened, closed), "touch: tap opens, second tap closes", "compare verify-touch-open.png and verify-touch-closed.png");
  check(touchAction === "pan-y", "touch: vertical scrolling kept over the fruit", touchAction);
  await context.close();
}

await browser.close();
console.log(failures ? `\n${failures} check(s) failed` : "\nall checks passed");
process.exit(failures ? 1 : 0);
