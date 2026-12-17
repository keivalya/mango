# Desktop architecture

**Use a thin desktop host with the operating system’s webview and a packaged local Mango service.** Desktop and browser share the Studio UI and renderer. Both use the same project format and verification code as the terminal. Browser Studio stays available independently.

M6.1 selected this architecture on 15 December 2026. On the test Mac, separating the renderer’s inner loops cut the dense assembly’s median WebKit draw from 128 ms to 16 ms. The system webview also used less resident memory and saved 173 MiB in the test installer. Bundling Chromium would give us more control over browser versions, at a substantial cost on this machine.

## Open or create a project on macOS

Open **Mango.app** and choose **New design…** (⌘N) to pick a destination for a new project, **Review project folder** (⌘O) to inspect a recorded build offline, **Edit project…** (⌘E) to continue a saved design, or **Review a project file…** (⇧⌘O) to open `plan.json`. Review is read-only. You can inspect a recorded build or failure, orbit the model and play saved motion offline.

**New design…** opens a blank prompt. Mango saves draft text separately and leaves the destination untouched until it accepts a request. It reserves the folder atomically so two windows cannot claim the same destination. Once created, the folder is an ordinary Mango project that reopens identically in the CLI.

Choose **Edit project…** to continue a design started in the CLI or Studio. A paused request can open before its first build. The window title shows **Editing**. Click **Resume** to continue the saved step or describe a change below a finished model. Use **Review** to check and approve a version. Mango saves the approved ZIP in the project's `releases` folder.

| Action | Shortcut |
| --- | --- |
| Create a new design | ⌘N |
| Open or switch project folders | ⌘O |
| Select a project file | ⇧⌘O |
| Edit the project in review, or choose a folder to edit | ⌘E |
| Close Review | Escape |
| Quit and stop the local service | ⌘Q |

Canceling a picker or selecting an unsupported project leaves the current project open. Custom Python models remain review-only. Generated designs support conversational changes. Doodle supports its existing demo actions, including component changes on compatible drive projects. Exporting an approved ZIP, offline review or draft artifact opens a native Save dialog and refuses destinations inside the active project folder so saved runs and approvals stay unchanged.

If you choose **Replace**, Mango keeps the original until the download finishes. If someone changes the destination during the transfer, choose a new filename and try again.

### Move between the app and the terminal

1. Open the same folder in either tool. No import or copy is needed. Opening the editor never starts a provider request. If another writer has the folder, wait for it to finish or stop it first.
2. **Stop**, quit or switch projects to interrupt a running job. Reopen with **Edit project…** and choose **Resume**, or run `mango resume PROJECT`. Saved replies proceed to publication or CAD without another provider call. A canceled request with no saved reply needs a new call.
3. Run `mango review PROJECT` to check the current candidate. A stale update is refused. Refresh and check the latest design before retrying an edit.

### Sign in and recover work

Select the provider name above the prompt. If you see **Set up**, install the indicated command-line app and choose **Check again**. Mango keeps the project's provider and model selection. Opening a project only checks which apps are installed.

