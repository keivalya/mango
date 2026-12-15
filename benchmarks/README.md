# Inspection turntable benchmark

The [frozen brief](holdouts/turntable-v1.json) asks for a desktop inspection turntable. The brief, geometry limits, motion target, three trials, two repairs per trial and 120-second deadline were fixed before generation. The companion digest is SHA-256 of the sorted JSON produced by `tools.trials.case_digest`. Preserve it when reproducing the benchmark. Use a new case for future development.

## What the benchmark measures

The Mac's on-device language model receives the user brief and a list of part names. It generates shapes, dimensions, stacking order, materials, drive and rotor assignments, signed rotation, duration and a guide. A rotary assembly adapter stacks the bodies, computes joint and rim coordinates, uses a virtual 360-count encoder and attaches the frozen requirement text and checks. Mango validates the proposal, builds STEP and BOM, and simulates motion. A failed build can trigger two new model calls with the prior proposal and diagnostic.

This is a constrained generation benchmark. The model does not invent the mechanism family or author its own acceptance checks. The adapter supplies placement and kinematic conventions. The motor is an envelope. The benchmark does not test electronics, firmware, load capacity, purchased components or camera performance. The three attempts share one brief and one machine.

## Reproduce locally

Use macOS 26 with the Foundation Models framework, a working Swift compiler, an available on-device system model and the Mango development environment. Use a new output directory. No hosted provider is selected. The ordinary Mango CLI is unchanged.

```sh
casefile=benchmarks/holdouts/turntable-v1.json
.venv/bin/python tools/local_holdout.py "$casefile" .local-cad/replication
.venv/bin/python tools/trials.py report .local-cad/replication/trials.jsonl
.venv/bin/python tools/qualify.py --holdout "$casefile" .local-cad/replication/trials.jsonl
```

Read the `holdout` field of the last command. The full release command exits 1 when wheel, reference ZIPs or native platform reports are absent. Keep the trial projects next to the ledger. The checked-in result summaries document this run and cannot replace the projects for qualification.

The independent check reopens the candidate, remeasures STEP dimensions and gaps, checks the solid volumes and centers, and compares timestamped XY positions and shaft angles with an analytical circular trajectory. It reads all 201 samples over two seconds. The positional limit is 0.01 mm and the angular limit is 0.001 degrees. The expected trajectory comes from the frozen brief, independently of the generated motion commands.

## Controlled repairs

When three baseline trials pass on their first attempts, run a separate intervention study.

```sh
.venv/bin/python tools/repair_study.py "$casefile" .local-cad/replication .local-cad/interventions
```

The study seeds each trial with one modified proposal from its corresponding baseline. It increases base width by 5 mm, increases motor height by 3 mm, or reverses the direction. Only subsequent repair calls invoke the model. The ledger counts each seed as the opening attempt. Report detection, attempted repairs and independently verified recovery separately. The intervention case is deliberately ineligible as a release holdout.

## Original run on 14 December 2026

On macOS 26.7.4 arm64 with Python 3.12.8, three fresh proposals reached review in 19.076, 20.068 and 21.571 seconds. The [independent measurements](results/turntable-v1.json) show all three matched all ten dimensional and gap checks. Maximum sampled rim deviation was below 0.000001 mm. No organic failures occurred, so the [baseline ledger](results/turntable-v1.jsonl) cannot estimate repair effectiveness.

| Separate intervention | First build | Repair outcome |
| --- | --- | --- |
| Base width 101 mm | Failed | Recovered to 96 mm on repair two |
| Motor height 27 mm | Failed | Both repairs retained 27 mm, leaving the assembly 3 mm too tall |
| Reversed rotation | Reached review | No repair triggered. Independent audit rejected sample 1 at 0.01 s with a 0.754 mm position error |

The [intervention ledger](results/turntable-faults.jsonl) records three seeds and four real repair calls. One of two detected defects recovered. Overall verified recovery was one of three injected defects. The [original fault audit](results/turntable-faults.json) classified the batch as ineligible for holdout use by design. The integrated release check now treats it as separate mandatory regression evidence. Pass `--interventions .local-cad/interventions` alongside `--holdout` for this case. The pre-run tool hashes identify the original measurement code before the intervention gate was added.

Rotation passed ordinary review because the generated plan constrained height but had no independent angular target. Keep the failed seed and frozen scores. This brief is now a regression case. Reserve a fresh unseen brief before measuring generalization again.

## Targeted repair rerun

The [public rotation request](holdouts/turntable-v1.rotation.json) records the signed turn, duration and angular tolerance for R5 separately from the generated commands. Its case digest binds it to the original brief. Keep it beside the case and digest files. The adapter includes this request in the plan. Mango checks the joint displacement at every trace sample and segment boundary, including pauses. Repairs must preserve the request and joint orientation. The independent scorer still measures STEP and compares every rim sample against the original analytical trajectory.

On a failed part dimension or rotation, the local model receives the field, measured value and requested bounds. It returns a number. Mango applies only that field, keeps cylindrical diameters consistent, recalculates placements, then rebuilds and rechecks the whole design. Unrecognized failures retain the full-proposal repair path.

All three seeded proposals matched the original interventions. The [new ledger](results/turntable-repairs-v2.jsonl) and [independent audit](results/turntable-repairs-v2.json) show three initial build failures and three verified recoveries after one repair each. The only changes were base width from 101 to 96 mm, motor height from 27 to 24 mm, and rotation from −120° to +120°. Reversed motion failed at 0.01 s. Each repaired trajectory passed all 201 samples.

The comparison measures recovery on three known defects. The initial study recovered one of three. The rerun recovered three of three under the same time and repair budgets. The adapter and acceptance checks changed between runs, so these results cannot estimate performance on new briefs.
