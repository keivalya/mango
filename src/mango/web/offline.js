// Inlined with the same drawing, motion and viewport modules as Studio.
function reviewPage(data) {
  const get = id => document.getElementById(id);
  function add(parent, tag, text) {
    const element = document.createElement(tag);
    element.textContent = text;
    parent.append(element);
    return element;
  }
  function row(parent, label, value) {
    const block = add(parent, "div", "");
    block.className = "row";
    add(block, "span", label);
    add(block, "small", value);
  }
  const { model, drawing, motion, controller, costs, checks } = data;
  document.title = model.name + " · Mango";
  get("version").textContent = data.candidate;
  get("title").textContent = model.name;
  const manual = checks.filter(check => check.status === "manual");
  get("result").textContent = "Design approved · " + manual.length + " open checks. Physical performance unverified.";
  const status = {pass: "Passed", manual: "Open", fail: "Failed", partial: "Partial", unavailable: "Unavailable"};
  for (const requirement of data.requirements) {
    const related = checks.filter(check => check.requirement === requirement.id);
    const outcome = !related.length ? "Unchecked" : related.every(check => check.status === "pass") ? "Passed" : "Open";
    const detail = add(get("requirements"), "details", "");
    const heading = add(detail, "summary", "");
    heading.className = "row";
    add(heading, "span", requirement.text);
    add(heading, "small", outcome + " +");
    for (const check of related) row(detail, check.detail, status[check.status] || "Unchecked");
    if (!related.length) add(detail, "p", "No check was linked to this requirement.");
  }
  const parts = get("parts");
  if (costs) {
    const money = cents => (cents / 100).toFixed(2) + " " + costs.currency;
    add(parts, "p", "Known subtotal · " + money(costs.known_subtotal_cents));
    for (const item of costs.lines) row(parts, item.quantity + " × " + item.name,
      item.extended_cents == null ? "Unpriced" : money(item.extended_cents));
    if (costs.unlinked_instances?.length) add(parts, "p", "Missing part records · " + costs.unlinked_instances.join(", "));
    add(parts, "small", costs.basis);
  } else {
    add(parts, "p", "Prices unavailable");
  }
  const materials = add(parts, "details", "");
  add(materials, "summary", "Assembly materials");
  for (const part of data.bom) row(materials, part.name, part.material);
  const evidence = get("checks");
  if (!drawing) add(evidence, "p", "No recorded drawing dimensions.");
  if (!motion) add(evidence, "p", "No recorded motion.");
  else if (!drawing || motion.placement.status === "mismatch") {
    add(evidence, "p", "Motion placement could not be verified. Playback unavailable.");
  }
  row(evidence, "Controller", status[controller?.result] || "No recorded study");
  if (controller) {
    row(evidence, "Firmware", status[controller.firmware] || "Unchecked");
    for (const test of controller.cases) {
      const details = add(evidence, "details", "");
      add(details, "summary", test.title + " · " + status[test.result]);
      add(details, "code", test.path);
      add(details, "pre", test.trace);
    }
  }
  for (const check of [...manual, ...checks.filter(c => c.status !== "manual")]) {
    row(evidence, check.detail, status[check.status] || "Unchecked");
  }
  const sources = get("sources");
  row(sources, "Approved", new Date(data.approved).toLocaleString());
  row(sources, "Review viewer", "Mango " + data.viewer);
  if (controller?.compiler) row(sources, "Compiler", controller.compiler);
  if (data.references.length) {
    const references = add(sources, "details", "");
    add(references, "summary", "Original reference measurements");
    for (const ref of data.references) row(references, ref.line, "Request " + ref.turn);
  }
  add(sources, "p", "Check redistribution rights before sharing this review or its geometry.");
  for (const notice of data.rights) add(sources, "p", notice);
  const files = add(sources, "details", "");
  add(files, "summary", "Approved files · SHA-256");
  for (const [name, digest] of Object.entries(data.files)) {
    add(files, "p", name);
    add(files, "code", digest);
  }

  const picker = get("part"), measure = get("measure");
  const camera = viewport(get("model"), { select() {}, escape: () => false });
  const meshes = camera.load(model);
  picker.add(new Option("Assembly", ""));
  for (const part of meshes) picker.add(new Option(part.name, part.id));
  function selectPart() {
    for (const mesh of meshes) mesh.input.checked = !picker.value || mesh.id === picker.value;
    measure.disabled = !drawing || !!picker.value && !Object.hasOwn(drawing.parts, picker.value);
    measure.title = measure.disabled ? "Rebuild to record these dimensions" : "";
    camera.fit();
  }
  selectPart();
  measure.onclick = () => dimensions(async () => drawing, "", data.candidate, meshes, picker.value,
    picker.selectedOptions[0].textContent);
  picker.onchange = selectPart;
  get("reset").onclick = () => { picker.value = ""; selectPart(); camera.reset(); };
  if (!motion || !drawing || motion.placement.status === "mismatch") return;
  const origin = model.origin_mm;
  const playback = {record: motion, origin, showParts: true,
    requested: (motion.target?.path ?? []).map(([x,y]) => [x-origin[0], y-origin[1], (motion.tool?.at[2] ?? 0)-origin[2]]),
    walls: (motion.obstacles ?? []).map(o => ({edges: outline(o, origin)}))};
  const slider = get("timeline"), play = get("play");
  get("motion").hidden = false;
  get("simulator").textContent = motion.motor_model ? "Motor model" : motion.simulator.name + " v" + motion.simulator.version;
  slider.max = motion.duration_s;
  slider.step = "any";
  let frame = 0, start = 0, staged = false;
  function pause() {
    cancelAnimationFrame(frame);
    frame = 0;
    play.textContent = "Play motion";
  }
  function seek(time) {
    if (!staged) {
      picker.value = "";
      selectPart();
      camera.stage(scene(playback, meshes));
      staged = true;
    }
    slider.value = time;
    get("time").textContent = time.toFixed(2) + " s";
    const value = sample(motion, time).value;
    camera.pose(poses(playback, meshes, value), {lines: [], dots: [], moving: !!frame});
  }
  function tick(now) {
    const t = Math.min(motion.duration_s, (now - start) / 1000);
    if (t >= motion.duration_s) pause();
    seek(t);
    if (frame) frame = requestAnimationFrame(tick);
  }
  play.onclick = () => {
    if (frame) return pause();
    const time = Number(slider.value);
    start = performance.now() - (time >= motion.duration_s ? 0 : time * 1000);
    play.textContent = "Pause";
    frame = requestAnimationFrame(tick);
  };
  slider.oninput = () => { pause(); seek(Number(slider.value)); };
  function stop() {
    pause();
    staged = false;
    camera.stage(null);
    slider.value = 0;
    get("time").textContent = "0 s";
  }
  picker.addEventListener("change", stop);
  get("reset").addEventListener("click", stop);
  measure.addEventListener("click", pause);
}
reviewPage(JSON.parse(document.getElementById("data").textContent));
