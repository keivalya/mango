"""Separate intervention study. Inject one fault per saved first response, never into a holdout."""
import argparse
import asyncio
import json
import subprocess
import tempfile
from pathlib import Path

if __package__:
    from . import local_holdout, qualify, trials
    from .rotary_check import FAULTS
else:
    import local_holdout
    import qualify
    import trials
    from rotary_check import FAULTS


def inject(proposal, fault):
    bodies = {part["id"]: part for part in proposal["bodies"]}
    if fault == FAULTS[0]:
        bodies["base"]["width"] += 5
    elif fault == FAULTS[1]:
        bodies["motor"]["height"] += 3
    elif fault == FAULTS[2]:
        proposal["degrees"] *= -1
    else:
        raise ValueError("Unknown fault")
    return proposal


class SeededModel(local_holdout.LocalModel):
    def __init__(self, executable, case, log, project, rotation, seed):
        super().__init__(executable, case, log, project, rotation)
        self.seed = seed

    async def generate(self, provider, prompt, *, model=None):
        if self.previous is not None:
            return await super().generate(provider, prompt, model=model)
        self.previous = self.seed
        self.log.write_text(json.dumps(self.seed) + "\n", encoding="utf-8")
        return json.dumps(local_holdout.compile_stack(self.seed, self.case, rotation=self.rotation))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    original, rotation = local_holdout.load_inputs(args.case)
    audit = qualify.holdout(original, args.baseline / "trials.jsonl")
    if audit["blockers"] or audit["summary"]["first_pass"]["success"] != len(FAULTS):
        parser.error("Expected three clean first-pass reference trials")
    case = dict(original, role="fault_injection", faults=FAULTS, source_sha256=trials.case_digest(original))

    with tempfile.TemporaryDirectory() as scratch:
        executable = Path(scratch) / "generate"
        subprocess.run(["swiftc", "-parse-as-library", Path(__file__).with_name("LocalDesign.swift"),
                        "-o", executable], check=True)

        def backend(number, project):
            filename = f"proposals-{number:03}.jsonl"
            seed = json.loads((args.baseline / filename).read_bytes())
            return SeededModel(executable, case, args.output / filename, project, rotation,
                               inject(seed, FAULTS[number - 1]))

        asyncio.run(trials.run(case, args.output, "on_device", len(FAULTS), case["protocol"]["timeout_s"],
                               backend_factory=backend))
    (args.output / "case.json").write_text(json.dumps(case, indent=2) + "\n", encoding="utf-8")
    result = qualify.interventions(original, args.output)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
