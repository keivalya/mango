"""On-device generation for frozen vertical rotary assembly benchmarks on macOS."""
import argparse
import asyncio
import json
import subprocess
import tempfile
from pathlib import Path

from mango import providers

if __package__:
    from . import trials
else:
    import trials


def compile_stack(proposal, case):
    """Resolve the model's ordered solids into absolute positions, without adjusting dimensions."""
    geometry, parts, features = {}, [], []
    z = 0
    for body in proposal["bodies"]:
        key = body["id"]
        x, y, h = (body[k] for k in ("width", "depth", "height"))
        step = {"shape": body["profile"], "at": [0, 0, z + h / 2]}
        if body["profile"] == "cylinder":
            if x != y:
                raise ValueError(f"{key} needs equal cylinder width and depth")
            step.update(radius=x / 2, height=h)
        else:
            step["size"] = [x, y, h]
        geometry[key] = {"steps": [step]}
        parts.append(dict(id=key, name=key, material=body["material"], process=body["process"]))
        features.append(dict(id=key, operation=body["profile"], depends_on=[]))
        z += h
    driver, rotor = proposal["driver"], proposal["rotor"]
    if driver == rotor or driver not in geometry or rotor not in geometry:
        raise ValueError("Select distinct existing driver and rotor IDs")
    top = geometry[rotor]["steps"][0]
    if "radius" not in top:
        raise ValueError("The rotating rim needs a cylindrical rotor")
    bottom = top["at"][2] - top["height"] / 2
    motion = dict(
        frame={"forward": "+y", "origin": "Stack axis at the desk"},
        joints=[dict(id="spin", type="revolute", parent=driver, child=rotor,
                     axis=[0, 0, 1], origin=[0, 0, bottom])],
        actuators=[dict(id="drive", part=driver, joint="spin", counts_per_rev=360, direction=1)],
        commands=[dict(start_s=0, duration_s=proposal["seconds"], counts={"drive": proposal["degrees"]})],
        tool=dict(part=rotor, at=[top["radius"], 0, bottom + top["height"]]),
    )
    plan = dict(format_version=3, name="Rotary assembly", parameters={}, parts=parts, features=features,
                assumptions=["Ideal rotation with a 360 count virtual encoder."],
                interfaces=["Vertical stack with coaxial mating faces."], motion=motion,
                requirements=[dict(id=k, text=v) for k, v in case["requirements"].items()], checks=case["checks"])
    return dict(plan=plan, geometry=geometry, guide=proposal["guide"])


class LocalModel:
    PROVIDERS = {"on_device": "On-device rotary design"}

    def __init__(self, executable, case, log):
        self.executable, self.case, self.log = executable, case, log
        self.previous, self.problem = None, ""

    def installed(self):
        return list(self.PROVIDERS)

    async def generate(self, provider, prompt, *, model=None):
        names = sorted({s["part"] for s in self.case["checks"] if s.get("part") not in (None, "assembly")})
        request = {"brief": self.case["brief"], "names": names}
        if self.previous is not None:
            request.update(previous=self.previous, problem=self.problem or prompt.rsplit("REPAIR DIAGNOSTIC\n", 1)[-1])
        child = await asyncio.create_subprocess_exec(
            self.executable, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
        try:
            output, _ = await child.communicate(json.dumps(request).encode())
        except asyncio.CancelledError:
            await providers.stop_process(child)
            await child.wait()
            raise
        if child.returncode:
            raise RuntimeError("On-device generation unavailable")
        self.previous = json.loads(output)
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(self.previous) + "\n")
        self.problem = ""
        try:
            return json.dumps(compile_stack(self.previous, self.case))
        except ValueError as exc:
            self.problem = str(exc)
            return "{}"  # Use the normal invalid-plan repair path.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    case = json.loads(args.case.read_bytes())
    if trials.case_digest(case) != args.case.with_suffix(".sha256").read_text().strip():
        parser.error("Case digest changed")
    config = case["protocol"]
    if config["provider"] != "on_device" or case["oracle"]["kind"] != "vertical_rotary_stack":
        parser.error("Expected a local rotary assembly case")
    with tempfile.TemporaryDirectory() as scratch:
        executable = Path(scratch) / "generate"
        subprocess.run(["swiftc", "-parse-as-library", Path(__file__).with_name("LocalDesign.swift"),
                        "-o", executable], check=True)
        summary = asyncio.run(trials.run(
            case, args.output, config["provider"], config["trials"], config["timeout_s"],
            backend_factory=lambda n: LocalModel(executable, case, args.output / f"proposals-{n:03}.jsonl")))
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
