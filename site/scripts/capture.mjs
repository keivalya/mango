// Renders the static poster (the no-WebGL and first-paint image) and the social preview from the
// live scene, so both always match it. Start the dev server first (`npm run dev`), then run
// `npm run capture -- [url]`.
import { writeFile } from "node:fs/promises";
import { chromium } from "playwright-core";

const url = process.argv[2] ?? "http://localhost:5173/mango/";
const out = new URL("../public/", import.meta.url);
const browser = await chromium.launch({
  channel: "chrome",
  headless: true,
  args: ["--use-angle=metal", "--ignore-gpu-blocklist", "--enable-gpu"],
});

const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
await page.goto(`${url}?capture`);
await page.waitForFunction(() => "__mango" in window, null, { timeout: 30000 });
for (const size of [1200, 640]) {
  const data = await page.evaluate((s) => window.__mango.poster(s), size);
  const bytes = Buffer.from(data.split(",")[1], "base64");
  await writeFile(new URL(`poster-${size}.webp`, out), bytes);
  console.log(`poster-${size}.webp ${(bytes.length / 1024).toFixed(1)} KB`);
}

// Social preview: the page itself at 1200×630, settled at rest.
const og = await browser.newPage({ viewport: { width: 1200, height: 630 } });
await og.goto(url);
await og.waitForFunction(() => document.documentElement.classList.contains("live"), null, { timeout: 30000 });
await og.waitForTimeout(1500);
const jpg = await og.screenshot({ type: "jpeg", quality: 84 });
await writeFile(new URL("og.jpg", out), jpg);
console.log(`og.jpg ${(jpg.length / 1024).toFixed(1)} KB`);
await browser.close();
