# Mango website

The one-page site at https://www.keivalya.com/mango/. Vite, TypeScript and Three.js, kept apart
from the Python app.

```sh
npm ci
npm run dev        # http://localhost:5173/mango/
npm run build      # type-check, then write dist/
npm run preview    # serve dist/ at http://localhost:4173/mango/
```

## The story

One scroll tells how Mango turns a sentence into Doodle, the drawing robot in
`examples/doodle/`. Everything on screen comes from that project:

1. the finished robot;
2. the request it was made from;
3. its construction lines, then the CAD edges, then the solid parts;
4. the assembly opened along its own axes;
5. the replayed square, requested against simulated, with the marker's measured error;
6. the files Mango writes, with the printable deck on a 100 mm bed.

The motion is Mango's ideal kinematic replay, the same model Studio uses: corner 3 lands at
(−49.92, 49.92) mm, 0.08 mm from the requested path. It is a simulation, not a measurement of a
physical robot. The page never claims otherwise.

The story is a pure function of scroll position (`src/story.ts`). It plays the same in both
directions, and there is no scroll-jacking.

## What lives where

- `index.html` holds the whole page. The headline, the GitHub link and the first frame work
  without JavaScript. A screen-reader list describes every moment with its real figures.
- `src/main.ts` decides between the live scene and the still sequence. Stills are used for reduced
  motion, Save-Data, low-power devices, no WebGL, `?static`, and a model that fails to load. It
  also places the overlays and the leader-line labels.
- `src/story.ts` maps scroll progress to camera keys, construction, explode, motion time and
  overlay opacity.
- `src/scene/`:
  - `doodle.ts` assembles the CAD parts, their explode offsets and the parts layout;
  - `kinematics.ts` replays the differential drive exactly;
  - `materials.ts` holds the printed, aluminium, rubber and felt surfaces;
  - `shadow.ts` is the contact shadow;
  - `studio.ts` is the environment lighting;
  - `stage.ts` holds the camera, input, labels and render-on-demand loop.
- `public/`:
  - `doodle.glb`, the Meshopt-compressed model;
  - `stills/`, the poster and fallback frames, with `stills.json` for their label positions;
  - the Geist subset (OFL, licence alongside), the favicon and `og.jpg`.

## Regenerating assets

- **Model.** `npm run model` re-exports Doodle from its build123d source into `public/doodle.glb`.
  The export includes the true CAD feature edges for the wireframe. It needs the repository's
  `.venv` with build123d. The site build does not.
- **Stills and social image.** The posters, the fallback stills and `og.jpg` are rendered from the
  live scene with the poster camera, so the first frame and the live scene match. After changing
  the scene, run `npm run dev` and then `npm run capture`. It uses the installed Chrome through
  playwright-core.

## Checks

`npm run verify -- http://localhost:4173/mango/` runs against `npm run preview`. It checks:

- the first frame, the single link, every story moment and scrolling back, at 320, 390, 768, 1024,
  1440 and 1920px;
- click, drag, keyboard and touch inspection, each returning to the composed view;
- that the scene renders on demand: no frames at rest;
- the reduced-motion, no-WebGL, failed-model and no-JavaScript fallbacks;
- throttled mobile and slow-network loads;
- LCP, CLS, INP, frame rate and transfer size.

Pass a folder as a second argument to save screenshots. Headless Chrome paces animation frames
unevenly, and a busy machine inflates INP. Set `HEADED=1` to measure on a real display.

## Deploying

`.github/workflows/pages.yml` builds and deploys on pushes to `main` that touch `site/`. The
repository's Pages source must be "GitHub Actions".
