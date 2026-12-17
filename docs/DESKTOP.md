# Desktop architecture

**Use a thin desktop host with the operating system’s webview and a packaged local Mango service.** Desktop and browser share the Studio UI and renderer. Both use the same project format and verification code as the terminal. Browser Studio stays available independently.

M6.1 selected this architecture on 15 December 2026. On the test Mac, separating the renderer’s inner loops cut the dense assembly’s median WebKit draw from 128 ms to 16 ms. The system webview also used less resident memory and saved 173 MiB in the test installer. Bundling Chromium would give us more control over browser versions, at a substantial cost on this machine.

## Open or create a project on macOS

Open **Mango.app**. If you have worked here before, **Continue** reopens your latest design or draft. **Review** reopens a project you last viewed read-only. Neither action submits a request or resumes a paused build. For another project, choose **File → Open Recent**.

Choose **Review project folder** (⌘O) to inspect a recorded build or failure, orbit the model and play saved motion offline. To open `plan.json` directly, choose **File → Open Project File…** (⇧⌘O). This also appears on the launcher when there is no recent project.

**New design…** (⌘N) asks where to save the project and opens a prompt. Mango saves draft text separately and leaves the destination untouched until it accepts a request. It reserves the folder atomically so two windows cannot claim the same destination. Once created, the folder is an ordinary Mango project that reopens identically in the CLI.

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

### Manage recent projects

Mango remembers up to six folders and how you opened them. A new design joins the list when you switch projects or quit with a saved draft or checkpoint. Closing an empty prompt leaves the list alone. The launcher prioritizes projects it can open now.

**File → Open Recent → Clear Recent** removes the list for this login. It leaves projects, drafts and exports in place. The list lives in `~/.mango/desktop/recent-v1.json` and contains folder paths and access modes only.

### Find a project on disk

With a project open, choose **File → Show in Finder** on macOS, **Show in File Explorer** on Windows or **Show in File Manager** on Linux. The command is unavailable while a new design has no folder.

If you moved or renamed a project, choose **File → Open Recent → Find** beside its old name. If all recent folders are missing, **Find** also appears on the launcher.

1. Choose the project's new folder. If a drive is disconnected, you can cancel and reconnect it instead. Mango keeps the old shortcut until the new location opens successfully.
2. Mango reopens the project in its previous mode. Review stays read-only. If the editor has an unsent draft under the old name, choose **Copy Draft** or **Open Without Copying**. The original text stays in place. A draft already at the new location takes priority.
3. Check the model or saved request before resuming work. Opening the folder does not submit a request. If you cancel or the selected project is unavailable, the current session stays open.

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
| Before creating the first design | Choose the **Draft** in **Open Recent**. If absent, choose **New design…** and select the same parent folder and name. |
| While drafting a revision | Choose **Continue** or use **Edit project…** to reopen the same folder. |
| After Mango accepted a request | Reopen with **Edit project…**. Check the saved request above **Resume**. A saved reply can finish building offline. |

Unsent text is stored under `~/.mango/desktop/drafts/` by project path. Moving the project changes its draft key. An accepted prompt moves into project history. Account details stay with the provider. Reconfirm reference measurements after restarting.

## Build and run from a checkout

For macOS use Rust 1.92 or newer, Xcode Command Line Tools, a uv-managed standalone Python 3.12 and Tauri CLI 2. The reference build used Tauri 2.13.1 on Apple silicon. The following setup needs a connection on an empty machine. For an offline test, skip setup and use a prepared host.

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

If `cargo tauri` is installed, omit `--tauri` and its path. For an offline Mac build add `--offline` to skip trust assessment. Omit the wheel and source archive only for one-off development builds. For release tests, build **one wheel** and copy the same bytes to every host. The helper checks the Python, Cargo and Tauri versions, installs locked dependencies from cache and compares installed Mango files against the wheel. It probes the host executable and loads Mango, build123d and Pillow using the private interpreter.

