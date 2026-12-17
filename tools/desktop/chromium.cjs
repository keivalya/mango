// Local study only. Use Playwright's managed Chromium and an ephemeral profile.
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

if (process.argv.includes("--check")) {
  process.exit(fs.existsSync(chromium.executablePath()) ? 0 : 1);
}

async function run() {
  const { url, width, height, scale, inspect, profile, displays } = JSON.parse(fs.readFileSync(0, "utf8"));
  const origin = new URL(url).origin;
  const browser = await chromium.launch({ headless: !!displays });
  try {
    const page = await browser.newPage({
      viewport: { width, height }, deviceScaleFactor: scale, acceptDownloads: false,
    });
    await page.route("**/*", route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    await page.goto(url);
    if (displays) {
      const probe = fs.readFileSync(path.join(__dirname, "display.js"), "utf8");
      const session = await page.context().newCDPSession(page);
      const samples = [];
      for (const [step, deviceScaleFactor] of [2, 1, 2].entries()) {
        await session.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor, mobile: false });
        const args = JSON.stringify({ step, scale: deviceScaleFactor });
        samples.push(await page.evaluate("(" + probe + ")(" + args + ")"));
      }
      console.log(JSON.stringify(samples));
      return;
    }
    const scene = fs.readFileSync(path.join(__dirname, "scene.js"), "utf8");
    const result = await page.evaluate("(" + scene + ")(" + Boolean(profile) + ")");
    console.log(JSON.stringify({ ...result, version: browser.version() }));
    if (inspect) await page.waitForEvent("close", { timeout: 0 });
  } finally {
    if (browser.isConnected()) await browser.close();
  }
}

run().catch(() => {
  // Browser errors can include the private session URL.
  console.error("Chromium could not complete the Studio study.");
  process.exitCode = 1;
});