1. Choose **Sign in** or **Sign in again**. Finish in the provider's terminal. If Mango can't open it, run the command shown in the dialog.
2. Choose **Check sign-in** to return to the draft. Mango uses the local status commands for [Codex](https://developers.openai.com/codex/cli/reference/) and [Claude Code](https://code.claude.com/docs/en/cli-reference), discarding their output. For [Gemini CLI](https://geminicli.com/docs/get-started/authentication/), finish the interactive login and choose **Continue**. A local status check can’t guarantee the next request will succeed.
3. Review the text, then choose **Create**, **Update** or **Resume**. **Cancel** or Escape closes the Mango dialog. If a terminal opened, cancel the login there separately. Signing in never sends the design by itself.

| Where you stopped | How to return |
| --- | --- |
| Before creating the first design | Choose **New design…** and select the same parent folder and name. |
| While drafting a revision | Choose **Edit project…** and reopen the same folder. |
| After Mango accepted a request | Reopen with **Edit project…**. Check the saved request above **Resume**. A saved reply can finish building offline. |

Unsent text is stored under `~/.mango/desktop/drafts/` by project path. Moving the project changes its draft key. An accepted prompt moves into project history. Account details stay with the provider. Reconfirm reference measurements after restarting.

## Build and run from a checkout

Use Rust 1.92 or newer, Xcode Command Line Tools, a uv-managed standalone Python 3.12 and Tauri CLI 2. The reference build used Tauri 2.13.1 on Apple silicon. Dependency preparation needs a connection on an empty machine. The app runs offline after installation.

```sh
uv sync --frozen --python 3.12 --managed-python
cargo fetch --locked --manifest-path desktop/Cargo.toml
npm install --prefix .local-tools/tauri --no-fund --no-audit @tauri-apps/cli@2.13.1
```

From the repository root, build the local app with the helper so it includes its private runtime and writes a verifiable release manifest (`Mango.app.release.json` on macOS).

```sh
uv build --offline --out-dir /tmp/mango-dist
.venv/bin/python -I tools/build_desktop.py \
  --tauri .local-tools/tauri/node_modules/.bin/tauri \
  --wheel /tmp/mango-dist/mango_robotics-0.3.0-py3-none-any.whl \
  --sdist /tmp/mango-dist/mango_robotics-0.3.0.tar.gz
open desktop/target/release/bundle/macos/Mango.app
```

If `cargo tauri` is installed, omit `--tauri` and its path. Omit `--wheel` and `--sdist` to build them in a temporary staging folder automatically. Use `--bundles` to override the default target (`app` on macOS, `deb` on Linux, `nsis` on Windows). The [bundle helper](../tools/build_desktop.py) verifies version parity across `pyproject.toml`, `desktop/Cargo.toml` and `desktop/tauri.conf.json`, inspects the wheel and source archive, installs locked dependencies with hash checks into an isolated standalone Python 3.12 runtime, strips bytecode caches, checks that the packaged interpreter loads Mango, build123d and Pillow, hashes every regular file in the bundle, and inspects real signing status (`codesign` / `spctl` on macOS, `unsigned` elsewhere). The macOS arm64 development app measured 498.16 MiB across 15,149 regular files (`manifest_sha256` `2bf9ab3e1dc7...`, `signing=unsigned`). The earlier review-only app measured 42.58 MiB. These are local app sizes before compression. Signing for distribution, notarization, Linux and Windows remain open.

For development, the debug binary can use the checkout’s `.venv`. The packaged release always uses its own interpreter. Run either command below with a project path to bypass the picker.

```sh
cargo run --offline --locked --manifest-path desktop/Cargo.toml -- /path/to/project
desktop/target/release/bundle/macos/Mango.app/Contents/MacOS/mango-desktop /path/to/project/plan.json
desktop/target/release/bundle/macos/Mango.app/Contents/MacOS/mango-desktop --edit /path/to/project
desktop/target/release/bundle/macos/Mango.app/Contents/MacOS/mango-desktop --new /path/to/new-project
desktop/target/release/bundle/macos/Mango.app/Contents/MacOS/mango-desktop --version
```

### Session boundaries

- The [host](../desktop/src/main.rs) starts with a bundled launcher. Its links request native pickers. Page code cannot supply a filesystem path or promote a review window to editing. The host registers no commands or remote [Tauri capabilities](https://v2.tauri.app/security/capabilities/).
- The [session](../desktop/src/session.rs) starts a child with isolated Python imports and bytecode writes disabled. It sends the selected absolute path over stdin and accepts only a bounded, canonical loopback URL over stdout. The startup timeout is 15 seconds. The session address stays out of process arguments and logs.
- The [child](../src/mango/desktop.py) starts a fresh [Studio server](../src/mango/studio.py) for that project. It binds to IPv4 loopback on an ephemeral port, uses a random 192-bit path token and validates Host and Origin. It serves recorded artifacts through existing integrity checks. Plain path requests expose no job endpoints.
- Only an explicit edit or create request attaches the [desktop job service](../src/mango/desktop_jobs.py). Each session has its own write token and in-memory event journal. New destinations are validated without creating directories until submission, when `mkdir(exist_ok=False)` reserves the folder atomically. The project owns the durable checkpoint, conversation, candidates, evidence and archives. The CLI and desktop use the same writer lock. Every change rechecks the candidate or saved request under that lock. Provider login launches only the project's verified CLI command in the user's own terminal without capturing credentials or writing account state to disk or browser storage.
- The private webview permits navigation to the current session root and known artifact downloads, prompting with a native Save dialog that rejects paths inside the active project folder. It denies new windows. The old service stays available until the replacement starts. Closing its control pipe requests shutdown. After two seconds the host terminates and reaps only its own unresponsive child. If a running service exits unexpectedly, Mango returns to the launcher.

### Local acceptance

```sh
cargo test --offline --locked --manifest-path desktop/Cargo.toml
cargo clippy --offline --locked --manifest-path desktop/Cargo.toml --all-targets --all-features -- -D warnings
.venv/bin/python tools/parallel_tests.py -j 3 test_desktop test_desktop_jobs test_desktop_release test_desktop_study test_web_studio test_studio_jobs
cargo run --offline --locked --manifest-path desktop/Cargo.toml --features smoke -- /path/to/power --edit /path/to/power /path/to/cart
```

### Per-platform release verification (M6.3)

Verify a built bundle in an isolated clean account directory outside the checkout before shipping a platform release:

```sh
.venv/bin/python tools/desktop_release.py verify \
  desktop/target/release/bundle/macos/Mango.app \
  desktop/target/release/bundle/macos/Mango.app.release.json \
  /tmp/mango-dist/mango_robotics-0.3.0-py3-none-any.whl \
  --report benchmarks/results/desktop-macos-m63.json

.venv/bin/python tools/desktop_release.py qualify \
  benchmarks/results/desktop-macos-m63.json \
  --wheel /tmp/mango-dist/mango_robotics-0.3.0-py3-none-any.whl \
  --require-signed
```

The [release verifier](../tools/desktop_release.py) runs nine isolated steps against the packaged runtime with a clean `HOME` and local fixture provider: clean install with integrity + native `--version` check, new project creation and approval inside a deep Unicode path (requiring zero mutations or bytecode inside the app bundle), atomic upgrade to a distinct verified v2 bundle, refusal of a tampered update before touching v2, automatic rollback after a simulated post-swap startup failure, explicit rollback to v1, clean uninstall preserving user projects, isolated CLI wheel reopen and `mango verify` parity on candidate/manifest/archive SHA-256 digests, and `mango studio` browser fallback after uninstall.

On 16 December 2026, macOS arm64 (Darwin 25.6.0, Python 3.12.8) passed all 9 steps ([desktop-macos-m63.json](../benchmarks/results/desktop-macos-m63.json)): `Mango.app` (0.3.0, 498.16 MiB, 15,149 files, bundle manifest `2bf9ab3e1dc7...`, `signing=unsigned`, `gatekeeper=rejected`) matched the isolated CLI wheel (`da05ce4f97a3...`) on candidate `001-3358777365f2`, run manifest `3358777365f2...` and approved archive `1f8413555dd3...`, and `mango studio` served the approved project after uninstall. Running `qualify --require-signed` reports `status: "blocked"` with `Darwin: passed`, `Linux: untested`, `Windows: untested`, plus unsigned and unnotarized macOS blockers. Browser Studio (`mango studio`) remains available independently on every platform.

Run the optional debug smoke test with two reviewable projects and keep the window visible. It checks the launcher, model loading, 40 keyboard turns, pixel coverage, Review focus and shutdown of the previous listener. A hidden window reports a skipped orbit. Repeat in the foreground before recording a rendering pass.

On 16 December 2026, the visible native test passed on Doodle and Doodle Power. Both native panels opened and canceled. The bundled service served 17,899 and 288,439 faces respectively, plus recorded motion and STEP files. Neither project changed. Normal quit and forced host termination both left no child process. Interrupting the child separately returned the host to the launcher with a recovery message. The macOS app was exercised locally. Windows, Linux, mixed-display scaling and signed installation remain unverified.

For M6.2B, the native smoke host with the packaged runtime drew the 288,439-face Power scene at 15 ms median and 17 ms p95 in both modes. The canvas measured 1792 × 850. This was one visible 40-turn run per mode with a different canvas size from M6.1. Use it as a regression check. The instrumented host is a debug build.

The packaged service resumed an inspection cart, restored draft text after a restart, applied one edit and reopened the same run 002 in the CLI. Both provider replies came from a local fixture. On a separate Power copy, desktop and CLI matched candidate `006-f4a43ba0ff71`, controller input `inputs-8fccadb57ef9`, 61 verification files and the approved ZIP byte for byte. Repeat on disposable project copies. Check wrong-session tokens, stale edits, concurrent writers, process loss, restart after publication and the absence of new bytecode files inside the app.

### Native Save checks (M6.3A)

On 16 December 2026 the packaged macOS arm64 app passed [nine release checks](../benchmarks/results/desktop-macos-m63a.json). A [separate native check](../benchmarks/results/desktop-macos-native.json) verified all three files from approved run `001-c6f91f72cd15`. Both reports identify the same unsigned bundle and wheel. The test used a disposable home on an existing Mac account.

Use a fresh work directory outside the repository. Keep the default report in that directory. Close other Mango windows first so that you see the test session. The second command opens an interactive window with a copy of the approved fixture.

```sh
app=desktop/target/release/bundle/macos/Mango.app
work=$(mktemp -d)
export UV_OFFLINE=1
.venv/bin/python -IB tools/desktop_release.py verify "$app" "$app.release.json" \
  /tmp/mango-dist/mango_robotics-0.3.0-py3-none-any.whl --workdir "$work"
.venv/bin/python -IB tools/desktop_native.py "$app" "$work"
```

1. Cancel **New Design** once. Choose the printed destination on the second try. The blank composer should show **Set up**. If it names a provider, quit and check the test session. Leave the prompt empty.
2. Cancel **Edit Project** once. Reopen the printed `Robot` folder for editing. Choose **Files** in the approved design.
3. Cancel a ZIP save. Try saving inside `Robot`. Dismiss the warning and check that **Files** remains available.
4. In the printed `exports` directory, replace the disposable ZIP and save the offline review and STEP model. Keep the suggested names. Quit Mango.

The checker compares each export against a fresh service reading the approved run, checks for extra files, and verifies the app bundle again. It prints the path to `native-exports.json` on success. Record picker behavior separately. File hashes alone cannot show how a dialog responded.

The [native handler](../desktop/src/exports.rs) stages each transfer in a private directory on the destination volume. It checks the original file’s metadata before replacing it. New files use a hard link to avoid overwriting a file created during the download. Use a local volume with hard-link support. A forced process termination can leave a hidden `.mango-export-*` directory. Normal quit, canceled transfers and failed writes clean up the staged file.

## M6.1 comparison

An Apple M3 Mac with 16 GiB RAM running macOS 26.7.4 opened the same two projects in an AppKit WKWebView and a Playwright-managed Chromium window. Both used a 1120 × 700 viewport, 2× display scale and a 1786 × 896 canvas. The [original six runs](../benchmarks/results/desktop-macos.jsonl) used the wheel from [PR #53](https://github.com/keivalya/mango/pull/53). The [follow-up results](../benchmarks/results/desktop-macos-m61.jsonl) include a diagnostic run on the original loops and 18 paired runs on one new installed wheel.

| Project | Client | Launch | Draw p50 / p95 | Median interval | Sampled peak RSS |
| --- | --- | ---: | ---: | ---: | ---: |
| Doodle · 17,899 faces | WKWebView | 697 ms | 8 / 9 ms | 17 ms | 352 MiB |
| Doodle | Chromium | 772 ms | 15.2 / 16.4 ms | 16.7 ms | 1,069 MiB |
| Doodle Power · 288,439 faces | WKWebView | 1,057 ms | 16 / 18 ms | 17 ms | 469 MiB |
| Doodle Power | Chromium | 1,184 ms | 23.9 / 26.0 ms | 24.4 ms | 1,278 MiB |

Each cell gives the median of four fresh client launches. Memory used four separate launches per project. Each engine went first twice in each set. All accepted runs matched the original candidate, part and face counts, canvas size, coverage and reset pixel hash. Opening Review and pressing Escape restored keyboard focus. Runs with a hidden window were discarded and repeated.

- **Launch** ends at the first keyboard orbit draw. It includes the client launcher and page load. The service was already listening, Swift compilation was complete and filesystem caches could be warm. The Chromium launcher includes Node and Playwright.
- **Draw** measures the shared CPU renderer during 40 full-resolution right-arrow turns. Each launch drops the first five samples. The interval runs from one draw start to the next. Pointer dragging uses a separate resolution. These timings do not measure input-to-display latency.
- **Memory** sums resident sizes in a single snapshot roughly every 100 ms, then takes the largest complete snapshot in each run. It includes AppKit and the three new WebKit content, GPU and network helpers, or the Chromium browser and its descendants. It excludes the shared Python service, automation driver and detached crash reporters. Shared pages can count multiple times and short peaks can be missed. Treat RSS as a comparative signal.

### Why Power was slow

| Power, median milliseconds per draw | Projection | Triangles | Contact shading | Canvas transfer | Total draw |
| --- | ---: | ---: | ---: | ---: | ---: |
| WebKit, original loops | 6 | 116 | 6 | 1 | 129 |
| WebKit, separated loops | 2 | 11 | 1 | <1 | 16 |
| Chromium, original loops | 1.9 | 13.3 | 7.7 | 0.3 | 24.4 |
| Chromium, separated loops | 2.2 | 13.5 | 7.6 | 0.3 | 24.5 |

One instrumented pair per revision isolated the slowdown to triangle processing. [The renderer](../.agents/skills/mango/scripts/raster.js) now gives projection, triangle drawing and contact shading separate functions and passes the triangle buffers directly. It preserves arithmetic, resolution, depth tests, section cuts and picking. Stage medians need not sum to the whole draw. Setup is included in the total. WebKit reported whole milliseconds. The experiment shows which code change helped, without establishing an internal compiler cause.

### Packaging

[Temporary unsigned macOS packages](../benchmarks/results/desktop-macos-packages.json) shared 492.9 MiB of staged Python 3.12.8, Mango and CAD dependencies. Both used the same wheel as the follow-up timings.

| Client | Client files | Full payload | Compressed .pkg |
| --- | ---: | ---: | ---: |
| Compiled AppKit host using system WebKit | 0.11 MiB | 493.0 MiB | 135.9 MiB |
| Chromium browser bundle | 365.0 MiB | 858.0 MiB | 309.2 MiB |

The [package probe](../tools/desktop_packages.py) imports Mango and build123d from the staged runtime, builds both packages with `pkgbuild`, checks their contents with `pkgutil` and removes them. Payload measures regular file bytes, excluding symlinks. The client comparison uses the study’s Swift executable and the local Chrome for Testing app. It excludes operating system libraries, compilers, benchmark drivers, signing and the future desktop wrapper. These are size probes only. Neither package is installed or distributed.

## Reproduce locally

Use an unlocked Mac with Swift, Node.js, a local Playwright installation with its Chromium browser, uv-managed standalone Python 3.12 and cached dependencies. Set `NODE_PATH` to the directory containing the installed `playwright` module if Node cannot find it. Run from the repository root.

```sh
export UV_OFFLINE=1
study=$(mktemp -d)
node tools/desktop/chromium.cjs --check
uv build --wheel --out-dir "$study/dist"
uv venv --python 3.12 "$study/env"
uv export --frozen --no-hashes --no-emit-project --no-dev --format requirements-txt --output-file "$study/constraints.txt"
wheel=$(find "$study/dist" -name '*.whl')
python="$study/env/bin/python"
uv pip install --python "$python" --constraint "$study/constraints.txt" "$wheel"
project=/path/to/completed/project
"$python" -I tools/desktop_study.py "$project" --wheel "$wheel"
"$python" -I tools/desktop_study.py "$project" --wheel "$wheel" --chromium-first 2
"$python" -I tools/desktop_study.py "$project" --wheel "$wheel" --profile
"$python" -I tools/desktop_study.py "$project" --wheel "$wheel" --memory
"$python" -I tools/desktop_packages.py --wheel "$wheel"
```

Use the same reviewable version, display, power settings and wheel for each pair. Repeat the two launch orders twice for timing and again with `--memory`. Supply the actual Mac display scale to `--chromium-first`. Keep each window visible and avoid starting other WebKit apps. macOS launches WebKit helpers outside the host’s process tree. The sampler excludes existing helpers and rejects duplicate matches or a run without a complete sample.

Use `--inspect` for hands-on exploration and close each window to continue. Use `--engine webkit` or `--engine chromium` to diagnose a single client. Chromium alone can run on a compatible POSIX desktop. The runner checks installed Studio assets against the wheel and serves each window from a fresh read-only loopback session. It passes the private URL over standard input. An invalid comparison exits 1. A single client cannot establish cross-engine parity, and matching images alone cannot establish engineering correctness.

## Next steps

1. **Remaining Mac checks.** Repeat the native checks under a separate OS account and across displays with different scaling. Keep live provider sign-in separate from offline release testing.
2. **Native Linux and Windows builds.** Build and verify the `deb` and `nsis` desktop bundles natively with `tools/build_desktop.py` and `tools/desktop_release.py verify`, and repeat the dense scene, memory and package comparisons natively. Investigate image or focus differences and sustained Power p95 draws over the proposed 33 ms budget. Keep browser Studio available while resolving gaps.
3. **Code signing and notarization.** Sign and notarize macOS (`Developer ID` + Gatekeeper acceptance), sign Windows and Linux artifacts, and re-run `tools/desktop_release.py qualify --require-signed` across all three platforms using the same release wheel.
4. **Release qualification.** Re-run [native qualification](GUIDE.md#qualify-a-software-release) on the same release wheel and reference archives across macOS, Linux and Windows before claiming multi-platform release readiness.