See [native packaging](#native-packaging-and-qualification-m63b) for Debian and Windows. The helper chooses the host format automatically. `--bundles` can require a particular format for a build script.

For development, the debug binary can use the checkout’s `.venv`. The packaged release always uses its own interpreter. Run either command below with a project path to bypass the picker.

```sh
cargo run --offline --locked --manifest-path desktop/Cargo.toml -- /path/to/project
desktop/target/release/bundle/macos/Mango.app/Contents/MacOS/mango-desktop /path/to/project/plan.json
desktop/target/release/bundle/macos/Mango.app/Contents/MacOS/mango-desktop --edit /path/to/project
desktop/target/release/bundle/macos/Mango.app/Contents/MacOS/mango-desktop --new /path/to/new-project
desktop/target/release/bundle/macos/Mango.app/Contents/MacOS/mango-desktop --version
```

### Session boundaries

- The [host](../desktop/src/main.rs) starts with a bundled launcher. Its links request native pickers or the latest available [recent project](../desktop/src/recent.rs). The launcher receives one text label and a temporary identifier. The host rechecks that entry against the [local list](../desktop/src/recent/store.rs) before opening a fresh session. Page code cannot supply a filesystem path or promote a review window to editing. The host registers no commands or remote [Tauri capabilities](https://v2.tauri.app/security/capabilities/).
- For a new project the host requests one creation acknowledgement on the private pipe. Only successful job admission sends it. The host also requires a saved project state before recording Edit access. This keeps a second composer from adopting a folder claimed by the first.
- [Folder reveal](../desktop/src/reveal.rs) checks the active directory against an open filesystem handle before passing one literal path to the file manager. [Recovery](../desktop/src/selection.rs) requires an explicit folder selection. An approved draft copy sends a slot identifier and content digest over the private pipe. The editor checks for changed text and competing writes under both draft locks. No Studio route can request this operation.
- The [session](../desktop/src/session.rs) starts a child with isolated Python imports and bytecode writes disabled. It sends the selected absolute path over stdin and accepts only a bounded, canonical loopback URL over stdout. The startup timeout is 15 seconds. The session address stays out of process arguments and logs.
- The [child](../src/mango/desktop.py) starts a fresh [Studio server](../src/mango/studio.py) for that project. It binds to IPv4 loopback on an ephemeral port, uses a random 192-bit path token and validates Host and Origin. It serves recorded artifacts through existing integrity checks. Plain path requests expose no job endpoints.
- Only an explicit edit or create request attaches the [desktop job service](../src/mango/desktop_jobs.py). Each session has its own write token and in-memory event journal. New destinations are validated without creating directories until submission, when `mkdir(exist_ok=False)` reserves the folder atomically. The project owns the durable checkpoint, conversation, candidates, evidence and archives. The CLI and desktop use the same writer lock. Every change rechecks the candidate or saved request under that lock. Provider login launches only the project's verified CLI command in the user's own terminal without capturing credentials or writing account state to disk or browser storage.
- The private webview permits navigation to the current session root and known artifact downloads, prompting with a native Save dialog that rejects paths inside the active project folder. It denies new windows. The old service stays available until the replacement starts. Closing its control pipe requests shutdown. After two seconds the host terminates and reaps only its own unresponsive child. If a running service exits unexpectedly, Mango returns to the launcher.

### Local acceptance

```sh
cargo test --offline --locked --manifest-path desktop/Cargo.toml
cargo clippy --offline --locked --manifest-path desktop/Cargo.toml --all-targets --all-features -- -D warnings
.venv/bin/python tools/parallel_tests.py -j 3 test_desktop test_desktop_jobs test_desktop_release test_desktop_installers test_desktop_native test_desktop_signing test_desktop_upgrade test_desktop_account test_desktop_displays test_desktop_study
cargo run --offline --locked --manifest-path desktop/Cargo.toml --features smoke -- /path/to/power --edit /path/to/power /path/to/cart
```

For the restart check, use an isolated home and a copy of an editable project. Build the debug host with `--features smoke` first. Run the host once with the project's `plan.json`, then with `--continue`. Repeat with `--edit PROJECT` followed by `--edit --continue`. For a saved, unsubmitted draft, run `--new DESTINATION` then `--new --continue` using the same profile. The second launch clicks the actual launcher link, checks four visible actions and verifies the mode. Draft recovery must show saved text with no project folder created. The smoke flags only apply to the debug test host.

### Moved-project checks (M6.4B)

Use a disposable home, a single recent project and a copy of an approved fixture. Keep the original fixture unchanged. Use the current desktop service for draft copying.

| Check | Expected result |
| --- | --- |
| Open a project for review, quit, rename its folder, then run the smoke host with `--recover NEW_FOLDER`. Restart with `--continue`. | The launcher offers Find. Both launches show the same model read-only and the list has one updated entry. |
| Save a revision draft, quit, move the project and run `--edit --recover-copy NEW_FOLDER`. Repeat another move with `--edit --recover NEW_FOLDER`. | The first move restores the text. The second leaves the destination empty. Original drafts and project files remain intact. |
| Keep another project open. Cancel the picker, pick an invalid project, then try a busy editor. | The current session and shortcut survive each attempt. No job is submitted. |
| Open a folder containing spaces and Unicode. Reveal it, then move it and replace the original with a link. | The first action identifies the actual project directory. The second refuses the replacement. |

The debug host substitutes the two picker responses for the recovery flags. Check the actual picker, cancellation and file manager separately on each operating system. Compare the approved archive and project contents before and after. Ignore the writer lock's process ID.

### Per-platform release verification (M6.3)

Use a new folder outside the checkout. The [release verifier](../tools/desktop_release.py) starts its own loopback service with a local fixture executable and a disposable home. It checks nine steps.

1. Install the verified app into a private directory. Check that the native executable and its private Python package both match the release version.
2. Create and approve a project under a deep Unicode path. Record the run manifest, STEP, ZIP and offline HTML hashes. Check that the installed app stayed unchanged.
3. Swap in a verified copy. Unsigned builds use a marker. Signed builds preserve the seal and track which directory is active.
4. Reject a tampered update before the swap.
5. Recover automatically from a simulated startup failure after the swap.
6. Roll back explicitly and reopen the original project.
7. Remove the app and confirm the approved archive survived.
8. Install the same wheel into an isolated CLI environment. Reopen the project and verify its approval and archive.
9. Serve the same candidate in browser Studio after desktop removal.

The update checks exercise Mango’s private copy and rollback logic. A real package-manager upgrade from a previously shipped version remains a separate release test. Keep the default `desktop-release-report.json` beside the approved fixture for the [native Save checks](#native-save-checks-m63a).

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
.venv/bin/python -IB tools/desktop_release.py verify --offline "$app" "$app.release.json" \
  /tmp/mango-dist/mango_robotics-0.3.0-py3-none-any.whl --workdir "$work"
.venv/bin/python -IB tools/desktop_native.py "$app" "$work"
```

1. Cancel **New Design** once. Choose the printed destination on the second try. The blank composer should show **Set up**. If it names a provider, quit and check the test session. Leave the prompt empty.
2. Cancel **Edit Project** once. Reopen the printed `Robot` folder for editing. Choose **Files** in the approved design.
3. Cancel a ZIP save. Try saving inside `Robot`. Dismiss the warning and check that **Files** remains available.
4. In the printed `exports` directory, replace the disposable ZIP and save the offline review and STEP model. Keep the suggested names. Quit Mango.

The checker compares each export against a fresh service reading the approved run, checks for extra files, and verifies the app bundle again. It prints the path to `native-exports.json` on success. Record picker behavior separately. File hashes alone cannot show how a dialog responded.

The [native handler](../desktop/src/exports.rs) stages each transfer in a private directory on the destination volume. It checks the original file’s metadata before replacing it. New files use a hard link to avoid overwriting a file created during the download. Use a local volume with hard-link support. A forced process termination can leave a hidden `.mango-export-*` directory. Normal quit, canceled transfers and failed writes clean up the staged file.

### Native packaging and qualification (M6.3B)

**Release blocked.** The [offline macOS arm64 run](../benchmarks/results/desktop-macos-m63b.json) passed all nine lifecycle steps using the existing 0.3.0 app. Reopening approved candidate `001-7b1551c26875` in a fresh packaged service reproduced the STEP, HTML and ZIP checksums. The earlier picker test belongs to a different candidate. This run still needs its own picker test. Linux and Windows have simulated packaging tests only.

| Host | Local prerequisites | Artifact and installed layout |
| --- | --- | --- |
| macOS | Prepared Mac toolchain above | `Mango.app` with `Contents/MacOS/mango-desktop` and `Contents/Resources/runtime` |
| Debian-compatible Linux | C/C++ build tools, pkg-config, GTK 3 and WebKitGTK 4.1 development files, local `dpkg-deb` | `bundle/deb/mango-desktop_VERSION_ARCH.deb` installs `usr/bin/mango-desktop` and `usr/lib/Mango/runtime` |
| Windows | MSVC build tools, Windows SDK, NSIS 3 with `makensis` on PATH and WebView2 already installed | `bundle/nsis/Mango_VERSION_ARCH-setup.exe` installs `mango-desktop.exe`, `runtime` and `Uninstall.exe` for the current user |

Use the same checkout, a native Rust toolchain, a managed Python 3.12 environment and populated Cargo and uv caches on each host. Disconnect external networking and allow loopback. Copy the wheel into `dist/`. Build from the checkout root. The Linux and Windows paths use locked offline Cargo and local packaging tools. No WebView bootstrapper runs. A missing dependency stops the build.

Linux example for amd64

```sh
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never CARGO_NET_OFFLINE=true
wheel=dist/mango_robotics-0.3.0-py3-none-any.whl
python=.venv/bin/python
"$python" -IB tools/build_desktop.py --offline --wheel "$wheel" --bundles deb
app=desktop/target/release/bundle/deb/mango-desktop_0.3.0_amd64.deb
work=$(mktemp -d)
"$python" -IB tools/desktop_release.py verify --offline "$app" "$app.release.json" "$wheel" --workdir "$work"
"$python" -IB tools/desktop_native.py "$app" "$work"
```

Windows example for amd64 in PowerShell

```powershell
$env:UV_OFFLINE = "1"
$env:UV_PYTHON_DOWNLOADS = "never"
$env:CARGO_NET_OFFLINE = "true"
$wheel = "dist/mango_robotics-0.3.0-py3-none-any.whl"
$python = ".venv/Scripts/python.exe"
& $python -IB tools/build_desktop.py --offline --wheel $wheel --bundles nsis
if ($LASTEXITCODE) { throw "Package build failed" }
$app = "desktop/target/release/bundle/nsis/Mango_0.3.0_amd64-setup.exe"
$work = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
& $python -IB tools/desktop_release.py verify --offline $app "$app.release.json" $wheel --workdir $work
if ($LASTEXITCODE) { throw "Release verification failed" }
& $python -IB tools/desktop_native.py $app $work
```

Use the exact file printed by the build helper. For arm64 the installer name ends in `arm64.deb` or `arm64-setup.exe`. Keep the adjacent `.release.json` from a trusted build. A checksum cannot authenticate a replacement installer and manifest supplied together.

The [installer helper](../tools/desktop_installers.py) extracts Debian packages under a temporary prefix without running maintainer scripts or changing the package database. On Windows it runs the [per-user installer](../desktop/installer.nsi) silently in a new folder, runs the uninstaller and checks for leftovers. Both protocols compare installed files with the staged application, then check them again against the release manifest during verification. The interactive command repeats installation and opens the [picker exercise](#native-save-checks-m63a). Keep the lifecycle and native reports together for each host.

Run the [qualification check](../tools/desktop_qualification.py) against all six reports after copying them into one evidence directory. The following example is for development. For signed distribution, follow the [publisher checks](#distribution-checks) and [upgrade procedure](#upgrades-and-rollback-m63d).

```sh
.venv/bin/python -IB tools/desktop_release.py qualify \
  mac/desktop-release-report.json linux/desktop-release-report.json windows/desktop-release-report.json \
  --native mac/native-exports.json --native linux/native-exports.json --native windows/native-exports.json \
  --wheel dist/mango_robotics-0.3.0-py3-none-any.whl
```

Exit code 1 means blocked. Every OS needs one complete lifecycle and its own matching native report. Version and wheel must agree across hosts. The installed payload, installer, architecture, candidate and three export digests must agree within each host. Earlier reports without the new checksums remain readable and need a rerun.

Before distribution, run the [clean-account check](#clean-account-installation-m63e) on each host. Repeat the dense scene and mixed-display tests and collect signing evidence separately.

### Signing and release readiness (M6.3C)

**Distribution remains blocked.** A [local macOS rehearsal](../benchmarks/results/desktop-macos-m63c.json) signed a disposable copy of the existing arm64 app. All 323 native runtime files and the app seal verified. The sealed copy passed nine lifecycle steps. Changing a packaged Python file broke the seal and prevented launch. This run used no publisher credentials, timestamps, notarization or picker dialogs. The original build came from a dirty checkout.

#### Offline rehearsal

Use a prepared Mac with the wheel and Tauri CLI from the [local build](#build-and-run-from-a-checkout). Run in a disposable checkout if you need to preserve an existing build. Keep external networking disconnected and loopback available.

```sh
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never CARGO_NET_OFFLINE=true
wheel=dist/mango_robotics-0.3.0-py3-none-any.whl
app=desktop/target/release/bundle/macos/Mango.app
work=$(mktemp -d)
.venv/bin/python -IB tools/build_desktop.py --offline --ad-hoc --wheel "$wheel" \
  --tauri .local-tools/tauri/node_modules/.bin/tauri
.venv/bin/python -IB tools/desktop_release.py verify --offline "$app" "$app.release.json" \
  "$wheel" --workdir "$work"
.venv/bin/python -IB tools/desktop_release.py qualify "$work/desktop-release-report.json" \
  --wheel "$wheel" --require-signed
```

Expect the last command to exit 1. The [signing helper](../tools/desktop_signing.py) signs native libraries and the interpreter before sealing the app. Ad-hoc signing uses `--timestamp=none`. Offline mode disables Mac and Windows distribution trust checks. The local tests exercise detached signatures with disposable Ed25519 keys and simulate Apple and Windows service responses.

#### Publisher policy

Keep a trusted JSON file outside the artifact directory. Get the public identifiers from the release owner independently of the package and reports. The keys below are case sensitive. A build host needs its own entry. Final qualification needs all three.

| JSON key | Public value | Build options in addition to `--wheel` and `--sign-with POLICY` |
| --- | --- | --- |
| `Darwin` | Ten-character Apple Team ID | `--apple-identity CERTIFICATE_FINGERPRINT --notary-profile PROFILE --allow-online` |
| `Windows` | 40 uppercase hex digits of the certificate thumbprint | `--windows-timestamp HTTPS_URL --allow-online` |
| `Linux` | OpenSSH public key in the form `ssh-ed25519 BASE64` without a comment | `--linux-key PATH --offline` |

Keep private keys, passphrases, account credentials and signing profiles out of the repository and reports. The Mac certificate selector is a 40-digit hexadecimal fingerprint in Keychain. The notary profile is the name of an existing Keychain entry. The Windows thumbprint selects the certificate in the local store. Both the file digest and the timestamp digest use SHA-256.

#### Distribution checks

1. Build one wheel from a clean revision. Use the same wheel and commit on each native host. The build disables automatic Tauri signing. Only request online operations during an authorized release.
2. On macOS, the online path checks the Developer ID team, app identifier, secure timestamp and hardened runtime before uploading a temporary ZIP to Apple. Only an accepted submission proceeds to stapling. The final app must pass strict signature verification, ticket validation and Gatekeeper assessment. Rebuild the manifest after signing and stapling.
3. On Windows, prepare SignTool, PowerShell and NSIS with `!uninstfinalize` support. Sign the host, uninstaller and setup executable with the same certificate. Verify the installer before it runs and both installed executables before launching Mango. Missing timestamps and unexpected certificate thumbprints block the release.
4. On Linux, keep the detached `.deb.sig` beside the package. OpenSSH verifies the exact package bytes using the pinned public key and the `mango-desktop-release` namespace before extraction. APT repository signing is outside this check.
5. Repeat the lifecycle and native Save checks with `--trust POLICY` on **both** commands. Keep `--offline` on Linux. Mac and Windows require a separate connected release session for trust assessment. Preserve the complete evidence pair from each host.
6. Collect [clean-account evidence](#clean-account-installation-m63e) and the [Mac display round trip](#macos-display-verification-m63f), then run [signed qualification](#upgrades-and-rollback-m63d). Require `distribution_ready: true`, a clean shared revision and three passing signatures. The check compares trusted local reports offline. It cannot authenticate reports supplied by an untrusted party. Keep signed artifacts, policy, wheels, manifests, approved fixtures and reports together in the release record.

### Upgrades and rollback (M6.3D)

The nine-step lifecycle swaps copies of one build. The [upgrade check](../tools/desktop_upgrade.py) opens a copy of a previously approved project with two distinct builds on the same OS and architecture. Use this before shipping an update. Keep the old workspace from `verify`, including `desktop-release-report.json` and `Projects/`. Keep each app or installer beside its own `.release.json` in a separate directory.

For an offline rehearsal, set `previous` and `target` to the two artifact paths, and `old_work` to the previous verification workspace. Choose a fresh output path outside those directories.

```sh
.venv/bin/python -IB tools/desktop_upgrade.py "$previous" "$target" "$old_work" \
  --offline --report upgrade.json
```

The check uses a private application directory and a disposable home. It never submits a prompt. Each restart opens a fresh packaged service and checks the approved candidate, STEP and ZIP bytes, and every project file except the process ID in `.mango/lock`. The service must still return a nonempty offline HTML export. Its viewer may change between versions.

| Checkpoint | Expected result |
| --- | --- |
| Baseline | The previous app opens the approved project and saves an unsent multiline draft. |
| Automatic rollback | The new executable passes its version check. A deliberate failure restores the original directory and draft. An unexpected startup error fails the check. |
| Upgrade | The new version reads the draft and saves an edit. |
| Manual rollback | The previous version reads the edit. |
| Reinstall the update | The new version recovers the same edit from disk. |
| Uninstall | The app, backup and receipt are gone. The project and draft files remain intact. |

For distribution, repeat on each native host with `--trust "$policy"` for both versions. Retain `--offline` on Linux. Mac and Windows require an authorized connected session for distribution trust checks. Supply one upgrade report per OS and the original previous wheel to the offline audit.

```sh
.venv/bin/python -IB tools/desktop_release.py qualify \
  mac/desktop-release-report.json linux/desktop-release-report.json windows/desktop-release-report.json \
  --native mac/native-exports.json --native linux/native-exports.json --native windows/native-exports.json \
  --account mac/account.json --account linux/account.json --account windows/account.json \
  --mac-displays mac/displays.json \
  --wheel "$wheel" --require-signed --trust "$policy" \
  --previous-wheel "$previous_wheel" \
  --upgrade mac/upgrade.json --upgrade linux/upgrade.json --upgrade windows/upgrade.json
```

Only for the first public desktop release, replace `--previous-wheel` and all `--upgrade` arguments with `--first-release`. The audit records `first-release` separately from a passed upgrade. Missing, mixed or stale evidence blocks subsequent releases. A failed rehearsal writes no report.

**Local result.** The [Mac upgrade rehearsal](../benchmarks/results/desktop-macos-m63d.json) passed from 0.3.0 to a temporary 0.3.1 [test build](../benchmarks/results/desktop-macos-m63d-fixture.json). Both used ad-hoc seals and the same application code. The test build changed version metadata only. Mango remains at 0.3.0. Repeat with shipped artifacts and test real package-manager upgrades under clean accounts before claiming compatibility.

### Clean-account installation (M6.3E)

**Distribution remains blocked.** A [private macOS rehearsal](../benchmarks/results/desktop-macos-m63e.json) reproduced the three approved exports and preserved the project after removal. The Linux and Windows registration checks have simulated test coverage. All three operating systems still need a real clean-account run.

Use a disposable machine or VM snapshot with a fresh desktop login. Keep the machine disconnected except for loopback. Prepare dependencies, including WebView2 on Windows, before the run. Transfer the trusted artifact, adjacent `.release.json` and complete `verify` workspace to local storage. Retain the original report and approved project together. Build and verify on the same OS and architecture. Use the matching checkout and Python 3.12.

Start the [account verifier](../tools/desktop_account.py) **before installing** the application. Use a non-elevated terminal in the real login. Leave the home and application data folders at their defaults. The `--offline` flag confirms the machine is disconnected. It does not change the OS network configuration.

```sh
.venv/bin/python -IB tools/desktop_account.py "$app" "$work" --offline --report account.json
```

```powershell
& .venv/Scripts/python.exe -IB tools/desktop_account.py $app $work --offline --report account.json
if ($LASTEXITCODE) { throw "Account verification failed" }
```

The tool checks the artifact, rejects an existing installation or Mango profile and pauses while the operator installs the app. Use a separate terminal for any steps that need administrative rights. The tool never requests a password.

| Host | Install and launch | Remove when prompted |
| --- | --- | --- |
| Debian-compatible Linux | Run `sudo dpkg --install "$app"` with dependencies already present. Open Mango from the applications menu. | Run `sudo dpkg --purge mango-desktop` on the disposable host. |
| Windows | Run the NSIS installer interactively in the default folder. Open Mango from Start. Silent private installs skip registration. | Remove Mango through Settings → Apps → Installed apps. Wait for the uninstaller to exit. |
| macOS | Copy the verified app to `/Applications`. Open it from Applications. | Move only the test app out of Applications. |

The [registration checks](../tools/desktop_registration.py) inspect dpkg status, ownership and launcher resolution on Linux, the per-user uninstall entry and shortcut target on Windows, and app metadata on macOS. They compare installed bytes against the release manifest and run the native version and private CAD checks. On Linux only Mango's private library, executable, icon and desktop file enter the inventory.

1. In the installed app choose **Edit Project** and open the disposable folder printed by the verifier. Leave the design unchanged. Sign-in and prompt submission are unnecessary.
2. Save the ZIP, offline HTML and STEP in the printed export folder using the suggested names. Quit Mango. Resume verification in the terminal.
3. Remove the app only when prompted. The verifier checks that registration and application files are gone and the approved project and all exports survived. It writes a new report only after success. If interrupted, discard the machine snapshot or remove the test install manually.
4. Retain the report with that host's original lifecycle and native Save reports. The [distribution audit](#upgrades-and-rollback-m63d) checks all three account reports even for the first release. Repeating the lifecycle creates a new candidate and requires fresh evidence.

For an automated check of a development build, add `--rehearse` and use a different output file. This exercises a private install, the packaged service and removal without changing system registration. Its `private-prefix` scope cannot satisfy `--account`. A real package-manager update from a previously shipped version remains a separate acceptance test.

### macOS display verification (M6.3F)

Start with the [readiness check](../tools/desktop_displays.py) on a disconnected Mac with local Swift and cached Cargo dependencies. It reads the current login and screen configuration without changing settings. The account and display checks can run separately. Use the same verified app and lifecycle workspace for both.

```sh
.venv/bin/python -IB tools/desktop_displays.py --offline --preflight
```

For [installation acceptance](#clean-account-installation-m63e), use a fresh login with no previous Mango data. Keep the existing profile intact. Run the account check against the original app artifact, then install its copy into Applications when prompted.

For the display check, unlock the Mac and connect a second display in extended mode. The two reported backing scales must differ. Each display needs room for a 1024 × 640 point window and its title bar. Set `app` to the verified `Mango.app` path and `work` to the directory containing its `desktop-release-report.json` and `Projects/`.

```sh
.venv/bin/python -IB tools/desktop_displays.py --offline "$app" "$work" --report displays.json
```

Keep Studio visible and let the window move without interacting. The [instrumented Tauri host](../desktop/src/smoke/displays.rs) uses the packaged Python runtime with a temporary home and a copy of the approved project. It orbits the model, opens Dimensions, chooses Front, moves the same window to the other screen and returns. The [measurement script](../tools/desktop/display.js) checks the drawing resolution, camera, selected projection and keyboard focus. It resets the model and compares the pixels with the original view. The shipping host contains no test driver.

On a single display, add `--rehearse` and use a separate output filename. This mode needs Node.js and an existing local Playwright Chromium installation. It resizes the native window and separately emulates 2× → 1× → 2× in one Chromium page. When macOS is locked the native check records only window geometry. The release audit rejects rehearsals, hidden views, mismatched candidates and stale drawing pixels.

**Local evidence.** The [new macOS build](../benchmarks/results/desktop-macos-m63f.json) passed all nine lifecycle steps. The [private install](../benchmarks/results/desktop-macos-m63f-account.json) preserved candidate `001-d688e09552fc`. In the [display rehearsal](../benchmarks/results/desktop-macos-m63f-displays.json), the visible native window resized from 1024 × 640 to 800 × 560 points and back on one 2× display. WebKit restored the original pixels and focus. Separately, Chromium kept the same 746 × 371 CSS drawing while its backing pixels changed from 1492 × 742 to 746 × 371 and back. A fresh OS login and a physical mixed-display run remain outstanding.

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
3. **Code signing and notarization.** Run the [distribution checks](#distribution-checks) with real publisher identities. Collect fresh paired reports and run signed qualification against the independent policy.
4. **Release qualification.** Re-run [native qualification](GUIDE.md#qualify-a-software-release) on the same release wheel and reference archives across macOS, Linux and Windows before claiming multi-platform release readiness.
