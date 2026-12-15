// Renders the still images from the live scene, so first paint and the still sequence match it
// exactly: every moment at a wide and a tall framing, their label positions, and the social
// image. Start the dev server first (`npm run dev`), then `npm run capture -- [url]`.
import { mkdir, writeFile } from "node:fs/promises";
import { chromium } from "playwright-core";

const url = process.argv[2] ?? "http://localhost:5173/mango/";
const out = new URL("../public/stills/", import.meta.url);
await mkdir(out, { recursive: true });
const browser = await chromium.launch({ channel: "chrome", headless: true, args: ["--use-angle=metal", "--ignore-gpu-blocklist", "--enable-gpu"] });

const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
page.on("pageerror", (e) => console.error(e.message));
await page.goto(`${url}?capture`);
await page.waitForFunction(() => "__mango" in window, null, { timeout: 60000 });

const save = async (name, dataUrl) => {
  const bytes = Buffer.from(dataUrl.split(",")[1], "base64");
  await writeFile(new URL(name, out), bytes);
  console.log(`${name.padEnd(24)} ${(bytes.length / 1024).toFixed(1)} KB`);
};

const data = { wide: {}, tall: {}, readout: {} };
const sizes = { wide: [2400, 1200], tall: [900, 2100] };
const moments = await page.evaluate(() => window.__mango.MOMENTS);
for (const [name, p] of Object.entries(moments)) {
  for (const [layout, [w, h]] of Object.entries(sizes)) {
    const still = await page.evaluate(([w, h, p]) => window.__mango.stage.still(w, h, p), [w, h, p]);
    await save(`${layout}-${name}.webp`, still.image);
    data[layout][name] = { labels: still.labels.map((l) => ({ id: l.id, x: +l.x.toFixed(4), y: +l.y.toFixed(4) })) };
    data.readout[name] = still.readout;
  }
}
// A lighter first frame for smaller screens.
const small = await page.evaluate(() => window.__mango.stage.still(1600, 800, 0));
await save("wide-robot-1600.webp", small.image);
await writeFile(new URL("stills.json", out), JSON.stringify(data));

// Social preview: the opening frame at 1200 × 630.
const og = await browser.newPage({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: 1 });
await og.goto(url);
await og.waitForFunction(() => document.documentElement.classList.contains("live"), null, { timeout: 60000 });
await og.waitForTimeout(1500);
const jpg = await og.screenshot({ type: "jpeg", quality: 86 });
await writeFile(new URL("../og.jpg", out), jpg);
console.log(`og.jpg ${(jpg.length / 1024).toFixed(1)} KB`);
await browser.close();
