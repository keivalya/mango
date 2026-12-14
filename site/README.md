# Mango website

The one-page site at https://keivalya.github.io/mango/. Vite, TypeScript and Three.js, kept apart
from the Python app.

```sh
npm ci
npm run dev        # http://localhost:5173/mango/
npm run build      # type-check, then write dist/
npm run preview    # serve dist/ at http://localhost:4173/mango/
```

## What lives where

- `index.html` holds the whole page. The headline, sentence, link and poster work without
  JavaScript.
- `src/main.ts` starts the loader, the backdrop parallax and the 3D scene. With no WebGL, Save-Data,
  or `?static`, the page stays on the poster and never downloads Three.js.
- `src/scene/` builds the mango:
  - `shape.ts` is the fruit's form and the seam;
  - `geometry.ts` holds the meshes;
  - `skin.ts` and `leaf.ts` are the procedural materials;
  - `mechanism.ts` is what the seam reveals;
  - `studio.ts` is the environment lighting;
  - `stage.ts` holds the camera, input and render-on-demand loop.
- `public/` holds the subset fonts (OFL, licences alongside), the favicon, the posters and the
  social image.

## Regenerating images

The posters and `og.jpg` are rendered from the live scene, so they always match it. After changing
the scene, run `npm run dev` and then `npm run capture`. It uses the installed Chrome through
playwright-core.

## Checks

`npm run verify -- http://localhost:4173/mango/` (against `npm run preview`) checks:

- layout at 320–1920px and the single link;
- keyboard focus, touch and reduced motion;
- the no-WebGL, no-poster and no-JavaScript fallbacks;
- slow and throttled loads;
- LCP, CLS, INP, frame rate and transfer size.

Headless Chrome paces animation frames unevenly. Set `HEADED=1` to measure frame pacing on a real
display.

## Deploying

`.github/workflows/pages.yml` builds and deploys on pushes to `main` that touch `site/`. Set the
repository's Pages source to "GitHub Actions" first.
