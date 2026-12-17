# Mango’s design workflow

The terminal and Studio advance the same request in `.mango.json`. The session records what Mango can safely do next. A numbered run records what Mango actually built and checked. Approval names one specific candidate from those runs.

The [Tauri host](../desktop/src/main.rs) opens existing projects or prepares new destinations in a system webview. The [desktop child](../src/mango/desktop.py) serves read-only Studio by default. Choosing **Edit project** or **New design** starts a separate local session bound to the selected folder, reserving a new folder only on submission. See [session boundaries and local checks](DESKTOP.md#session-boundaries) before changing service privileges or process ownership.

## Where to make changes

| Responsibility | Code | Local tests |
| --- | --- | --- |
| Choose the next step, handle cancellation and count replies | [workflow.py](../src/mango/workflow.py) | `test_workflow`, `test_integrity` |
| Prepare a prompt, parse a reply, keep requirements fixed during repair | [design_contract.py](../src/mango/design_contract.py) and [circuit.py](../src/mango/circuit.py) | `test_workflow`, `test_motion`, `test_rotary_holdout` |
| Read sessions, preserve legacy files, lock a project and replace individual files | [project_store.py](../src/mango/project_store.py) | `test_integrity` |
| Save a complete design across several files and resume an interrupted save | [publication.py](../src/mango/publication.py) | `test_integrity`, `test_inspection_cart` |
| Run the build helper and check a candidate against the saved files | [runner.py](../src/mango/runner.py) | `test_runner`, `test_rebuild` |
| Connect a Studio command to a request and recover a completed job | [jobs.py](../src/mango/jobs.py), [design_jobs.py](../src/mango/design_jobs.py) and [doodle_jobs.py](../src/mango/doodle_jobs.py) | `test_jobs`, `test_design_jobs`, `test_doodle_jobs`, `test_studio_jobs` |
| Bind a desktop window to an existing or new project, reopen a CLI checkpoint and preserve draft text | [desktop.py](../src/mango/desktop.py), [desktop_jobs.py](../src/mango/desktop_jobs.py) and [session.rs](../desktop/src/session.rs) | `test_desktop`, `test_desktop_jobs`, `cargo test` |
| Reopen a recent project or draft with its last access mode | [recent.rs](../desktop/src/recent.rs), [store.rs](../desktop/src/recent/store.rs) and [launcher](../desktop/ui/index.html) | [history tests](../desktop/src/recent/tests.rs), `test_desktop_jobs`, [native restart checks](DESKTOP.md#local-acceptance) |
| Reveal the active folder, recover a moved project and optionally copy an unsent revision | [reveal.rs](../desktop/src/reveal.rs), [selection.rs](../desktop/src/selection.rs) and [desktop_jobs.py](../src/mango/desktop_jobs.py) | `cargo test`, `test_desktop`, [moved-project checks](DESKTOP.md#moved-project-checks-m64b) |
| Check desktop sign-in and launch the selected provider’s own login | [providers.py](../src/mango/providers.py), [studio_jobs.py](../src/mango/studio_jobs.py) and [account.js](../src/mango/web/account.js) | `test_providers`, `test_desktop_jobs`, `account.test.mjs` |
| Save native exports without losing a previous copy, then compare them to the approved version | [exports.rs](../desktop/src/exports.rs), [session.rs](../desktop/src/session.rs) and [desktop_native.py](../tools/desktop_native.py) | `cargo test`, `test_desktop_native`, [native acceptance](DESKTOP.md#native-save-checks-m63a) |
| Package the host with its private runtime and compare the installed files with the release wheel | [build_desktop.py](../tools/build_desktop.py), [desktop_installers.py](../tools/desktop_installers.py) and [installer.nsi](../desktop/installer.nsi) | `test_desktop_installers`, [native packaging](DESKTOP.md#native-packaging-and-qualification-m63b) |
| Verify installation, rollback, CLI parity and matching per-platform export reports | [desktop_release.py](../tools/desktop_release.py) and [desktop_qualification.py](../tools/desktop_qualification.py) | `test_desktop_release`, `test_desktop_native` |
| Sign desktop packages, verify the publisher before launch and qualify the final bytes | [desktop_signing.py](../tools/desktop_signing.py), [desktop_trust.py](../tools/desktop_trust.py) and [desktop_qualification.py](../tools/desktop_qualification.py) | `test_desktop_signing`, [offline rehearsal](DESKTOP.md#offline-rehearsal) |
| Carry an approved project and an unsent draft between desktop versions and back | [desktop_upgrade.py](../tools/desktop_upgrade.py), [desktop_native.py](../tools/desktop_native.py) and [desktop_qualification.py](../tools/desktop_qualification.py) | `test_desktop_upgrade`, [upgrade procedure](DESKTOP.md#upgrades-and-rollback-m63d) |
| Check OS registration, launcher exports and removal under a fresh login | [desktop_account.py](../tools/desktop_account.py), [desktop_registration.py](../tools/desktop_registration.py) and [installer.nsi](../desktop/installer.nsi) | `test_desktop_account`, [clean-account procedure](DESKTOP.md#clean-account-installation-m63e) |
| Preserve the drawing scale, camera and focus when moving Studio between displays | [dimensions.js](../src/mango/web/dimensions.js), [displays.rs](../desktop/src/smoke/displays.rs) and [desktop_displays.py](../tools/desktop_displays.py) | `tests/dimensions.test.mjs`, `test_desktop_displays`, [Mac display checks](DESKTOP.md#macos-display-verification-m63f) |
| Submit a build, recover provider state, follow progress and reconnect | [jobs.js](../src/mango/web/jobs.js), [account.js](../src/mango/web/account.js), [composer.js](../src/mango/web/composer.js) and [studio.js](../src/mango/web/studio.js) | `jobs.test.mjs`, `account.test.mjs`, `test_studio_jobs` |
| Load a version and present its result, history and evidence | [review.js](../src/mango/web/review.js), [review-views.js](../src/mango/web/review-views.js) and [studio.js](../src/mango/web/studio.js) | `review.test.mjs`, `review-views.test.mjs`, `test_web_studio` |
| Select parts, control visibility and restore navigation | [inspection.js](../src/mango/web/inspection.js), [part-views.js](../src/mango/web/part-views.js) and [panels.js](../src/mango/web/panels.js) | `inspection.test.mjs` |
| Seek, play and switch between recorded traces | [playback.js](../src/mango/web/playback.js) and [motion.js](../src/mango/web/motion.js) | `playback.test.mjs`, `motion.test.mjs`, `test_motor_playback` |
| Display motion, explain a failure and propose a correction | [playback-view.js](../src/mango/web/playback-view.js) and [diagnosis.js](../src/mango/web/diagnosis.js) | `renderer.test.mjs`, `test_web_studio` |
| Propose, apply and undo a part change | [component-changes.js](../src/mango/web/component-changes.js) and [drive.js](../src/mango/web/drive.js) | `component-changes.test.mjs`, `drive.test.mjs`, `test_board_change`, `test_change_parity` |
| Align two versions and render their geometry | [comparison.js](../src/mango/web/comparison.js), [viewport.js](../src/mango/web/viewport.js) and [raster.js](../.agents/skills/mango/scripts/raster.js) | `component-changes.test.mjs`, `renderer.test.mjs`, `test_offline` |
| Simulate motor loads, feedback faults and controller signals | [dynamics.py](../src/mango/dynamics.py), [plant.py](../src/mango/plant.py) and [replay_io.py](../src/mango/replay_io.py) | `test_plant`, `test_control`, `test_firmware` |
| Generate controller evidence and check it on review or export | [verification.py](../src/mango/verification.py), [evidence.py](../src/mango/evidence.py) and [archive_replay.py](../src/mango/archive_replay.py) | `test_verification`, `test_verification_history`, `test_replay_diff` |

Use the owning module for new code. Existing imports such as `workflow.session` and `workflow.criteria` still work. Keep project storage independent of the workflow, provider processes and UI.

## Follow a request

The CLI calls `workflow.resume`, which takes the project lock. Studio’s job service already owns that lock and calls `resume_locked`. Both paths use the same repair budget and build checks. Approval follows the same locking convention.

Desktop editing uses an in-memory job journal for request retries and progress events. On reopen, `DesktopTransport` restores the current job from the project session and numbered runs. Older terminal requests without an attempt ID use a hash of the saved request and input digests. Opening the editor leaves the request untouched. Only an explicit command advances it. If a process exits after publishing a run, `workflow.recover_run` matches its recorded attempt and verified candidate before completing the conversation. A new request cannot silently replace a paused edit.

| Saved phase | What happens next | Recovery rule |
| --- | --- | --- |
| `design` | Ask for a design or repair. A reply spends one attempt. | A cancelled call preserves the remaining allowance. A rejected reply uses one attempt. |
| `publish` | Apply the saved response and record the generated files Mango owns. | Skip matching files. Stop on a conflicting edit. Resume without asking for a new reply. |
| `build` | Run local CAD and verification on the published files. | A failed build can return to `design` with the diagnostic and remaining attempts. |
| `done` | Show the current result. | A repeated resume of a reviewed or approved candidate only reads its status. |

Doodle uses a separate `demo` phase with bundled inputs. A supported board change on a generated robot starts at `publish` with a prepared response and no provider allowance.

Three details matter when changing this code.

1. **Freeze the plan before checking geometry.** An invalid shape can be useful context for a repair. The repaired design must still meet the original limits. Keep the rejected geometry in memory and out of project files.
2. **Save the response before replacing files.** Each file replacement is atomic. The complete set can be interrupted. Check all intended changes against the recorded digests first and check each pending file again immediately before writing.
3. **Keep prompts out of control flow.** A backend may implement `format_request(*, intent, previous, issue, components)` to prepare its own input for `generate`. The default formatter renders the text contract. The [local benchmark](../tools/local_holdout.py) consumes the diagnostic directly.

## Review a version in Studio

Start in `studio.js` for workspace startup, run changes and coordination between screens. Keep view state in the modules below. The current browser entry point reaches 21 modules, including the lazy-loaded prompt editor. Their imports are acyclic. When adding a module, register it in `STATIC` in [studio.py](../src/mango/studio.py) and in the wheel checks. Offline review embeds its own copy of the shared renderer, so test a newly generated offline page after changing it.

`createJobs` manages one progress stream per workspace. Doodle and the prompt editor supply the UI callbacks. A retry after a lost submission reuses the exact request body. Once the server accepts a command, reconnect through `jobs/session`. Read the job snapshot and subscribe after its sequence number. Stop and resume can reuse a job ID, so callbacks that await a read must check `active()` before changing the screen. On completion, interruption or failure, the controller closes the stream and checks that the session still points to this job.

`createReview` publishes a summary and its geometry together. A failure before CAD opens with the recorded diagnosis alone. When reads overlap, only the latest request can change the review or display an error. Compare the captured summary object with `review.info` after asynchronous work. A run with the same number can be reopened while a request is pending.

Studio creates review and part views together after a version opens or its summary changes. Each captures the same run, model and candidate. Both entry points use the same evidence renderer. Keep check grouping and history ordering in `review-views.js`. Render project text with [elements.js](../src/mango/web/elements.js). A check with a missing requirement belongs under Other checks.

`createInspection` owns selection, part visibility and toolbar controls. Selecting another isolated part keeps the original camera for Show all. Refreshing the same assembly preserves the selection. Switching runs clears it. The viewport owns the meshes and camera.

`createPanels` owns the navigation stack, expanded sections, scroll position and keyboard focus. Playback suspends the panel and receives a function that restores it. Restore expanded sections before focusing a nested check. Switching runs discards the restore function.

`createPlayback` owns the selected trace, elapsed time and animation frame. Switching between ideal and motor traces keeps the time within the new duration. Selecting a diagnosis pauses at its recorded instant, which can fall between samples. `motion.js` computes poses and paths.

`createPlaybackView` reads the saved trace for the open review. Discard a late response if the user closes the panel, opens a different review or starts another read. Only move meshes when the preview has an origin and placement agrees with the recording. Older previews can still show paths. On exit, stop the animation, restore part visibility and camera, then restore focus. Use `diagnosis.js` for both the text beside the timeline and the editable correction.

## Change a component

The part picker and prompt editor use the same catalog matching rules. A match opens a proposal. Only the confirmation submits a change against the displayed candidate. The server rechecks the proposal and original requirements before rebuilding. Keep the job token, retry logic and progress stream in the workspace and `createJobs`.

| Workspace | State owner | Recovery |
| --- | --- | --- |
| Doodle Drive | `createDriveChanges` owns the catalog, pending change and most recent result. | Keep the base run visible through Stop and Resume. Check the run, candidate and part numbers before comparing. If a rebuild failed before creating a run, use the server's saved Undo candidate. |
| Prompt design | `createBoardChanges` owns the driver slots and reversible job. | Resolve a request against the focused slot or ask which driver to change. Recheck the slot and candidate at confirmation. Clear a draft only when the accepted change answers it. Undo preserves the draft. |

`createComparison` aligns the same part ID in both runs. Use STEP bounds when both runs have them. Otherwise label both measurements as mesh estimates. Fit the pair once so toggling Before and After preserves scale and orientation. Closing the dialog invalidates pending reads and releases the meshes.

## Check Studio locally

Check these transitions locally before changing how Studio opens a result.

1. Stop a build, resume it and reload during the build. The same job should reach review once. Reopen a failed design and check that a correction still targets the failing part.
2. Open Review and play motion. Focus the timeline, press Page Up to visit the next mark, then Shift+Right to advance one sample. Escape should return focus to Play motion.
3. Open History and switch versions. The selected row, title and model should agree. In Explore parts, select a part and press Escape. Focus should return to its row.
4. Isolate a part, return to the list and select a hidden part. Only the new selection should be visible. Show all should restore the original camera.
5. On a failed run, open a part's Technical details, choose a motion check and show its first failure. Press Escape twice. The check should have focus in the expanded section, with the inspection toolbar visible.
6. On Doodle Drive, swap a driver, reload and compare both versions. Toggle the part, close and reopen the dialog, then undo. Check the original part number and wiring on the restored run.
7. On a generated cart, request a smaller driver. Confirm the proposed change, type a different edit, reload and undo. The edit should still be there. A request with additional constraints must retain those constraints.

### Rendering performance

The viewport owns a buffer for identifying the part under the pointer. Playback, the comparison dialog and offline review skip that buffer. Interactive frames clear old part IDs before reuse. The shared renderer reuses color, depth and projected vertex storage while moving. The viewport drops this storage on the idle redraw or when a new model loads.

#### Dense assemblies in Chrome

Profile a fresh orbit, play the entire saved motion, then orbit again. That order matters. In the original renderer, path overlays passed ordinary arrays through the same projection loop that handled typed mesh buffers. Orbiting became slower after playing a trace. The renderer now uses two reusable typed endpoints for a trail and skips lighting a triangle when its screen bounds contain no pixel center. It still draws small features that cover even one sample.

The viewport batches redraws. In `playback.js`, queue the paint before requesting the next clock tick. Otherwise the next tick can replace the pending pose. Check this ordering with `tests/playback.test.mjs` when changing either animation loop.

The following local comparison used Chrome at 1280 × 800 on the same Mac, with Doodle Power, 11 visible parts and 288,439 triangular faces. Both versions played the same 8.19-second motor trace. Each cell gives the median of three runs. Draw time covers `window.raster`. The interval measures time between draw starts, which includes browser scheduling.

| Action | Draw p50 / p95 at `bba7b60` | Draw p50 / p95 after | Median interval before → after |
| --- | ---: | ---: | ---: |
| Orbit after opening | 13.9 / 15.7 ms | 11.9 / 13.0 ms | 16.7 → 16.7 ms |
| Play motor trace | 31.6 / 32.2 ms | 10.5 / 11.4 ms | 33.5 → 16.7 ms |
| Orbit after playback | 32.5 / 33.6 ms | 12.0 / 13.2 ms | 49.4 → 16.7 ms |

The median number of moving frames drawn during the trace rose from 239 to 492. The moving canvas stayed at 1024 × 595 for playback and 1024 × 530 for orbit. Direct screen readbacks varied between repeats. Rendering both implementations into matching 2D contexts with `willReadFrequently` enabled produced identical color and part ID buffers at 0%, 12%, 34%, 65%, 85% and 100% of the trace. These are local observations. Use them to investigate regressions on comparable equipment.

To repeat the timing study, open a local Studio result in Chrome with Playwright CLI. Resize to 1280 × 800. Run the [browser profiler](../tools/profile_studio_browser.js) once on the result, once with the motor trace paused and once again after closing playback and Review. Keep the same tab open throughout.

```sh
playwright-cli run-code --filename tools/profile_studio_browser.js
```

Each invocation performs three 90-step drags or three complete replays. It excludes the first ten samples from the timing percentiles and skips idle redraws. Check the output for the expected face count and number of posed parts. Older previews can replay a path with zero moving parts.

#### Buffer reuse and CPU measurements

The earlier local review compared `7b3107e` with `bba7b60` on the same Mac. Each timing is the median of three runs. The small assembly played at the same cadence with less allocation. The larger assembly used about 48% less time per median draw.

| Measurement | Before | After |
| --- | ---: | ---: |
| Chrome, Doodle with 17,899 faces, median / p95 draw | 7.7 / 8.6 ms | 7.7 / 8.6 ms |
| Median time between moving frames | 33.3 ms | 33.4 ms |
| Canvas width and height writes across 72 moving frames | 144 | 2 |
| Cumulative new part ID buffers over those frames | 167.3 MiB | 0 MiB |
| Node, Doodle Power with 288,143 faces, median / p95 draw | 39.17 / 56.01 ms | 20.35 / 28.21 ms |

For the browser check, open the same run in Chrome at 1280 × 800. Focus the timeline, press Home and start playback. Time calls to `window.raster` on the main canvas. The moving canvas was 1024 × 595. Skip the first ten frames and time the next sixty. Count canvas size writes and sum the byte lengths of newly allocated part ID arrays across all 72 frames. Peak memory was outside the scope of this measurement. In a separate paused run, canvas pixels matched at Home, Page Up, Shift+Right, Page Up and End.

For an isolated CPU comparison, run the [local profiler](../tools/profile_studio.mjs) on the **same preview file** in each checkout. For older revisions, copy the profiler into their `tools/` directory first.

```sh
node tools/profile_studio.mjs /path/to/project/runs/002/preview.html
```

The profiler reads embedded model JSON and runs the checkout's renderer. It hashes every image and part ID buffer across 30 camera positions with poses, selection and section cuts. It excludes six warmup frames from timing. Compare the hashes first. They matched in all six runs. This measures CPU drawing only. Use the browser check above to include scheduling and overlays.

## Reproduce a controller study

The [ideal replay](../src/mango/control_replay.py) and the motor simulation share encoder fault handling and trace formatting. The motor simulation integrates mass, friction and wheel motion. Each case carries its own inertia and drag so direct replay, the half-step check and firmware testing use the same load. Firmware testing feeds the simulated readings into the compiled controller.

`verification.stage` writes evidence before the outer manifest is sealed. Project and archive readers check file bytes against that manifest, then use `evidence.check_records` to validate the input identity, traces, motor model, firmware records and verdicts. Each motor case needs both a controller trace and a world trace. Checking an existing record requires no compiler. Explicit archive replay recomputes the simulation and compares its outputs with the saved records.

## Check a change locally

```sh
uv run --frozen python tools/parallel_tests.py -j 2 test_integrity test_workflow test_design_jobs
node --test tests/*.test.mjs
uv run --frozen python tools/parallel_tests.py -j 2 test_studio_jobs test_web_studio test_motor_playback test_smoke
uv run --frozen python tools/parallel_tests.py -j 2 test_plant test_verification test_verification_history
```

For save or recovery changes, start with `test_integrity.InterruptionTests`. It interrupts a request before and after each write, resumes it and checks the inputs seen by every build. For new runtime modules, update `WHEEL_REQUIRED` in [smoke.py](../tools/smoke.py) and test an installed wheel using the [contributor instructions](GUIDE.md#contribute).
