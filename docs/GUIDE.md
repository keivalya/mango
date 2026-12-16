# Mango user guide

[Back to the README](../README.md)

## Get started

Install [uv](https://docs.astral.sh/uv/), then Mango. The installation includes the 3D modelling engine and the Doodle example.

```sh
uv tool install --python 3.12 git+https://github.com/keivalya/mango
mango studio
```

From a clone of this repository, `uv run mango` runs Mango without installing it, and `uv tool install --python 3.12 --editable .` installs a copy that picks up your edits.

## Your first five minutes

1. Drag the little robot to turn it, or focus it and use the arrow keys. Select **Try Doodle** to build the example in a separate workspace. No provider account is needed. Your prompt stays in this tab.
2. Open **Review → Play motion**. Follow the marker around the square. The simulation checks a planned path. It cannot tell whether a real wheel will slip.
3. Press Escape to close Review. Choose **Back to design** to return to your prompt. Save the printed reopen command before stopping the terminal with Ctrl+C. It reopens your design. For a dedicated example with its own reopen command, use `mango studio --doodle`.
4. For your own design, run `mango providers` and sign in through an installed CLI. Start a separate workspace with `mango studio`. Try “Make a two-wheel drawing robot with a pen at the center.” Then ask “Keep the pen centered and make the base 80 mm wide.”

| If you see this | What to do |
| --- | --- |
| The browser didn't open | Open the private local link printed by Mango on the same computer. Use `--plain` to print the link without opening a tab. Keep the terminal running. |
| Mango can't find a provider | Run `mango providers` in the same shell. It checks installation, not sign-in. After installation restart Studio with the printed reopen command. In the terminal workspace Ctrl+P checks again. |
| Work stopped | Resume a saved step. If you stopped before work began, Studio returns to the previous request or empty workspace. Check the request before resubmitting. |
| A file is missing or changed | Reopen the intended project. If its inputs changed, build a fresh version and inspect it. Don't overwrite old evidence or approve a different version to clear the error. |
| You opened the model but can't edit | On Mac, press **⌘E**. In browser Studio, use the printed `mango studio --design ID` command for a managed project. Doodle has its own `--doodle ID` command. |

Unsent drafts are best effort in the current browser tab. A private window, a different local port or closing the tab can lose them. Save important text separately. Submitted designs are stored in the project.

## Check a reference locally

In **Studio**, select **+** beside the prompt and choose a PNG, JPEG or STEP file. For a drawing, drag the two points onto a known length and enter its measurement. Use the arrow keys to move a focused point, or Shift with an arrow for larger steps. The result estimates the span of the entire image. For STEP, Studio reads the model’s outer dimensions directly.

Describe what the file shows and choose **Add to prompt** to insert just the description and dimensions. Review the text before choosing **Create** or **Update**. That sends the prompt to your selected provider. The original file stays local. Closing the measuring window keeps the selection in this tab until you remove it, add the text or reload. To discard text already added, edit the prompt.

For a permanent record, select **Save measurements and file fingerprint in the project and ZIP** before adding the text. This is off by default. The measurement count beside your draft lets you remove all pending records while keeping the text. Editing or deleting a measurement line detaches that record. If Studio restarts before you submit, reselect the file to confirm it again.

After a build, open **Review → Technical details → Reference measurements**. Each entry identifies the request it came from. These are historical inputs, so a later design can have different dimensions. The approved ZIP includes the measurements, file fingerprint and calibration under `source/extras/`. It excludes the original reference and its path.

In the **terminal**, start with `mango reference sketch.png` to inspect the file. For a drawing, give the real width across the **entire image**, including any margins. Use `mm`, `cm` or `in`. If you know only the width of one part, crop to its edges first. A perspective photo cannot establish exact dimensions from one measurement.

```sh
mango reference sketch.png --width 120mm --meaning "Top view of the chassis" --out chassis.json
mango reference housing.step --meaning "Enclosure envelope" --out housing.json
```

STEP models use their declared units. Mango reports the outer dimensions along X, Y and Z in millimetres. Use single-unit models up to 64 MiB. Still images are limited to 24 megapixels and 64 MiB.

The optional JSON record contains a file fingerprint, your interpretation and the scale or model dimensions. Missing information leaves it pending. Use a new output name to avoid overwriting a previous record. A confirmed record means you supplied the interpretation. It does not verify the design.

This command runs locally. It does not attach the reference to a project, send it to a provider or change a robot. Use `--plain` to print the JSON in a terminal.

## Design in the browser

1. Sign in to a supported CLI. Run `mango studio` for a new project or `mango studio --provider codex` to choose a provider. Use `--plain` to print the local link without launching the browser. Keep this link private.
2. Describe the robot and press **Create**. Enter submits and Shift+Enter adds a line. Mango sends the brief, previous design and relevant feedback to the selected provider. Provider sign-in stays with the local CLI.
3. Drag the model to rotate it. Use the same box for changes, such as “Make the base 70 mm wide.” Press **Update**. The previous design remains visible during the build. **Conversation** lists the requests and resulting versions. **Review → History** opens earlier versions.
4. **Stop** pauses work. Use **Resume** to continue, or refresh the page to reconnect. If Mango cannot complete the design, select **Edit** to add a correction. Only the latest version accepts changes.
5. Copy the printed `mango studio --design ID` command to return later. Browser projects live in `~/.mango/studio/designs/ID/project`. The adjacent journal tracks jobs. Existing folders opened with `mango studio PROJECT` remain read-only.

When the newest build fails its checks, Studio keeps the last reviewable version open and offers **See what failed**. When your own request fails, Studio opens the failed run straight away. The failed run is labelled "failed". Review its checks, explore its parts and use **Show the failure** to see where its motion first failed. It cannot be approved. **Back to run NNN** returns to the reviewable version. Changes start from that version, so Studio offers to open it before taking a request. The exception is a correction to the request that just failed: see [Correct a failure](#correct-a-failure). **Review → History** lists failed runs as "Failed · not reviewable". A build that stopped before it made a model shows its error and checks only.

## Correct a failure

When a request fails, Studio opens the failed run and its result card leads with **Try correction** for the check that failed first. The same button sits in a failed check's evidence and on the failure card in playback. The part the failure names appears above the prompt, with the check, and the prompt holds a proposed change such as “Keep pen within 1 mm of the requested path.” Edit it and press **Correct**. Mango sends the recorded failure with your words and keeps the original checks and limits, so a reply that relaxes a limit is rejected. **Try correction** appears only for the newest failed run of the request still open, and only for a part that the failure names. For anything else, select **Edit** and describe the correction.

The corrected version's result names the check that now passes, with its value in the failed run and now, such as “Motion path passes. 10.039 mm in run 003, now 0 mm.” Its evidence lists the earlier value as **Before**. In **Conversation**, the new version reads “Corrects CHECK from run NNN”. **Open run NNN** shows the failed run again, and **Compare** shows the part before and after the correction. Click the model or press Esc to close **Conversation**.

## Change one part

Select a part on the model or choose it from **Explore parts**. On the latest version, select **Change this part**. Check the name above the prompt, then type a change like “Make it 70 mm wide.” Clear the name with × to return to a whole-design request. Mango asks the designer to preserve unrelated parts. Review the assembly for other changes.

After updating a specific part, choose **Compare** beside **Conversation**. For an older change, use **Compare** in its conversation entry. You can also compare from the selected part. Turn or zoom the part and switch between **Before** and **After**. The camera stays fixed. The comparison uses the previous reviewable version, skipping incomplete builds. Size changes are measured from the 3D preview along the assembly axes. Matching outer dimensions do not rule out other changes, such as a new hole.

![Switching between the 78 mm and 70 mm deck](studio-compare.png)

## Approve and export a version

1. In a managed design or Doodle session, open **Review** on the latest completed version. Look at the result and replay the motion if available. **Files** lets you download individual draft files without approving anything.
2. Choose **Approve design**. Read **Still to check** and **Assumptions** when present. Expand **Version ID** to compare with the terminal. Use Back or Escape to leave without approving.
3. Choose **Confirm approval** once. Mango saves this version in the project as `releases/vNNN.zip`. You can keep editing the design. A later revision needs its own approval.
4. Select **Save approved ZIP** from **Review** or **Files**. Mango verifies the archived files and downloads the existing ZIP. It includes the recorded design sources, outputs, manifest and approval record. Check the contents before sharing.

![Reviewing a version with the 3D model still visible](studio-approval.png)

Doodle groups the remaining physical checks into a few questions. Open **Technical details → Checks** for individual results.

For designs with a controller study, Studio shows which checks ran before you approve. If the motor model or compiler was unavailable, you can still save the design with those checks open. A failed check or changed file blocks approval. Rebuild and review the new version. The ZIP includes the results in `approval.json` and the supporting files in `verification/`. Older projects without a study keep their original review flow.

Approval records your design decision. Any manual checks remain open. A folder opened with `mango studio PROJECT` stays read-only. Use the managed reopen command or the terminal approval command for that project.

If another tab changes the design, refresh and review the current version before confirming again. If a download fails verification, keep the original archive for investigation. Check the version with `mango status PROJECT` and rebuild from trusted inputs when needed. Never replace the files inside an approved ZIP.

## Open or create a project on the Mac

In the [local desktop app](DESKTOP.md#open-or-create-a-project-on-macos), choose **New design…** (⌘N) to pick a destination folder and start a design without creating files until you submit. Choose **Review project folder** (⌘O) to inspect a saved model and play recorded motion offline, or select its `plan.json` (⇧⌘O).

Select the provider name above the prompt to sign in. Finish in the terminal, then choose **Check sign-in** or **Continue** in Mango. You can cancel and come back to the same text. For an unsent first draft, choose **New design…** with the same folder and name. See [Sign in and recover work](DESKTOP.md#sign-in-and-recover-work).

Choose **Edit project…** for an existing design, or press **⌘E** while reviewing it. Choose **Resume** for a saved request or type a change under the model and choose **Update**. Inspect the new run in **Review** before approving it, and choose an export location outside the project folder in the native Save dialog.

To continue in the terminal, use `mango review PROJECT` for a finished design or `mango resume PROJECT` for a paused one. Replace `PROJECT` with the same folder. Closing the app stops active work. Reopening never starts a provider call on its own. Draft text is saved separately on this Mac. Recheck any reference measurements after reopening.

## Review without Studio

After approval, choose **Save offline review** in Studio or run the following command from your terminal.

```sh
mango offline doodle --out doodle-review.html
```

Open the HTML file in a browser. It contains the 3D model, dimensions, recorded motion, requirements, parts, checks and version details available for this design. Choose a part to isolate it. Choose **Dimensions** to switch between views. Expand a requirement to see the checks behind it. Older designs may lack part dimensions, playback or controller studies.

Export needs the current approved project and its ZIP. Mango checks the archive against the recorded version before creating the page. Use a new filename outside the project’s run, source and release folders. Viewing the saved page requires no server or internet connection.

Keep the approved ZIP as your engineering record. The HTML is a separate copy for review and can be edited after export. Check **Version and sources** for redistribution restrictions before sharing. The page can contain model geometry, prices, saved reference measurements and controller traces.

## Check a ZIP on another computer

Save the version ID from Review separately when you approve a design. Give the reviewer that ID through a trusted channel. With Mango installed, the reviewer can run either command from any folder. Replace the example filename and ID with your own.

```sh
mango verify v001.zip 001-f93eb71a35e3
mango replay v001.zip 001-f93eb71a35e3
```

**Verify** checks the manifest against the expected version ID, hashes every listed file and checks the approval record and evidence bindings. A version ID contains a shortened manifest hash. It cannot authenticate who approved the design.

**Replay** runs verification first. It then regenerates available motion and controller traces from the saved inputs using the installed Mango engines. It compares the CSV bytes and controller report against the archive. Mango reads the ZIP in place without extracting files or executing archived code. CAD and compiled firmware checks remain recorded results. Manual checks stay open.

Redirect output to a file for JSON. Exit code 0 means verification succeeded or all available studies matched. Replay returns 2 when the verified design has no supported studies. A rejected archive or replay mismatch returns 1. Check each study’s status when you need a specific result.

When replay finds a different value, the terminal shows the file, the first changed field and both values. Motion samples and controller ticks start at zero. CSV line numbers start at one and include the header. A line ending or formatting difference also fails the byte comparison. In JSON, look under `replay.difference` and compare `replay.runtime` across computers. An integrity failure stops the command before simulation.

### Checking portability from a checkout

Run the same ZIPs with their independently saved IDs on each computer. This example tests Doodle. Repeat the `--archive` option in the same command for Doodle Power with profile `power` and an inspection cart without simulation with profile `none`.

```sh
python tools/smoke.py --archive v001.zip 001-f93eb71a35e3 motion
```

The tool uses uv to install the wheel outside the checkout and runs the commands in an empty folder. Set `UV_OFFLINE=1` with cached dependencies for a fully offline run. Compare archive hashes, study results and runtime versions in the resulting `smoke-report.json`. The temporary test folder retains copies of your designs.

## Try Doodle

**No account needed for the demo.** Run `mango demo` or press **Ctrl+D** in the workspace. Doodle is a small drawing robot with two wheels and a marker. The first CAD build may take a minute. The result leads with how closely the marker followed the square and the check that most needs you, with up to three actions. Select **Open 3D**, then drag to orbit, scroll to zoom, or open **Parts** and hide the deck to inspect the motors.

**Try Doodle in your browser** with `mango studio --doodle`. Select **Try Doodle**. You can stop the build and resume it later. For an existing project, `mango studio doodle` opens the saved model for review.

**Review** explains what passed and what still needs checking. Choose **Technical details** for individual checks and measurements. **Files** lists downloads. Escape steps back one level. Stop the server with Ctrl+C.

Choose **Review → Dimensions** for the whole robot or **Explore parts → Left wheel → Dimensions** for one part. Switch between **Top**, **Front** and **Right**. On Doodle, the wheel is 8 mm wide from above and 40 mm across from the right. Press Escape to return to the same 3D view.

Dimensions show the outer limits in millimetres along the assembly axes. Mango measures the solids read back from the STEP file. These values describe the model, so they may differ from an earlier reference image. Older builds may show only assembly dimensions. Rebuild to enable part drawings. When either version lacks solid measurements, the comparison labels its values as mesh estimates.

Select **Explore parts** and choose **Left wheel**. Open **View tools** and choose **Explode** to see how the wheel fits onto its motor. **Reset view** in the same menu restores the assembly, and **Back** returns to the result.

![Doodle in Studio with the left wheel selected and the assembly exploded](doodle.png)

## Make your own robot

Install and sign in to at least one supported provider CLI. Then run

```sh
mango "Make a small desktop robot that waves a flag when I press a button. Fit it on a 70 mm square base."
```

Use **Ctrl+P** to cycle through installed providers before submitting a prompt. The default is the first available command in the table. Override it with `--provider`, or set `MANGO_PROVIDER` in your shell. Pass `--model` to choose a model supported by that provider. Mango never silently retries on a different provider.

| Provider | Select | Start its sign-in flow |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/noninteractive/) | `-p codex` | `mango login codex` |
| [Claude Code](https://code.claude.com/docs/en/headless) | `-p claude` | `mango login claude` |
| [Gemini CLI](https://geminicli.com/docs/cli/headless/) | `-p gemini` | `mango login gemini` |

`mango providers` checks which executables are on PATH. The selected CLI manages its own credentials, account and usage limits. Mango sends the text brief, design instructions and, for revisions or repairs, the existing plan, geometry description, guide and relevant failure details to that CLI. Keep secrets out of those files. A design can use one initial request plus up to two repair requests. Local builds, inspection and approval require no model call.

## Work on a project

Projects are saved under `./robots/` in the directory where you run Mango. Use `-o PATH` to create one at a different location. The workspace shows recent projects from the current directory. Projects are ordinary folders, so back up the ones you want to keep.

| Action | Example |
| --- | --- |
| List projects | `mango list` |
| See checks, read the guide and inspect the candidate | `mango review doodle` |
| Inspect a saved run in Studio | `mango studio doodle` |
| Open the offline viewer directly | `mango open doodle` |
| Request a change | `mango revise doodle "Fit a 12 mm marker instead."` |
| Rebuild after editing trusted local files | `mango build doodle` |
| Continue an interrupted request | `mango resume doodle` |
| Check whether the candidate still matches the files | `mango status doodle` |
| Archive a specific reviewed candidate | `mango approve doodle CANDIDATE_ID` |
| Drop an unfinished change request | `mango discard doodle` |
| Replay the motor controller on a virtual clock | `mango control doodle-power --out control-files` |
| Generate controller firmware and check it compiles | `mango firmware doodle-power --out firmware` |

A result shows one finding and up to three actions. **Review** lists every check, the files and earlier runs, and is the only place **Approve** appears. An unfinished change shows as **pending** in `list`, `status` and `review`, and approval waits until it is finished or discarded. That way an earlier candidate cannot pass for the change. `review` also lists earlier runs and their IDs. Only one Mango process changes a project at a time. A second one stops with a conflict instead of waiting or overwriting.

In the terminal, **Tab** moves between controls, **Esc** stops work or goes back, **Ctrl+N** returns to the workspace and **Ctrl+Q** quits. A stopped design keeps its project. If the design was saved before interruption, resume starts with the local build. Use `--plain` for a stream of progress lines and an exit code. Redirected output automatically uses this mode.

```sh
mango --plain demo
echo "Design a line-following rover under 100 mm wide" | mango --provider claude
```

## Compare standard components in software

**Your own design.** In a managed Studio project, open **Explore parts** and look for **Change driver** beside a board. Select it on the model or type “Use a smaller driver” and press **Update**. Review the proposed size, then choose **Change to Pololu 2135**. Compare the two versions in 3D or choose **Undo** to rebuild the previous version. The swap and undo run locally without a new provider request.

The first supported pair is Pololu 2130 and 2135. Mango needs a declared driver slot, component record, wiring and a matching rectangular CAD envelope. If the part has custom geometry or lacks these records, use **Change this part** for an ordinary design revision. Generated boards represent clearance volumes. Inspect mounting and connector access separately.

**Doodle Drive and Power.** These versions of Doodle use real Pololu motors and driver boards. Download the [manufacturer CAD files](#manufacturer-cad-files) into one folder, then run `mango studio --cad-dir PATH`. Add `--power` to include the voltage regulator and its energy estimates. Choose **Build drive**.

Select the motor driver or a motor on the model, or choose it from **Explore parts**. The panel lists each part that fits there and what it would change. Mango checks it against the version on screen before anything is rebuilt. **Fits** says how many checks passed and which nets or encoder counts change. It also names what only the rebuild can check, such as mounting holes or wheel loads. **Can’t change** gives the first problem and no button. Choose **Change to Pololu 2135** or **Change both motors**. The robot you were reviewing stays on screen while Mango rebuilds, even if you reopen Studio. **Stop** keeps the change, and **Resume** finishes it.

In **Explore parts**, you can also type `Pololu 5135`, `try slower motors` or `use a smaller driver` and choose **Check**. Mango searches the available parts locally. Speed compares unloaded motor ratings. If several parts match, choose one to preview. Nothing changes until you press the change button.

When the new version is ready, its card names the change, such as “Driver changed to Pololu 2135”. **Compare** shows what moved. For a driver that is the wiring, behind **Pin assignments**, and **Compare in 3D**. For motors it is the encoder counts and the simulated path. **Undo change** rebuilds the previous part as a new version. The camera stays where you left it across versions. If the rebuilt model fails a check, Studio opens that failed run with **Undo change**. You can also choose another part, starting from the version before the failed change. Earlier versions and their approvals stay in **History**. **Review → Drive motors** and **Review → Motor driver** open the same choices with downloads.

Motor pair changes and vendor STEP replacements are specific to managed Doodle Drive and Power examples. Ordinary Doodle uses placeholder geometry. Local vendor models are included in project snapshots and approved ZIPs. Check the manufacturer's terms before sharing them.

Run `mango drive doodle` after the demo. It compares the exported design with a Pololu 5133 pair and a 2130 driver. **Expect a mismatch** on the original design. The motor exceeds the reserved space and has a different encoder scale. No hardware is needed.

With `motors.zip` and `driver.step` in a folder, run `mango --plain demo --cad-dir PATH` to build **Doodle Drive** in a separate project. Run `mango drive doodle-drive` to compare the result. Its 104 mm track and revised commands preserve the same 50 mm square target. The new project's snapshots and archives contain the manufacturer's CAD, so don't share them unless the manufacturer's terms allow it.

Open **Wiring** in the generated review to inspect the 16 proposed nets. **Connections** lists individual pins and **Electrical analysis** separates motor current estimates from unresolved supply and load questions. Edit `extras/netlist.json` and run `mango build doodle-drive` to check a GPIO reassignment. The profile is specific to this drivetrain.

For **Doodle Power**, add `regulator.step` to the same folder and run `mango --plain demo --cad-dir PATH --power`. The review compares pack current and converter losses at three assumed loads.

Open **Motion energy estimate** in the review for wheel speeds and pack current over one square. The review lists its assumptions. A runtime estimate over many squares depends heavily on the current the rest of the electronics draws. Existing projects keep their original inputs.

New powered demos use the same estimated mass and weight distribution for static balance and motion energy. Changing the driver updates both estimates. Its uncertainty leads the result, so Studio offers **Review balance** to compare the estimated centre of mass against the wheel and glide support triangle. Masses without manufacturer evidence remain estimates.

Use `mango bom doodle-power` to inspect the cost table, or `mango bom doodle-drive --compare doodle-power` to see substitutions and affected checks. Add `--plain` for JSON. New runs with component records include `costs.csv` and `costs.json`. To use your own prices, copy the [price book](../.agents/skills/mango/scripts/prices.json) to the project's `extras/prices.json`, keep the entries you want and rebuild. Each entry names the exact component and gives the seller, listing URL, date and unit price in US cents. Prices are dated US estimates. Unpriced components remain visible.

Builds with component records also produce `quantities.csv` for grouped parts, consumables and tools alongside the per-instance `BOM.csv`. Both belong to the candidate. Proposed components stay visibly unverified.

### Manufacturer CAD files

Mango doesn't ship the manufacturers' CAD files. Download them from Pololu and give them these names in one folder:

| File | Part | Needed for |
| --- | --- | --- |
| `motors.zip` | Micro metal gearmotor family, side connector ([5133 resources](https://www.pololu.com/product/5133/resources)) | Doodle Drive and Power |
| `driver.step` | 2130 DRV8833 motor driver carrier ([2130 resources](https://www.pololu.com/product/2130/resources)) | Doodle Drive and Power |
| `driver-2135.step` | 2135 DRV8835 motor driver carrier ([STEP file](https://www.pololu.com/file/0J1537/drv8835-dual-motor-driver-carrier.step)) | Trying the smaller driver |
| `regulator.step` | 4013 voltage regulator ([4013 resources](https://www.pololu.com/product/4013/resources)) | Doodle Power |

Mango checks each file against a recorded fingerprint. If Pololu changes a file, Mango refuses it rather than build with different dimensions. The files stay on your computer, but they are copied into project snapshots and approved ZIPs.

## Compare motion in Studio

Open **Review → Play motion**. When the build includes a motor simulation, Studio starts with **Motor model**. It estimates how the robot moves with its recorded motors, mass and friction. Switch to **Ideal** to see how it would move if the wheels followed every command exactly. The dashed line is the requested path.

Pause near a corner and switch between the two views. Studio keeps the camera and elapsed time in place. If one replay has already finished, it shows its last pose. Older versions and designs without a motor model keep the original playback controls.

## Inspect a simulated fault

In **Review → Play motion**, open **Fault tests** and choose a jammed wheel, reversed sensor or lost wheel counts. Studio pauses at the controller stop or the first recorded path deviation and highlights the affected wheel or tool. Drag the timeline to see what led up to it. **Jump to event** returns to the marked pose. Select **Motor model** to return to the normal run.

A fault test deliberately introduces a problem. A successful stop is an expected response. Studio labels a failed check separately. The menu appears only for versions with recorded incidents.

## Saved controller checks

New builds of supported wired robots save their controller checks in the design version and its approved ZIP. Open `verification/index.json` to see what ran. The `control/` folder contains the controller, motor model, report and traces. The `firmware/` folder contains generated source and, when a local C compiler is available, the host build report and replay results.

Each rebuild records its own checks. If you undo a part change, the restored design gets a new version and needs its own approval. You can still open earlier versions in **Review → History** and play the motion saved with each one.

A missing motor model or compiler leaves a partial result for review. A failed check prevents approval. These checks run on your computer and never flash a board. Editing or removing recorded files invalidates the version. Rebuild to generate a fresh set. Older designs keep their existing motion review.

## Run the controller virtually

A wired design with motors, a supported driver board and encoders can run its controller on a virtual clock. Build Doodle Drive or Doodle Power first (see above), then run:

```sh
mango control doodle-power
mango control doodle-power --out control-files
```

Mango reads the latest reviewed version and checks its files against the run record. From the saved plan, parts and wiring it works out which driver channel and pins move each wheel, how many encoder counts each move needs and how the board is controlled. Then it runs the controller twice over and prints one line per case:

```text
Controller  001-582fa915c76a  ·  2130 IN/IN  ·  10 ms clock
  On an ideal plant, which reaches each setpoint by the next tick
  pass  Starts idle with every motor stopped
  pass  Runs the plan: 8 moves in 8 s, every motor on target
  pass  Runs draw, stops, then reverses it
  pass  Cancel stops every motor at once
  pass  A fault stops every motor and holds until reset
  pass  A silent motor sensor stops the robot within 200 ms
  On the motor model  ·  150 g robot, 6 V, published motor ratings  ·  repeated at half the step
  pass  Runs the plan and traces the target: 0.53 mm from the path at worst
  pass  Still traces the target with 4 times the robot's inertia: 0.43 mm from the path at worst
  pass  Still traces the target with 50% more friction than the motor's ratings: 0.50 mm from the path at worst
  pass  A reversed encoder stops the robot: caught after 90 ms, 5.1 mm from where it began
  pass  A jammed wheel stops the robot: caught 170 ms after it jams
  pass  The shape check catches 3 mm of travel the encoders missed: 3.48 mm off the path
Simulated. Real friction, inertia, rotation sense and timing are unverified.
```

The first group checks the control logic against an ideal robot whose wheels go exactly where they are told. The second drives a model of the robot itself: its motors behave as their published ratings say, it weighs what the CAD says, and friction holds a wheel still until the motor overcomes it. The model draws the square and is then made heavier and stiffer. It also gets a backwards encoder, a jammed wheel and encoders that lose counts. A separate check compares the drawn path with the requested shape without asking the controller, so it catches the lost counts the controller cannot see. Each case runs again with a finer simulation step, and the larger error of the two is shown.

With `--out`, the new folder holds `controller.json` (what the controller runs, tied to the version it came from), `plant.json` (the motor model and where each number came from), `controller-report.json` and a CSV trace per case. Each trace row is one 10 ms tick: the state, each motor's target, requested and measured counts, its drive command, the bridge output and the level of every controller pin. Motor-model cases add a second trace with the robot's position, heading and wheel speeds. Swapping the 2130 for the 2135 changes only the pin columns. Swapping motors changes the counts.

Nothing is changed in the project and no device is touched. A design without motion commands, wiring or a supported driver is refused with one reason. Doodle Drive has no recorded motor supply voltage, so it skips the motor model and its replay demonstrates control logic only. The motor model is an estimate: it leaves out gearbox inertia and backlash, wheel slip and battery sag. Loads, timing and polarity on real hardware remain unverified.

## Generate firmware

The same design can become C firmware for its Raspberry Pi Pico:

```sh
mango firmware doodle-power
mango firmware doodle-power --out firmware
```

Mango writes the controller as readable C, compiles it for this computer and replays the same cases through the compiled program. For the motor-model cases it feeds in the encoder readings the model produced. Every line of every trace must match the virtual controller exactly:

```text
Firmware  001-582fa915c76a  ·  Raspberry Pi Pico (SC0915)  ·  2130 IN/IN  ·  10 ms clock
  pass  Compiles for this computer with no warnings  ·  Apple clang version 21.0.0 (clang-2100.4.1.1)
  pass  Matches the virtual controller in all 12 scenarios, byte for byte, 6 of them replaying the motor model's encoder readings
  --    Not built for the Raspberry Pi Pico. Add --pico to cross-compile it.
Nothing has run on a board. Rotation sense, encoder phase, loads and real timing are unverified.
```

It needs a C compiler. On macOS run `xcode-select --install`; on Debian or Ubuntu install `build-essential`. The folder's `README.md` explains every file and how to rebuild it by hand. `src/mango_config.c` comes from the design, so change the design and regenerate rather than editing it.

Add `--pico` to cross-compile for the board as well. That needs CMake, the Arm GNU Toolchain (arm-none-eabi) and Pico SDK 2.3.1 with its TinyUSB submodule. If anything is missing, Mango lists what to install and saves nothing. The build never downloads anything and makes `mango_firmware.elf`. Mango never flashes a board.

Running the command again replaces the folder only when the new build passes. Mango refuses a folder with files it did not write or with edits it would lose. `mango firmware --verify firmware` reports any file that changed since Mango wrote it.

A design whose controller is not a Raspberry Pi Pico, or whose pins the Pico cannot drive, is refused with one reason. For example, two control pins on the same PWM output.

## What Mango checks

1. The provider returns a plan, a [geometry description](../src/mango/geometry.md) and a guide. Mango validates the response and uses a bundled Python model to build the geometry locally. Edit `plan.json` and `extras/geometry.json` to adjust parameters, component placement or features.
2. A separate verifier reads the actual STEP assembly. It checks solid validity, interference, requested dimensions and gaps. Plans can also include a mass estimate and a printer volume. Failed measurements go back for targeted repairs with the original checks held fixed.
   A robot that moves can describe its joints, motors, wheels, ground contacts and tool in a `motion` section (plan format 2). The verifier compares each drive wheel with its declared axle, diameter and track, and checks that the contacts and tool lie on their parts with the robot resting on the ground. The plan also stores the timed motor commands, the target path from the request and any obstacles (plan format 3). Every build replays the commands in an ideal kinematic model and fails when the tool strays from the target, a joint passes its limits or a part comes too close to an obstacle. Collisions are judged on the exact solids, and the replay refines between samples so that a fast move cannot skip one. The run keeps `trajectory.svg`, a `trace.csv` and a `simulation.json` record, all covered by the candidate ID. A repair cannot move the target or the obstacles. In Studio, **Play motion** in Review replays that record: the parts move, the requested path is dashed and the simulated path is solid. Play, pause or drag the timeline. With the timeline focused, the arrow keys move 0.1 s, Shift with an arrow moves one sample, Page Up and Page Down jump between marked moments in the ideal replay, and Esc or **Back** returns to Review. When a motion check fails, **Show the failure** in Review opens playback at the moment it first failed. The parts involved are highlighted, the value is given against its limit and an obstacle it touched is outlined in red. That pose is exact even between saved samples. Playback reads the saved files only. Runs built before playback show the paths without moving parts until they are rebuilt, and runs built before exact failure poses show an interpolated pose, labelled as such.
   Once real parts are chosen, `components.json` records what each part is: part number and revision, size, ratings, pins, mounting, the source of every number and who verified it. It also lists what the CAD leaves out, such as fasteners, wire, adhesive, shims and tools. Existing hand-authored records stay read-only. For supported drivers, a design request can also propose component records and wiring. Only a person can verify them. Each build compares the records with the plan and the solids. A part larger than its modeled space, a wheel that differs from the drive's diameter or an encoder that differs from the commands fails the build. Proposed parts, estimates and unknown values stay open in the review.
3. Each build creates a numbered `runs/NNN/` snapshot. `review.md` opens with the same result as the terminal and Studio, then lists every check with the kind of evidence behind it. `preview.html` opens offline on the model with that result and a **Parts** list on request. The folder also includes `source/`, `assembly.step`, `BOM.csv` and `report.json`. Successful builds include oriented STLs in `print/` for designated print parts.
4. After you approve a candidate, Mango rechecks its ID and file hashes and writes `releases/vNNN.zip` once. Edits require a fresh build and review. Physical tests stay open.

Plans, geometry, reports and sessions record a `format_version`. Plans are now format 3, which earlier versions of Mango refuse. Format 1 and 2 plans still open unchanged. Mango reads projects made by 0.1.0 as they are. Before first saving one in the current format, it copies the original files to `.mango/legacy/`. A project written by a newer Mango is refused, unchanged, with a request to upgrade. A design request survives interruption at any point. Its validated reply is saved before any project file changes, the remaining repair attempts and original checks carry across restarts, and `mango resume` finishes an interrupted save without another model call.

The CLI accepts text briefs. Geometry uses connected solids assembled from boxes, cylinders, cones and spheres, with rotations, additions and cuts. Printed parts still need slicing and fit checks. The motion replay is ideal. It cannot show wheel slip, motor load or balance, and the CAD checks cannot certify strength, electrical compatibility or real-world behavior. The [virtual controller](#run-the-controller-virtually) replays control logic against an ideal plant and a motor model estimated from published ratings, and [generated firmware](#generate-firmware) is checked against it on this computer only. Mango does not order parts, operate hardware or flash firmware.

## Use Mango from a coding agent

For a sketch, existing CAD, custom build123d features or executable control simulations, use the [Mango skill](../.agents/skills/mango/SKILL.md) directly in your coding agent from this repo. For example, run `codex '$mango Design a palm-sized drawing robot around my 10 mm marker.'`

The skill and CLI share the [project format](../.agents/skills/mango/references/project.md) and verification helper. Review unfamiliar `model.py` files before using `mango build`. They execute as ordinary Python. Revising a custom Python design, including Doodle, creates a separate project based on its brief and plan and preserves the original.

Doodle's demo replays its square in every build. The largest corner error is 0.12 mm in the ideal model, shown in `motion_corners` and `trajectory.svg`. [Doodle’s guide](../examples/doodle/guide.md) explains the counts, and `extras/square.py` checks that the plan sends the counts its controller derives. Traction, balance and marker pressure remain outside this ideal simulation. Doodle's `components.json` proposes its parts from the space the model reserves. Nothing is verified yet, so its purchased parts and the marker stay open in the review until real parts are chosen.

## Contribute

The [design workflow](ARCHITECTURE.md) shows where to change validation, repair, project files and Studio recovery. The [desktop architecture decision](DESKTOP.md) explains why Mango uses a system webview and how to repeat the local rendering, memory and package comparisons.

```sh
uv sync --frozen --python 3.12
uv run --frozen python tools/parallel_tests.py
uv run --no-project --python 3.12 tools/smoke.py
```

`tools/parallel_tests.py` runs the same tests as `python -m unittest discover -s tests`, with one worker per CPU. Most of the suite's time goes into independent CAD builds, so this is two to three times faster. Name modules, classes or tests to run only those, for example `tools/parallel_tests.py test_workflow`.

Tests use disposable workspaces, mock provider responses and real CAD exports. The suite includes terminal controls, cancellation, repair limits, approval integrity and the contents of the built distributions.

`tools/smoke.py` builds the sdist and wheel and rejects missing resources or private files. It installs the wheel outside the checkout with no provider CLI on PATH, then runs the Doodle demo, a deliberate failure, a rebuild and an approval. Every log and a `smoke-report.json` stay in its work folder.

### Qualify a software release

Run `python tools/qualify.py` from a checkout to list missing evidence. It works offline. Exit code 1 means at least one check is blocked. Exit code 0 means the supplied evidence met the software benchmark. Physical validation and manual design checks remain separate.

Use the same wheel and three approved archives for each native run of `tools/smoke.py --dist DIST`. Repeat `--archive ZIP ID PROFILE` for Doodle (`motion`), Doodle Power (`power`) and the inspection cart (`none`). Keep the three reports separate. Supply version IDs saved independently at approval.

Reserve an unfamiliar brief before generation. Follow [the trial case format](../tests/fixtures/platform-trial.json), add `"role": "holdout"`, and freeze requirement text, IDs and numeric size or gap checks. Add `"require_controller": true` if the brief requires controller evidence. The example is a development fixture and cannot count as the holdout. Keep the original case and each trial project beside the ledger. Only `tools/trials.py run` invokes the selected provider and can consume subscription usage. Use `tools/trials.py report BATCH/trials.jsonl` for offline accounting.

Replace the filenames and IDs below with the actual evidence.

```sh
python tools/qualify.py --wheel DIST/MANGO.whl \
  --motion doodle.zip DOODLE_ID --power power.zip POWER_ID \
  --none cart.zip CART_ID --flag flag.zip FLAG_ID \
  --holdout case.json BATCH/trials.jsonl \
  --smoke mac.json --smoke linux.json --smoke windows.json
```

A review that contradicts the frozen case appears under `false_passes`. Missing or changed candidates appear under `unverified`. Both block qualification. Earlier ledgers without candidate IDs remain readable for accounting. They cannot establish release readiness. The checker trusts the provenance of local trial and host reports. Keep original reports from each machine.


For the [on-device turntable benchmark](../benchmarks/README.md), use the local Swift adapter and include the separate fault study with `--interventions FOLDER`. A successful baseline alone cannot clear this release check.
