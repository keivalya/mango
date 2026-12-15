import { compareSizes, dimensions } from "./dimensions.js";
import { driverView, motorView, offerChange, partRequests } from "./drive.js";
import { doodleQuestions, releaseAction } from "./release.js";
import { at, locate, outline, poses, same, sample, scene, tracked } from "./motion.js";
import { viewport } from "./viewport.js";

/** @typedef {{id:string, mass_g:number|null, source:string}} PartMass */
/** @typedef {{parts:PartMass[], status:string, missing:string[], centre_mm:number[], centre_bounds_mm:number[][],
 * support_mm:number[][], margin_mm:number, margin_lower_mm:number, inertia_kg_m2:number, total_g:number,
 * sourced_g:number, extras_g:number, model:string}} Balance */
/** @typedef {{name:string,instances:string[],part_number:string|null,quantity:number,unit:string,
 * quote:{unit_cents:number,seller:string,date:string,url:string}|null,extended_cents:number|null}} Cost */
/** @typedef {{id:string,status:string,detail:string,requirement:string|null,requirement_text:string|null,
 * shown:string|null,evidence:string,sources:string[],topic:string,parts:string[],at_s?:number|null}} Row */
/** @typedef {{title:string,detail:string,status:string,tier:number,requirement?:string|null,
 * requirement_text?:string|null,checks:string[],parts:string[],evidence?:string,sources:string[],action:string,
 * at_s?:number|null}} Finding */
/** @typedef {{state:string,revision:string,headline:string,finding:Finding|null,facts:Row[],
 * actions:{id:string,label:string,run?:string}[],approval:{allowed:boolean,reason:string},counts:Record<string,number>,
 * findings:Finding[],checks:Row[],candidate:string,run:string}} Decision */
/** @typedef {{id:string,candidate:string,approved:boolean,current:boolean}} Run */
/** @typedef {{candidate:string,history:Run[],intent:string,assumptions?:string[],downloads:string[],requirements:{id:string,text:string}[],
 * measurements?:{line:string,turn:number,sha256:string}[],
 * verification?:{result:string,plant?:string,firmware?:string},
 * drive?:{number:string,nets:number,counts:number,forward:number,quantity:number,driver?:string,pins?:string[][]},
 * decision:Decision,balance?:Balance,costs?:{lines:Cost[],known_subtotal_cents:number|null,basis:string,unpriced:string[]},
 * energy?:{duration_s:number,peak_rpm:number,energy_wh:number[]|null,repeat_runtime_h:number[]|null,auxiliary_a:number|null},
 * motion?:boolean,attempt?:string|null,attempts?:{id:string,attempt:string}[],geometry?:boolean,name?:string|null}} Summary */
/** @typedef {{measure:string,corner?:number,joint?:string,obstacle?:string,parts:string[],observed:number,limit:number,
 * unit:string,sample:Record<string,number>}} Failure */
/** @typedef {{at_s:number,label:string,kind:string,check?:string,first?:boolean,diagnosis?:string,parts?:string[],failure?:Failure|null}} Moment */
/** @typedef {{available:boolean,reason?:string,duration_s:number,timestep_s:number,samples:number,
 * trace:Record<string,number[]>,tool:{part:string,at:number[]}|null,
 * target:{requirement:string,tolerance_mm:number,path:number[][]}|null,
 * chains:Record<string,{joint:string,axis:number[],origin:number[]}[]>,
 * placement:{status:string,worst_mm:number|null},marks:Moment[],obstacles?:Obstacle[],motor?:Partial<Motion>,tests?:Partial<Motion>[]}} Motion */
/** @typedef {{id:string,requirement:string,clearance_mm:number,box?:{min:number[],max:number[]},
 * cylinder?:{at:number[],radius:number,height:number}}} Obstacle */
/** @typedef {{title:string, render:(body:HTMLElement)=>void, scroll?:number, restore?:number}} View */

const get = (id) => document.getElementById(id);
const canvas = document.querySelector("canvas");
const view = viewport(canvas, { select: choose, escape });
/** @type {Summary|null} */
let info = null;
/** @type {Run[]} */
let runs = [];
let partBounds = null;
let parts = [],
  selected = null,
  request = 0,
  run = "",
  inspecting = false,
  isolated = null,
  tool = "";
/** @type {View[]} */
let stack = [];
/** @type {HTMLElement|null} */
let opener = null;
/** Where the preview's origin sits in the plan's coordinates, when the build recorded it. */
let frameOrigin = null;

function node(tag, text, parent, css = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  if (css) element.className = css;
  parent.append(element);
  return element;
}
function button(text, parent, action, css = "") {
  const element = /** @type {HTMLButtonElement} */ (node("button", text, parent, css));
  element.onclick = action;
  return element;
}
function pair(parent, title, value, note = "") {
  const line = node("div", "", parent, "pair");
  node("span", title, line);
  const b = node("b", value, line);
  if (note) node("small", note, b);
  return line;
}
const usd = (cents) => (cents == null ? "Unpriced" : "$" + (cents / 100).toFixed(2));
const human = (key) => key.charAt(0).toUpperCase() + key.slice(1).replaceAll("_", " ");
const doodleParts = {
  deck: "Body",
  controller: "Controller",
  driver: "Motor driver",
  battery: "Battery",
  marker: "Pen",
  skid: "Glide",
  left_motor: "Left motor",
  right_motor: "Right motor",
  left_wheel: "Left wheel",
  right_wheel: "Right wheel",
};
function named(id) {
  if (demo && doodleParts[id]) return doodleParts[id];
  return parts.find((m) => m.id === id)?.name ?? id;
}
const MARKS = { fail: ["×", "Failed"], manual: ["◇", "Open"], pass: ["✓", "Passed"], state: ["!", "Attention"] };
function mark(status, parent) {
  const [symbol, word] = MARKS[status] ?? ["·", status];
  const tag = node("span", "", parent, "mark " + status);
  node("i", symbol, tag).setAttribute("aria-hidden", "true");
  node("span", word, tag);
  return tag;
}
function say(text) {
  get("announce").textContent = text;
}

// One temporary panel. Opening a task replaces it; Back returns one level and Close restores focus.
function render(scroll = 0, restore = -1) {
  const current = stack.at(-1);
  get("panel").hidden = false;
  document.body.dataset.panel = "open";
  context();
  get("panel-title").textContent = current.title;
  get("back").hidden = stack.length < 2;
  const body = get("body");
  body.replaceChildren();
  current.render(body);
  body.scrollTop = scroll;
  // Back returns focus to the row that opened the view, so a keyboard user keeps their place.
  const target = restore >= 0 ? body.querySelectorAll("button, a, input")[restore] : null;
  /** @type {HTMLElement} */ (target || get("panel-title")).focus({ preventScroll: restore >= 0 });
}
/** @param {View} next @param {HTMLElement|null} from */
function start(next, from) {
  opener = from ?? /** @type {HTMLElement} */ (document.activeElement);
  stack = [next];
  render();
}
/** @param {View} next */
function push(next) {
  const top = stack.at(-1);
  top.scroll = get("body").scrollTop;
  top.restore = [...get("body").querySelectorAll("button, a, input")].indexOf(document.activeElement);
  stack.push(next);
  render();
}
function back() {
  if (stack.length < 2) return close();
  stack.pop();
  render(stack.at(-1).scroll, stack.at(-1).restore);
}
function close() {
  stack = [];
  get("panel").hidden = true;
  document.body.dataset.panel = "";
  if (!inspecting) get("context").textContent = "";
  view.highlight(selected ? [selected] : []);
  const target = opener && opener.isConnected && !opener.closest("[hidden]") ? opener : canvas;
  opener = null;
  target.focus();
}
get("back").onclick = back;
// On a phone the result sits below the model, so the canvas ends where the sheet starts.
new ResizeObserver(() => document.body.style.setProperty("--result", get("result").offsetHeight + "px")).observe(
  get("result"),
);
get("close").onclick = close;

/** @returns {boolean} true when Escape did something */
function escape() {
  if (playback) return stopMotion(), true;
  if (trialActive) return choose(null), true;
  if (tool) return done(), true;
  if (!get("menu").hidden) return menu(false), true;
  if (stack.length > 1) return back(), true;
  if (stack.length) return close(), true;
  if (inspecting) return leave(), true;
  if (selected) return choose(null), true;
  return false;
}
document.addEventListener("keydown", (e) => {
  if (document.querySelector("dialog[open]")) return;
  if (e.key === "Escape" && e.target !== canvas && escape()) e.preventDefault();
});

// The default state: the model, one sentence and up to three actions.
function simpleReview() {
  return ["ready", "approved"].includes(info.decision.state) && !info.decision.counts.fail;
}

function overview() {
  const d = info.decision;
  const traced = demo && d.checks.some(row => row.id === "motion_path" && row.status === "pass");
  if (traced) return "Doodle traced the square in simulation.";
  if (d.checks.some(row => row.id === "motion_path" && row.status === "pass"))
    return "The robot followed its planned path in simulation.";
  if (d.counts.manual) return "Some checks still need a person.";
  if (!d.counts.pass) return "Open Review to see what’s been checked.";
  return "The automatic checks passed.";
}

function result() {
  composer?.showComparison();
  const d = info.decision;
  const simple = simpleReview();
  get("headline").textContent = simple ? "Your 3D model is ready" : d.headline;
  const finding = d.finding;
  get("finding").hidden = simple || !finding;
  get("mark").replaceChildren();
  if (!simple && finding) {
    mark(finding.status, get("mark"));
    get("finding-title").textContent = finding.title + ".";
    get("finding-detail").textContent = finding.detail.split(/(?<=\.) /)[0];
  }
  const row = get("actions");
  row.replaceChildren();
  // A part change leads with what changed, Compare and Undo. Parts and files stay one step away.
  const change = lastChange?.run === d.run && lastChange.status === "completed" && simple ? lastChange : null;
  if (change) get("headline").textContent = changed(change);
  d.actions.filter(action => !change || ["review", "inspect"].includes(action.id)).forEach((action, index) => {
    const handler = {
      review: (e) => start(reviewView(), e.currentTarget),
      inspect: (e) => inspect(e.currentTarget),
      export: (e) => start(exportView(), e.currentTarget),
      latest: () => switchRun(runs[0].id),
      // A failed run and the reviewable run name each other. Both open read-only.
      attempt: () => switchRun(action.run),
      reviewable: () => switchRun(action.run),
    }[action.id];
    const label = {
      inspect: "Explore parts", export: "Files", review: simple ? "Review" : action.label,
    }[action.id] || action.label;
    if (handler)
      button(label, row, handler, index || change || document.body.dataset.design ? "" : "primary").dataset.action =
        action.id;
  });
  // A failure of the request still open leads with a correction of the check that failed first.
  const first = finding && d.checks.filter((r) => r.status === "fail" && finding.checks.includes(r.id))
    .sort((a, b) => (a.at_s ?? Infinity) - (b.at_s ?? Infinity))[0];
  const part = first ? correctable(first.parts) : null;
  if (part) {
    const fix = button("Try correction", row, async () => {
      const id = run, words = await proposalFor(first);
      if (id === run) tryCorrection(first.id, part, words);
    }, "primary");
    fix.dataset.action = "correct";
    row.prepend(fix);
  }
  // A part change can be undone, failed or not: the rebuild returns to the part it replaced.
  if (lastChange?.undo && lastChange.run === d.run && !trialActive) {
    const undo = button("Undo change", row, undoChange);
    undo.title = `Rebuild with Pololu ${lastChange.from} again`;
    if (change) row.prepend(undo);
  }
  if (change) {
    const compare = button("Compare", row, (e) => compareChange(change, e.currentTarget), "primary");
    compare.dataset.action = "compare";
    row.prepend(compare);
  }
  const answered = simple ? composer?.answered(run) : null;
  if (answered) confirmFix(answered);
  get("revision").textContent = simple && runs.length === 1 && d.state === "ready" ? "" : d.revision;
  get("context").textContent = "";
  get("result").hidden = false;
}

// Inspection: the canvas toolbar appears with Fit, View tools, Parts and Back.
function inspect(from) {
  inspecting = true;
  document.body.dataset.mode = "inspect";
  get("viewbar").hidden = false;
  get("result").hidden = true;
  context();
  start(selected ? partView(selected) : partsView(), from);
  opener = get("actions").querySelector("[data-action=inspect]") ?? from;
}
function leave() {
  inspecting = false;
  document.body.dataset.mode = "";
  menu(false);
  if (tool) done();
  get("viewbar").hidden = true;
  if (isolated) showAll();
  choose(null, false);
  stack = [];
  get("panel").hidden = true;
  document.body.dataset.panel = "";
  get("context").textContent = "";
  get("result").hidden = false;
  /** @type {HTMLElement} */ (get("actions").querySelector("[data-action=inspect]") ?? canvas).focus();
}
// While the result card is out of view, the header keeps the leading finding as context.
function context() {
  const finding = info?.decision.finding;
  get("context").textContent = finding && !simpleReview() ? finding.title : "";
}
get("fit").onclick = () => view.fit();
get("partlist").onclick = (e) => start(partsView(), /** @type {HTMLElement} */ (e.currentTarget));
get("leave").onclick = leave;
get("tools").onclick = () => menu(get("menu").hidden);
function menu(open) {
  get("menu").hidden = !open;
  get("tools").setAttribute("aria-expanded", String(open));
  if (open) /** @type {HTMLElement} */ (get("menu").querySelector("button")).focus();
}
for (const item of /** @type {NodeListOf<HTMLButtonElement>} */ (document.querySelectorAll("#menu button"))) {
  item.onclick = () => {
    const key = item.dataset.tool;
    if (key === "reset") view.reset();
    if (key === "top") view.top();
    if (key === "in") return view.zoom(1.2);
    if (key === "out") return view.zoom(1 / 1.2);
    menu(false);
    if (key === "explode" || key === "section") return setting(key);
    get("tools").focus();
  };
}
// A tool replaces the menu with its one parameter and Done. The cut position shows only while slicing.
function setting(key) {
  tool = key;
  const amount = /** @type {HTMLInputElement} */ (get("amount"));
  const section = key === "section";
  get("amount-label").textContent = section ? "Section along X" : "Explode";
  amount.min = section ? "-50" : "0";
  amount.max = section ? "50" : "100";
  amount.value = String(section ? (view.cut ?? 0) : Math.round(view.spread * 100) || 100);
  amount.oninput = () => {
    const value = Number(amount.value);
    if (section) view.section(value);
    else view.explode(value / 100);
    get("amount-value").textContent = section ? value + "%" : value + "%";
  };
  amount.oninput(null);
  get("viewbar").hidden = true;
  get("setting").hidden = false;
  amount.focus();
}
function done() {
  if (tool === "section") view.section(null);
  tool = "";
  get("setting").hidden = true;
  get("viewbar").hidden = !inspecting;
  get("tools").focus();
}
get("done").onclick = done;

function choose(id, announce = true) {
  if (trialActive && !demo) return;
  if (trialActive) {
    view.highlight(id ? [id] : []);
    get("part-name").textContent = id ? named(id) : "";
    return;
  }
  selected = id;
  view.highlight(id ? [id] : []);
  if (announce) say(id ? "Selected " + named(id) : "Selection cleared");
  if (!id) return;
  if (!inspecting) return inspect(canvas), void (opener = canvas);
  start(partView(id), opener ?? canvas);
}
function showAll() {
  for (const m of parts) m.input.checked = true;
  if (isolated) view.restore(isolated);
  isolated = null;
  view.redraw();
}

/** @returns {View} */
function partsView() {
  return {
    title: `Parts · ${parts.length}`,
    render(body) {
      if (canChangeMotors()) partSearch(body);
      const list = node("div", "", body, "rows");
      list.dataset.rows = "parts";
      for (const m of parts) {
        const row = button("", list, () => {
          if (!m.input.checked) {
            m.input.checked = true;
            view.redraw();
          }
          selected = m.id;
          view.highlight([m.id]);
          push(partView(m.id));
        });
        row.classList.toggle("selected", m.id === selected);
        node("i", "", row, "swatch").style.backgroundColor = m.color;
        node("span", named(m.id), row);
        if (!m.input.checked) node("small", "Hidden", row);
        else if (composer?.board(m.id)) node("small", "Change driver", row);
      }
      if (parts.some((m) => !m.input.checked)) button("Show all", body, () => (showAll(), render()), "wide");
    },
  };
}
/** @returns {View} */
function partView(id) {
  const part = parts.find((m) => m.id === id);
  return {
    title: named(id),
    render(body) {
      const canEdit = composer && simpleReview() && !trialActive;
      // A catalog part leads with what each alternative would change, and changes in one step.
      const slot = id === "driver" && canChangeDriver() ? "driver"
        : MOTORS.includes(id) && canChangeMotors() ? "motor" : null;
      const board = canEdit && composer.board(id);
      const offers = slot || board ? node("div", "", body, "swaps") : null;
      const actions = node("div", "", body, "inline");
      if (isolated) button("Show all", actions, () => (showAll(), view.highlight([id]), render()), "primary");
      else
        button("Show only this part", actions, () => {
          isolated = view.save();
          for (const m of parts) m.input.checked = m === part;
          view.fit();
          say("Showing only " + part.name);
          render();
        }, canEdit || slot ? "" : "primary");
      button(part.input.checked ? "Hide" : "Show", actions, () => {
        part.input.checked = !part.input.checked;
        view.redraw();
        render();
      });
      const block = node("section", "", body);
      if (board) {
        const summary = info;
        offerChange(offers, summary, "driver", board.boards,
          number => read("jobs/board/" + encodeURIComponent(id) + "/" + number).catch(() => null),
          number => {
            leave();
            showAll();
            composer.swap(id, number, summary.candidate);
          }, switchRun, board.number);
      } else if (slot) {
        offerChange(offers, info, slot, slot === "driver" ? drivers : motors, n => propose(slot, n), changeDrive,
          switchRun);
        button("Wiring and details", offers, slot === "driver" ? openDriver
          : () => push(motorView(info, motors, changeDrive, null, n => propose("motor", n))), "wide");
      } else if ((id === "driver" || MOTORS.includes(id)) && info.drive && motors.length && !trialActive) {
        const reviewable = info.decision.actions.find(action => action.id === "reviewable");
        if (reviewable) {
          node("p", "Changes start from the last reviewed version.", block, "quiet");
          button("Open run " + reviewable.run, block, () => switchRun(reviewable.run), "wide");
        }
      }
      const changes = node("div", "", block, "part-actions");
      if (info.candidate && Object.hasOwn(partBounds ?? {}, id)) {
        button("Dimensions", changes, () => dimensions(read, run, info.candidate, parts, id, named(id)));
      }
      if (canEdit) {
        button("Change this part", changes, () => {
          leave();
          showAll();
          composer.selectPart({ id, name: named(id), base: info.candidate });
        }, board ? "" : "primary");
      }
      if (!info.attempt && runs.some(row => Number(row.id) < Number(run))) {
        button("Compare", changes, () => comparePart(id, run));
      }
      const details = node("details", "", block);
      node("summary", "Technical details", details);
      if (named(id) !== part.name) pair(details, "Name", part.name);
      pair(details, "Part ID", part.id);
      const exact = Object.hasOwn(partBounds ?? {}, id);
      const [low, high] = exact ? partBounds[id] : [part.low, part.high];
      pair(details, "Size", high.map((v, k) => +(v - low[k]).toFixed(3)).join(" × ") + " mm",
        exact ? "STEP bounds" : "Mesh estimate");
      const body_ = info.balance?.parts?.find((row) => row.id === id);
      if (body_)
        pair(details, "Mass", body_.mass_g ? body_.mass_g + " g" : "Unknown",
          body_.mass_g == null ? "Missing" : body_.source === "estimated" ? "Estimated" : "From records");
      const line = info.costs?.lines.find((row) => row.instances.includes(id));
      if (line?.part_number) pair(details, "Part number", line.part_number, "From records");
      if (line) pair(details, "Unit price", line.quote ? usd(line.quote.unit_cents) : "Unpriced",
        line.quote ? `${line.quote.seller}, ${line.quote.date}` : "");
      const related = info.decision.checks.filter((row) => row.parts.includes(id));
      if (related.length) evidenceList(details, "Checks about this part", related);
    },
  };
}
function evidenceList(body, title, rows) {
  const block = node("section", "", body);
  node("h3", title, block);
  const list = node("div", "", block, "rows");
  list.dataset.rows = title;
  for (const row of rows) {
    const item = button("", list, () => push(evidenceView(row)));
    mark(row.status, item);
    node("span", human(row.id), item);
    if (row.shown) node("b", row.shown, item);
  }
}
/** @returns {View} */
function evidenceView(row) {
  return {
    title: human(row.id),
    render(body) {
      const block = node("section", "", body);
      mark(row.status, block);
      node("p", row.detail, block);
      if (row.requirement) pair(block, "Requirement", row.requirement, row.requirement_text ?? "");
      if (row.shown) pair(block, "Observed", row.shown);
      if (fixed?.run === run && fixed.check === row.id)
        pair(block, "Before", fixed.before, "Run " + fixed.from + " · failed");
      pair(block, "Evidence", row.evidence);
      pair(block, "Revision", info.decision.revision.split(" · ")[0], info.candidate);
      if (row.parts.length) pair(block, "Parts", row.parts.map(named).join(", "));
      if (info.motion && row.at_s != null)
        button(`Show first failure, ${row.at_s.toFixed(3)} s`, block, (e) => play(e, row.at_s)).dataset.action = "failure";
      const part = row.status === "fail" ? correctable(row.parts) : null;
      if (part) {
        button("Try correction", block, async () => {
          const id = run, words = await proposalFor(row);
          if (id === run) tryCorrection(row.id, part, words);
        }).dataset.action = "correct";
      }
      study(body, row.id);
      files(body, row.sources);
    },
  };
}
// The estimates behind the balance and energy checks, with the assumptions they rest on.
function study(body, id) {
  const b = info.balance,
    e = info.energy;
  if (id === "static_balance" && b?.status === "estimate") {
    const block = node("section", "", body);
    node("h3", "Estimate", block);
    pair(block, "Support margin", b.margin_mm.toFixed(2) + " mm", "Lower bound " + b.margin_lower_mm.toFixed(2) + " mm");
    pair(block, "Scenario mass", b.total_g + " g", b.sourced_g + " g from records");
    pair(block, "Yaw inertia", b.inertia_kg_m2.toPrecision(3) + " kg·m²", "Estimated");
    node("p", b.model, block, "quiet");
  }
  if (id === "motion_energy" && e?.energy_wh) {
    const block = node("section", "", body);
    node("h3", "Estimate", block);
    pair(block, "Cycle", e.duration_s + " s");
    pair(block, "Energy per cycle", e.energy_wh.map((n) => (1000 * n).toFixed(3)).join("–") + " mWh", "Estimated");
    pair(block, "Peak wheel speed", e.peak_rpm.toFixed(1) + " rpm", "Simulated");
    if (e.repeat_runtime_h)
      pair(block, "Repeated cycles", e.repeat_runtime_h.map((n) => n.toFixed(1)).join("–") + " h",
        e.auxiliary_a != null ? `Assumes ${e.auxiliary_a} A auxiliary current` : "Estimated");
    node("p", "Uses its own assumed mass and inertia, separate from the balance study.", block, "quiet");
  }
}
function files(body, names) {
  const block = node("section", "", body);
  node("h3", "Supporting files", block);
  for (const name of names) {
    if (info.downloads.includes(name)) {
      const link = node("a", name, block, "file");
      link.href = run + "/" + name;
      link.download = name;
    } else node("p", name + (name.endsWith(".json") || name.endsWith(".csv") ? " · in the run folder" : ""), block, "file");
  }
}

/** @returns {View} */
function reviewView() {
  if (!simpleReview()) return technicalView();
  return {
    title: "Review",
    render(body) {
      const block = node("section", "", body, "lead");
      node("h3", overview(), block);
      if (info.motion) button("Play motion", block, play, "primary").dataset.action = "motion";
      if (demo) {
        const questions = doodleQuestions(info);
        if (questions.length) {
          node("h3", "Still to check in real life", block);
          const list = node("ul", "", block);
          for (const question of questions) node("li", question, list);
        }
      } else if (info.decision.finding) {
        node("h3", info.decision.finding.title, block);
      }
      if (!trialActive) releaseAction(body, info, push, refresh);
      const links = node("div", "", body, "rows");
      if (frameOrigin && info.candidate && !trialActive)
        button("Dimensions", links, () => dimensions(read, run, info.candidate, parts, null, "Assembly dimensions"));
      if (canChangeMotors())
        button("Drive motors", links, () => push(motorView(info, motors, changeDrive, null, n => propose("motor", n))));
      if (canChangeDriver()) button("Motor driver", links, openDriver);
      if (info.costs) button("Estimated cost", links, () => push(costsView()));
      if (runs.length + (info.attempts?.length ?? 0) > 1) button("History", links, () => push(historyView()));
      if (info.decision.actions.some(action => action.id === "export"))
        button("Files", links, () => push(exportView()));
      button("Technical details", links, () => push(technicalView())).dataset.action = "details";
    },
  };
}

/** @returns {View} */
function technicalView() {
  const d = info.decision;
  return {
    title: "Technical details",
    render(body) {
      const finding = d.finding;
      if (finding) {
        const block = node("section", "", body, "lead");
        mark(finding.status, block);
        node("h3", finding.title, block);
        node("p", finding.detail, block);
        if (finding.requirement) node("p", `${finding.requirement} · ${finding.requirement_text ?? ""}`, block, "quiet");
        if (finding.parts.length) node("p", "Parts: " + finding.parts.map(named).join(", "), block, "quiet");
        view.highlight(finding.parts.filter((id) => parts.some((m) => m.id === id)));
        const lead = finding.checks.length === 1 && finding.checks[0] === "static_balance" && info.balance;
        const replay = info.motion && (finding.at_s != null || finding.checks.includes("controller_verification"));
        if (replay) {
          const show = button("Show the failure", block, (e) => play(e, finding.at_s), "primary");
          show.dataset.action = "failure";
        }
        if (lead) button("Review mass inputs", block, () => push(massView()), "primary");
        else if (finding.checks.length) {
          const rows = d.checks.filter((row) => finding.checks.includes(row.id));
          const open = () => push(rows.length === 1 ? evidenceView(rows[0]) : groupView(finding));
          button("See evidence", block, open, replay ? "" : "primary");
        }
      }
      if (d.facts.length) evidenceList(body, "Results", d.facts);
      if (info.measurements?.length) {
        const section = node("section", "", body);
        const details = node("details", "", section);
        node("summary", "Reference measurements (" + info.measurements.length + ")", details);
        for (const item of info.measurements) {
          node("p", item.line, details);
          node("small", "Request " + item.turn + " · " + item.sha256.slice(0, 12), details);
        }
      }
      const more = node("section", "", body);
      node("h3", "More", more);
      const list = node("div", "", more, "rows");
      list.dataset.rows = "tasks";
      const counts = d.counts;
      /** @type {Array<[string,string,()=>View]>} */
      const tasks = [
        ["Checks", `${counts.fail} failed · ${counts.manual} open · ${counts.pass} passed`, checksView],
        ["Costs", info.costs ? costLine() : "No saved estimate", costsView],
        ["History", `${runs.length} reviewable run${runs.length === 1 ? "" : "s"}` +
          (info.attempts?.length ? ` · ${info.attempts.length} failed` : ""), historyView],
      ];
      for (const [title, note, make] of tasks) {
        const item = button("", list, () => push(make()));
        node("span", title, item);
        node("small", note, item);
      }
      if (info.motion) {
        const item = button("", list, play);
        item.dataset.action = "motion";
        node("span", "Motion", item);
        node("small", "Replay the saved simulation", item);
      }
      const note = node("p", "", body, "quiet");
      note.textContent = d.approval.allowed
        ? document.documentElement.dataset.workspace === "review"
          ? `Read-only review. To approve in the terminal: mango approve PROJECT ${info.candidate}.`
          : "Return to Review to approve this design."
        : "Approval: " + d.approval.reason;
    },
  };
}
const costLine = () =>
  `${usd(info.costs.known_subtotal_cents)} priced so far · ${info.costs.unpriced.length} unpriced`;
/** @returns {View} */
function groupView(finding) {
  return {
    title: finding.title,
    render(body) {
      if (finding.requirement) {
        const block = node("section", "", body);
        pair(block, "Requirement", finding.requirement, finding.requirement_text ?? "");
        pair(block, "Evidence", finding.evidence);
      }
      evidenceList(body, "Checks", info.decision.checks.filter((row) => finding.checks.includes(row.id)));
      files(body, finding.sources);
    },
  };
}
/** @returns {View} */
function checksView() {
  return {
    title: "Checks",
    render(body) {
      const brief = node("details", "", body, "brief");
      node("summary", "Original brief", brief);
      node("p", info.intent, brief);
      const rank = { fail: 0, manual: 1, pass: 2 };
      const rows = [...info.decision.checks].sort((a, b) => (rank[a.status] ?? 3) - (rank[b.status] ?? 3));
      for (const requirement of info.requirements) {
        const mine = rows.filter((row) => row.requirement === requirement.id);
        if (mine.length) evidenceList(body, `${requirement.id} · ${requirement.text}`, mine);
      }
      const other = rows.filter((row) => !row.requirement);
      if (other.length) evidenceList(body, "Other checks", other);
    },
  };
}
/** @returns {View} */
function costsView() {
  return {
    title: "Costs",
    render(body) {
      const cost = info.costs;
      const block = node("section", "", body);
      if (!cost) return void node("p", "This run has no saved price estimate.", block);
      node("h3", costLine(), block);
      node("p", cost.basis + " Not a total.", block, "quiet");
      const list = node("div", "", block, "rows");
      list.dataset.rows = "costs";
      for (const line of cost.lines) {
        const item = button("", list, () => push(quoteView(line)));
        node("span", line.name, item);
        node("b", usd(line.extended_cents), item);
      }
    },
  };
}
/** @returns {View} */
function quoteView(line) {
  return {
    title: line.name,
    render(body) {
      const block = node("section", "", body);
      pair(block, "Quantity", `${line.quantity} ${line.unit}`);
      pair(block, "Part number", line.part_number ?? "None recorded");
      if (!line.quote) return void node("p", "No quotation recorded. Unpriced lines stay out of the subtotal.", block);
      pair(block, "Unit price", usd(line.quote.unit_cents), "From records");
      pair(block, "Line", usd(line.extended_cents));
      pair(block, "Seller", line.quote.seller, line.quote.date);
      node("p", "Listing: " + line.quote.url, block, "quiet");
      files(body, ["costs.csv", "costs.json"]);
    },
  };
}
/** @returns {View} */
function historyView() {
  return {
    title: "History",
    render(body) {
      const list = node("div", "", body, "rows");
      list.dataset.rows = "runs";
      // Failed runs that kept their evidence sit among the reviewable ones, newest first.
      const failed = (info.attempts ?? []).map((row) => ({ id: row.id, failed: true }));
      const rows = [...runs, ...failed].sort((a, b) => Number(b.id) - Number(a.id));
      for (const row of rows) {
        const item = button("", list, () => switchRun(row.id));
        node("span", "Run " + row.id, item);
        const notes = "failed" in row
          ? ["Failed · not reviewable"]
          : [row.current ? "Latest" : "Previous revision", row.approved ? "Approved" : ""];
        node("small", notes.filter(Boolean).join(" · "), item);
        if (row.id === run) item.setAttribute("aria-current", "true");
      }
    },
  };
}
/** @returns {View} */
function massView() {
  const b = info.balance;
  return {
    title: "Mass inputs",
    render(body) {
      const block = node("section", "", body);
      support(block, b);
      node(
        "p",
        `Top view. The dot marks the estimated centre of mass and the dashed box shows where it could shift. ` +
          `Nominal margin ${b.margin_mm.toFixed(2)} mm. Lower bound ${b.margin_lower_mm.toFixed(2)} mm.`,
        block,
      );
      const list = node("section", "", body);
      node("h3", `Part masses · ${b.total_g} g scenario`, list);
      for (const row of b.parts)
        pair(list, named(row.id), row.mass_g == null ? "Unknown" : row.mass_g + " g",
          row.mass_g == null ? "Missing" : row.source === "estimated" ? "Estimated" : "From records");
      if (b.extras_g) pair(list, "Unmodeled items", b.extras_g + " g", "Estimated");
      node("p", b.model, list, "quiet");
      files(body, ["balance.json"]);
    },
  };
}
/** @returns {View} */
function exportView() {
  return {
    title: info.decision.state === "approved" ? "Files" : "Draft files",
    render(body) {
      if (!trialActive) releaseAction(body, info, null, refresh);
      const labels = {
        "assembly.step": "3D model", "costs.csv": "Cost estimate", "connections.csv": "Wiring",
        "quantities.csv": "Parts list", "energy.csv": "Power use", "balance.json": "Balance",
      };
      const list = node("div", "", body, "rows");
      list.dataset.rows = "files";
      const details = node("details", "", body, "brief");
      node("summary", "Technical details", details);
      for (const file of [...info.downloads, "manifest.json"]) {
        const link = node("a", labels[file] || file, labels[file] ? list : details, "file");
        if (labels[file]) node("small", file.split(".").pop().toUpperCase(), link);
        link.href = run + "/" + file;
        link.download = file;
      }
      node("p", "STEP keeps the original part positions. The 3D view centers them for display.", details, "quiet");
    },
  };
}
function support(block, balance) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 250 154");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Top view of the supports with the estimated centre of mass and its bounds");
  const [min, max] = balance.centre_bounds_mm;
  const points = [...balance.support_mm, min, max];
  const xs = points.map((p) => p[0]),
    ys = points.map((p) => p[1]);
  const scale = Math.min(202 / (Math.max(...xs) - Math.min(...xs)), 106 / (Math.max(...ys) - Math.min(...ys)));
  const x = (v) => 125 + scale * (v - (Math.max(...xs) + Math.min(...xs)) / 2);
  const y = (v) => 77 - scale * (v - (Math.max(...ys) + Math.min(...ys)) / 2);
  function shape(name, attrs) {
    const el = document.createElementNS(svg.namespaceURI, name);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    svg.append(el);
  }
  shape("polygon", {
    points: balance.support_mm.map((p) => [x(p[0]), y(p[1])].join(",")).join(" "),
    fill: "#d7e6e0",
    stroke: "#397361",
    "stroke-width": 1.5,
  });
  for (const p of balance.support_mm) shape("circle", { cx: x(p[0]), cy: y(p[1]), r: 4, fill: "#397361" });
  shape("rect", {
    x: x(min[0]),
    y: y(max[1]),
    width: (max[0] - min[0]) * scale,
    height: (max[1] - min[1]) * scale,
    fill: "none",
    stroke: "#8a5a00",
    "stroke-dasharray": "4 3",
  });
  shape("circle", {
    cx: x(balance.centre_mm[0]),
    cy: y(balance.centre_mm[1]),
    r: 6,
    fill: "#ffac21",
    stroke: "#714500",
    "stroke-width": 1.3,
  });
  block.append(svg);
}

// Motion playback replays the saved trace: the server has checked it against this run's files.
// Nothing is simulated, rebuilt or written. Parts move only when the saved joints reproduce the
// recorded tool position, and only in a preview that records its origin; otherwise paths only.
const INK = [39, 40, 36],
  TRACE = [200, 110, 0],
  WALL = [102, 101, 94],
  FAIL = [168, 50, 31];
let playback = null,
  motionTicket = 0;
const clock = (s) => s.toFixed(2) + " s";
const mm = (n) => n.toFixed(2);
function moment(m) {
  if (m.diagnosis) return m.kind === "test" ? "Fault test" : "Check failed";
  if (m.kind === "failure") return human(m.check) + " fails" + (m.first ? " first" : "");
  return m.label;
}
// The same instant as a recorded mark. Both come from simulation.json, so they agree exactly.
const limit = (n, unit) => n + (unit === "deg" ? "°" : unit === "s" ? " s" : " mm");
/** A value beside its limit, with enough decimals to show which side of it the value lies. @param {Failure} f */
function reading(f) {
  const digits = f.unit === "deg" ? 1 : 3;
  const close = Math.abs(f.observed - f.limit) < 0.5 * 10 ** -digits && f.observed !== f.limit;
  const text = f.observed.toFixed(close ? 6 : digits).replace(/0+$/, "").replace(/\.$/, "");
  return limit(text, f.unit);
}
/** What a check measured at its first failure, in words. @param {Failure} f */
function measured(f) {
  const who = f.parts.map(named).join(", ");
  const value = reading(f),
    bound = limit(f.limit, f.unit);
  if (f.measure === "path_error") return `${who} is ${value} from the requested path, beyond the ${bound} limit.`;
  if (f.measure === "corner_error")
    return `${who} misses corner ${f.corner}. At its closest it is ${value} away, beyond the ${bound} limit.`;
  if (f.measure === "closure") return `${who} ends ${value} from the last point, beyond the ${bound} limit.`;
  if (f.measure === "rotation_angle") {
    if (f.observed * f.limit < 0) return `${who} is turning the wrong way.`;
    return `${who} turned ${value}. It should have reached ${bound} by now.`;
  }
  if (f.measure === "rotation_duration") return `${who} took ${value} to turn. The requested time was ${bound}.`;
  if (f.measure === "joint_angle") return `${human(f.joint)} reaches ${value}, its limit, moving ${who}.`;
  if (f.measure === "gap" && f.limit === 0) return `${who} touches obstacle ${human(f.obstacle)}.`;
  return `${who} comes within ${value} of obstacle ${human(f.obstacle)}, inside the ${bound} clearance.`;
}

/**
 * One proposed correction for a failure: what the check needs, in words the reviewer can edit.
 * @param {string} check @param {Failure|null} f @param {Row} [row]
 */
function proposal(check, f, row) {
  if (f) {
    const who = f.parts.map(named).join(", "),
      bound = limit(f.limit, f.unit);
    if (f.measure === "path_error") return `Keep ${who} within ${bound} of the requested path.`;
    if (f.measure === "corner_error") return `Make ${who} pass within ${bound} of corner ${f.corner}.`;
    if (f.measure === "closure") return `Make ${who} finish within ${bound} of the last point.`;
    if (f.measure === "rotation_duration") return `Make ${who} finish the turn in ${bound}.`;
    if (f.measure === "rotation_angle") return f.observed * f.limit < 0
      ? `Reverse the direction of ${who} and keep the requested speed.`
      : `Keep ${who} turning at the requested constant speed.`;
    if (f.measure === "joint_angle") return `Keep ${human(f.joint)} within its ${bound} limit.`;
    return f.limit ? `Keep ${who} at least ${bound} from obstacle ${human(f.obstacle)}.`
      : `Keep ${who} clear of obstacle ${human(f.obstacle)}.`;
  }
  const first = (row?.detail ?? "").split(/(?<=\.) /)[0].replace(/[^.!?]$/, "$&.");
  return `Fix ${human(check).toLowerCase()}.` + (first ? " " + first[0].toUpperCase() + first.slice(1) : "");
}
// The newest run failed for the request still open, so one of its failures can be answered by a
// correction aimed at a part it names. Returns that part, or null. The service checks all of it again.
/** @param {string[]} ids */
function correctable(ids) {
  if (trialActive || !composer?.correctable() || !info?.attempt || info.attempts?.[0]?.attempt !== info.attempt)
    return null;
  if (runs.some((row) => Number(row.id) > Number(run))) return null;
  return ids.find((id) => parts.some((m) => m.id === id)) ?? null;
}
/**
 * The proposal for a failed row, from the replay's recorded failure when the run has one.
 * @param {Row} row @returns {Promise<string>}
 */
async function proposalFor(row) {
  if (info.motion && row.at_s != null) {
    try {
      /** @type {Motion} */
      const record = await read(run + "/motion");
      const mark = record.available ? record.marks.find((m) => m.check === row.id && m.failure) : null;
      if (mark) return proposal(row.id, mark.failure);
    } catch {
      // The check's own detail still makes a proposal.
    }
  }
  return proposal(row.id, null, row);
}
// A run that corrected a failure says so on its result: the check, its value then and now.
/** @type {{run:string, check:string, from:string, before:string}|null} */
let fixed = null;
/** @param {{run:string, check:string}} answered */
async function confirmFix(answered) {
  const id = run,
    now = info.decision.checks.find((r) => r.id === answered.check);
  let before = "";
  try {
    /** @type {{decision:Decision}} */
    const earlier = await read(answered.run + "/summary");
    before = earlier.decision.checks.find((r) => r.id === answered.check)?.shown ?? "";
  } catch {
    // The earlier run may be unreadable now. The result still names it.
  }
  if (id !== run || !now) return;
  fixed = before ? { run: id, check: now.id, from: answered.run, before } : null;
  get("mark").replaceChildren();
  mark(now.status, get("mark"));
  get("finding-title").textContent = `${human(now.id)} ${now.status === "pass" ? "passes" : "changed"}.`;
  get("finding-detail").textContent =
    before && now.shown ? `${before} in run ${answered.run}, now ${now.shown}.` : `It failed in run ${answered.run}.`;
  get("finding").hidden = false;
}
function tryCorrection(check, part, words) {
  if (trialActive || !composer?.correctable()) return say("The request is already being corrected.");
  if (playback) stopMotion(false);
  if (inspecting) leave();
  if (stack.length) close();
  composer.correct({ attempt: info.attempt, check, part, name: named(part), label: human(check), proposal: words });
  say(`Correcting ${human(check)} for ${named(part)}. Edit the request, then choose Correct.`);
}

/** @param {Event} e @param {number} [when] seconds to open at, such as a check's first failure */
async function play(e, when) {
  const from = /** @type {HTMLElement} */ (e.currentTarget);
  const ticket = ++motionTicket,
    id = run;
  say("Reading the saved motion…");
  /** @type {Motion} */
  let record;
  try {
    record = await read(id + "/motion");
  } catch (error) {
    record = /** @type {Motion} */ ({ available: false, reason: error.message });
  }
  if (ticket !== motionTicket || id !== run || !info || !from.isConnected) return;
  const trace = record.trace;
  const drives = record.available && trace.x_mm.some((x, i) => x !== trace.x_mm[0] || trace.y_mm[i] !== trace.y_mm[0]);
  const showParts = record.available && Boolean(frameOrigin) && record.placement.status !== "mismatch";
  if (record.available && !showParts && !record.tool && !drives)
    record = { ...record, available: false, reason: "This run’s 3D preview predates motion playback. Rebuild to replay it." };
  if (!record.available) {
    say("");
    return push({
      title: "Motion",
      render(body) {
        const block = node("section", "", body, "lead");
        node("h3", "This run’s motion can’t be replayed", block);
        node("p", record.reason, block);
      },
    });
  }
  enter(record, showParts, drives, when);
}

function enter(record, showParts, drives, when) {
  const top = stack.at(-1);
  if (top) {
    top.scroll = get("body").scrollTop;
    top.restore = [...get("body").querySelectorAll("button, a, input")].indexOf(document.activeElement);
  }
  const origin = showParts ? frameOrigin : [0, 0, 0];
  const z = record.tool?.at[2] ?? 0;
  const ideal = record;
  const motor = ideal.motor ? { ...ideal, ...ideal.motor } : null;
  record = motor && when == null ? motor : ideal;
  const tests = (motor?.tests ?? []).map(test => ({ ...ideal, ...test }));
  if (when == null) record = [record, ...tests].find(r => r.marks[0]?.diagnosis && r.marks[0].kind === "failure") ?? record;
  const picker = /** @type {HTMLSelectElement} */ (get("fault-tests"));
  picker.hidden = !tests.length;
  picker.replaceChildren(new Option("Fault tests", ""));
  tests.forEach((test, i) => picker.add(new Option(test.marks[0].label, String(i))));
  playback = {
    tests,
    ideal,
    motor,
    record,
    origin,
    showParts,
    drives,
    stride: 1,
    time: 0,
    playing: false,
    frame: 0,
    last: 0,
    requested: (record.target?.path ?? []).map(([x, y]) => [x - origin[0], y - origin[1], z - origin[2]]),
    walls: (record.obstacles ?? []).map((o) => ({ id: o.id, edges: outline(o, origin) })),
    track: [],
    stack,
    opener,
    camera: view.save(),
    hidden: parts.filter((m) => !m.input.checked),
    lit: "",
  };
  get("motion-source").hidden = !motor;
  setTrace(record);
  stack = [];
  get("panel").hidden = true;
  document.body.dataset.panel = "";
  document.body.dataset.mode = "motion";
  get("result").hidden = true;
  view.highlight([]);
  for (const m of parts) m.input.checked = showParts;
  view.stage(scene(playback, parts));
  // Look down on the floor the path is drawn on. Back restores the earlier camera.
  if (!showParts) view.top();
  else view.orbit(0, Math.max(0, 0.95 - view.save().tilt));

  const legend = get("play-legend");
  legend.replaceChildren();
  const keys = playback.requested.length ? [["dashed", "Requested path"]] : [];
  if (playback.walls.length) keys.push(["wall", playback.walls.length === 1 ? "Obstacle" : "Obstacles"]);
  for (const [css, text] of [...keys, ["solid", "Simulated path"]]) {
    const item = node("span", "", legend);
    node("i", "", item, css);
    item.append(text);
  }
  const note = record.placement.status === "mismatch"
    ? `Paths only: the saved joints miss the recorded tool path by ${mm(record.placement.worst_mm)} mm.`
    : !showParts
      ? "Paths only: this run’s 3D preview predates motion playback. Rebuild to see the parts move."
      : record.placement.status === "unchecked"
        ? "This run records no tool point, so part positions are unchecked."
        : "";
  get("play-note").textContent = note;
  get("play-note").hidden = !note;
  get("play").textContent = "Play";
  const opening = when == null ? record.marks.find(m => m.diagnosis && m.kind === "failure") : record.marks.find((m) => m.kind === "failure" && same(m.at_s, when));
  seek(opening ? opening.at_s : 0);
  get("playinfo").hidden = get("playbar").hidden = false;
  if (!opening) {
    get("play").focus();
    return say(`Motion ready, ${clock(record.duration_s)}, paused at the start.`);
  }
  get("time").focus(); // Page Up and Page Down then move on to the other marked moments
  if (opening.diagnosis) return say(opening.diagnosis);
  say(`Motion paused where ${human(opening.check)} first fails, at ${opening.at_s.toFixed(3)} s.`);
}

// Keep the camera, requested path and playback clock shared between both recordings.
function setTrace(record) {
  const p = playback;
  p.record = record;
  const picker = /** @type {HTMLSelectElement} */ (get("fault-tests"));
  picker.selectedIndex = p.tests.indexOf(record) + 1;
  p.stride = Math.max(1, Math.ceil(record.samples / 4000));
  p.track = [];
  for (let i = 0; i < record.samples; i += p.stride) p.track.push(tracked(p, at(record, i)));
  get("ideal-motion").setAttribute("aria-pressed", String(record === p.ideal));
  get("motor-motion").setAttribute("aria-pressed", String(record === p.motor));
  const slider = /** @type {HTMLInputElement} */ (get("time"));
  slider.max = String(record.duration_s);
  const ticks = get("ticks");
  ticks.replaceChildren();
  for (const m of record.marks) {
    const tick = node("i", "", ticks, m.kind + (m.first ? " first" : ""));
    tick.style.left = (100 * m.at_s) / record.duration_s + "%";
    tick.title = moment(m);
  }
}

function jumpEvent(record) {
  pause();
  setTrace(record);
  const mark = record.marks[0];
  seek(mark.at_s);
  say(moment(mark) + ". " + mark.diagnosis);
}
get("fault-tests").onchange = e => {
  const picker = /** @type {HTMLSelectElement} */ (e.target);
  if (!picker.value) return switchTrace(true);
  jumpEvent(playback.tests[Number(picker.value)]);
};
get("jump-event").onclick = () => {
  jumpEvent(playback.record);
  get("time").focus();
};

function switchTrace(useMotor) {
  const p = playback;
  if (!p?.motor) return;
  const next = useMotor ? p.motor : p.ideal;
  if (next.marks[0]?.diagnosis) return jumpEvent(next);
  if (next === p.record) return;
  setTrace(next);
  seek(p.time);
  if (p.playing && p.time >= next.duration_s) pause();
  say(useMotor ? "Showing the saved motor model." : "Showing ideal motion.");
}
get("ideal-motion").onclick = () => switchTrace(false);
get("motor-motion").onclick = () => switchTrace(true);

function seek(time) {
  const p = playback,
    record = p.record;
  p.time = Math.min(record.duration_s, Math.max(0, time));
  const { index, value } = sample(p.record, p.time);
  const tool = record.tool;
  const now = tracked(p, value);
  /** @type {import("./viewport.js").Line[]} */
  const lines = [];
  if (p.requested.length) lines.push({ points: p.requested, rgb: INK, width: 1.5, dash: [6, 5] });
  // The obstacle a failure ran into is drawn in the failure colour while that instant is shown.
  const struck = record.marks.find((m) => m.failure?.obstacle && same(m.at_s, p.time))?.failure?.obstacle;
  for (const wall of p.walls)
    for (const points of wall.edges)
      lines.push(wall.id === struck ? { points, rgb: FAIL, width: 2.5 } : { points, rgb: WALL, width: 1.5 });
  lines.push({ points: [...p.track.slice(0, Math.floor(index / p.stride) + 1), now], rgb: TRACE, width: 2.5 });
  view.pose(p.showParts ? poses(p, parts, value) : new Map(), { lines, dots: [{ at: now, rgb: TRACE }], moving: p.playing });

  const times = record.trace.time_s;
  const exact = record.marks.find((m) => same(m.at_s, p.time));
  const here = exact ?? record.marks.find((m) => !m.diagnosis && Math.abs(m.at_s - p.time) < ((times[1] ?? 1) - times[0]) / 2);
  failed(exact?.diagnosis || exact?.kind === "failure" ? exact : null);
  get("jump-event").hidden = !record.marks[0]?.diagnosis || Boolean(exact) || p.playing;
  let status;
  if (tool) {
    status = `${named(tool.part)} at (${mm(value("tool_x_mm"))}, ${mm(value("tool_y_mm"))}) mm`;
    // At a path failure the card below gives the exact distance, so the rounded one is left out.
    if (record.target && exact?.failure?.measure !== "path_error")
      status += ` · ${mm(value("path_error_mm"))} mm from the requested path`;
  } else if (p.drives) {
    status = `Drive centre at (${mm(value("x_mm"))}, ${mm(value("y_mm"))}) mm`;
  } else {
    const joints = record.channels.filter((name) => name.endsWith("_deg") && name !== "heading_deg");
    status = joints.map((name) => `${human(name.slice(0, -4))} ${value(name).toFixed(1)}°`).join(" · ");
  }
  const line = get("play-status");
  line.replaceChildren();
  if (here) node("b", moment(here), line).after(" · ");
  line.append(exact?.diagnosis ? (exact.parts?.map(named).join(", ") || exact.label) : status);
  const slider = /** @type {HTMLInputElement} */ (get("time"));
  slider.value = String(p.time);
  const shown = exact?.diagnosis || exact?.kind === "failure" ? p.time.toFixed(3) + " s" : clock(p.time); // To the millisecond
  get("clock").textContent = `${shown} / ${clock(record.duration_s)}`;
  if (!p.playing) {
    const words = exact?.failure ? ". " + measured(exact.failure) : "";
    const marked = here ? ", " + moment(here) : "";
    slider.setAttribute("aria-valuetext", `${shown} of ${clock(record.duration_s)}${marked}${words}`);
  }
}
// At a failing instant: what failed against its limit, the parts it concerns and how exact the pose is.
/** @param {Moment|null} mark */
function failed(mark) {
  const box = get("play-failure"),
    p = playback;
  box.hidden = !mark;
  const lit = (mark?.parts ?? mark?.failure?.parts ?? []).filter(id => parts.some(m => m.id === id));
  if (lit.join() !== p.lit) view.highlight(lit);
  p.lit = lit.join();
  if (!mark) return;
  box.replaceChildren();
  if (mark.diagnosis) {
    box.textContent = mark.diagnosis;
    return;
  }
  if (mark.failure) {
    box.append(measured(mark.failure));
    const between = !p.record.trace.time_s.some((t) => same(t, mark.at_s));
    const how = "Exact pose at the failing instant" + (between ? ", between two saved samples." : ".");
    node("small", how, box);
    const part = correctable(mark.failure.parts);
    if (part) {
      const words = proposal(mark.check, mark.failure);
      button("Try correction", box, () => tryCorrection(mark.check, part, words)).dataset.action = "correct";
    }
  } else {
    box.append(human(mark.check) + " fails here.");
    node("small", "Pose interpolated from the saved samples. Rebuild to record the exact pose and parts.", box);
  }
}

function tick(now) {
  const p = playback;
  if (!p?.playing) return;
  const next = p.time + Math.min(0.25, (now - p.last) / 1000);
  p.last = now;
  if (next >= p.record.duration_s) {
    seek(p.record.duration_s);
    return pause();
  }
  seek(next);
  p.frame = requestAnimationFrame(tick);
}
function resume() {
  const p = playback;
  if (p.time >= p.record.duration_s) seek(0);
  p.playing = true;
  p.last = performance.now();
  get("play").textContent = "Pause";
  p.frame = requestAnimationFrame(tick);
}
function pause() {
  const p = playback;
  if (!p?.playing) return;
  p.playing = false;
  cancelAnimationFrame(p.frame);
  get("play").textContent = "Play";
  seek(p.time); // Redraw at full resolution
}
function stopMotion(restore = true) {
  const p = playback;
  if (!p) return;
  motionTicket++;
  cancelAnimationFrame(p.frame);
  playback = null;
  document.body.dataset.mode = "";
  get("playinfo").hidden = get("playbar").hidden = true;
  view.stage(null);
  for (const m of parts) m.input.checked = !p.hidden.includes(m);
  view.restore(p.camera);
  view.highlight(selected ? [selected] : []);
  get("result").hidden = false;
  if (!restore) return;
  stack = p.stack;
  opener = p.opener;
  if (stack.length) render(stack.at(-1).scroll, stack.at(-1).restore);
  else canvas.focus();
}
get("play").onclick = () => (playback.playing ? pause() : resume());
get("stop-motion").onclick = () => stopMotion();
get("time").oninput = () => {
  const time = Number(/** @type {HTMLInputElement} */ (get("time")).value);
  pause();
  seek(time);
};
// Arrows move 0.1 s, Shift and an arrow one sample, Page Up and Page Down to the next marked moment.
get("time").onkeydown = (e) => {
  const p = playback,
    times = p.record.trace.time_s,
    end = p.record.duration_s,
    t = p.time;
  const forward = ["ArrowRight", "ArrowUp", "PageUp", "End"].includes(e.key);
  if (!["ArrowRight", "ArrowUp", "ArrowLeft", "ArrowDown", "PageUp", "PageDown", "Home", "End"].includes(e.key)) return;
  e.preventDefault();
  let next;
  if (e.key === "Home" || e.key === "End") next = forward ? end : 0;
  else if (e.key.startsWith("Page")) {
    const at = p.record.marks.map((m) => m.at_s);
    next = forward ? (at.find((s) => s > t + 1e-9) ?? end) : (at.reverse().find((s) => s < t - 1e-9) ?? 0);
  } else if (e.shiftKey) {
    const index = locate(times, t);
    next = forward ? (times[index + 1] ?? end) : times[times[index] < t ? index : index - 1] ?? 0;
  } else next = t + (forward ? 0.1 : -0.1);
  pause();
  seek(next);
};

async function read(route) {
  const res = await fetch(route);
  if (!res.ok) throw new Error("Artifact missing or changed. Rebuild and reopen Studio.");
  return res.json();
}
function switchRun(id) {
  composer?.clear();
  // Versions of one robot share the camera, so a change stays where the reviewer was looking.
  if (info && canvas.style.visibility === "visible" && !previewCamera) previewCamera = view.save();
  run = id;
  return load();
}
async function load() {
  const n = ++request;
  const message = get("message");
  // A run opened from the result card or the demo keeps keyboard focus on the new result's actions.
  const fromDemo = message.contains(document.activeElement) || get("actions").contains(document.activeElement);
  message.hidden = false;
  message.textContent = "Reading assembly…";
  canvas.style.visibility = "hidden";
  get("empty").hidden = true;
  stopMotion(false);
  const keep = stack.at(-1)?.title ?? "";
  const keepOpener = opener;
  if (inspecting) leave();
  else if (stack.length) close();
  get("result").hidden = true;
  info = null;
  parts = [];
  selected = null;
  isolated = null;
  try {
    const summary = await read((run || "latest") + "/summary");
    if (n !== request) return;
    const id = run || summary.decision.run;
    // A build that stopped before CAD has no model. Its summary is the whole diagnosis.
    const model = summary.geometry === false ? null : await read(id + "/model");
    if (n !== request) return;
    run = id;
    info = summary;
    runs = summary.history;
    parts = view.load(model ?? { size: [1, 1, 1], meshes: [] });
    partBounds = model?.part_bounds_mm ?? null;
    frameOrigin = Array.isArray(model?.origin_mm) ? model.origin_mm : null;
    if (previewCamera) {
      view.restore(previewCamera);
      previewCamera = null;
    }
    const name = model?.name ?? summary.name ?? "Assembly";
    get("name").textContent = name;
    document.title = name + " · Mango Studio";
    result();
    canvas.style.visibility = model ? "visible" : "hidden";
    get("empty").hidden = Boolean(model);
    message.hidden = true;
    if (fromDemo) get("actions").querySelector("button")?.focus({ preventScroll: true });
    say(simpleReview() ? overview() : info.decision.headline);
    if (keep === "History") {
      start(reviewView(), keepOpener);
      push(historyView());
    }
  } catch (error) {
    if (n === request) message.textContent = error.message;
  }
}
// Returning to the tab rechecks the open run: the design may have been edited or rebuilt meanwhile.
async function refresh() {
  if (!info) return;
  const n = ++request;
  try {
    const summary = await read(run + "/summary");
    if (n !== request || !info) return;
    get("message").hidden = true;
    const changed = JSON.stringify(summary) !== JSON.stringify(info);
    info = summary;
    runs = summary.history;
    if (!changed) return;
    stopMotion();
    const historyOpen = stack.at(-1)?.title === "History";

    // Panel renderers capture evidence. Recreate them before presenting changed results.
    const focused = document.activeElement?.getAttribute("data-action");
    result();
    if (inspecting) {
      get("result").hidden = true;
      context();
      if (stack.length) start(selected ? partView(selected) : partsView(), canvas);
    } else if (stack.length) {
      start(reviewView(), get("actions").querySelector("[data-action=review]"));
      if (historyOpen) push(historyView());
    } else if (focused) {
      const actions = get("actions");
      const target = actions.querySelector(`[data-action="${focused}"]`) || actions.querySelector("button");
      /** @type {HTMLElement|null} */ (target)?.focus();
    }
    say(simpleReview() ? overview() : info.decision.headline);
  } catch (error) {
    if (n !== request) return;
    stopMotion(false);
    if (inspecting) leave();
    else if (stack.length) close();
    info = null;
    canvas.style.visibility = "hidden";
    get("empty").hidden = true;
    get("result").hidden = true;
    get("message").hidden = false;
    get("message").textContent = error.message;
  }
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") pause();
  if (document.visibilityState === "visible") {
    if (trialActive) return;
    if (info) refresh();
    else if (!trialActive && !get("message").hidden) load();
  }
});

// A managed demo can exist before its first assembly. Only the server grants write access.
let demo = false;
let trialActive = false;
let token = "";
let stream;
const message = get("message");

let previewReady = false;
let previewPending = false;
let previewCamera = null;
get("left").onclick = () => view.orbit(-Math.PI / 6, 0);
get("right").onclick = () => view.orbit(Math.PI / 6, 0);
get("reset-preview").onclick = () => {
  view.reset();
  choose(null);
};

async function preview() {
  if (previewReady) {
    canvas.style.visibility = "visible";
    return;
  }
  if (previewPending) return;
  previewPending = true;
  try {
    const model = await read("doodle.json");
    if (!trialActive) return;
    view.load(model);
    previewReady = true;
    get("intro").hidden = false;
    canvas.style.visibility = "visible";
  } catch {
    // An older server may still be serving the new client. Keep the build available.
    say("Reopen Studio to enable the 3D preview.");
  } finally {
    previewPending = false;
  }
}

function card(title, label = "", action = null, note = "") {
  const restore = message.contains(document.activeElement);
  document.body.dataset.trial = label === "Stop" ? "working" : "idle";
  message.replaceChildren();
  const heading = node("h1", title, message);
  if (note) node("p", note, message, "note");
  if (label) {
    const next = button(label, message, action, label === "Stop" ? "stop" : "primary");
    if (restore) next.focus({ preventScroll: true });
  } else if (restore) {
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
  }
}

function disconnected() {
  stream?.close();
  card("Studio disconnected", "Reconnect", connect);
}

let motors = [];
let drivers = [];
const MOTORS = ["left_motor", "right_motor"];
/** @typedef {{job:string, operation:string, part:string, from:string, to:string, base:string,
 *   run:string|null, status:string, undo:string|null}} Change */
/** @type {Change|null} */
let lastChange = null;
/** While a part change rebuilds: what it does, and the run kept on screen meanwhile. */
let changing = null;
/** The stage a rebuild reached, and which run the reviewer is still looking at. */
function kept(stage) {
  const run = changing?.run ? "Run " + changing.run + " stays on screen until the new version is ready." : "";
  return [stage && stage + ".", run].filter(Boolean).join(" ");
}
async function refreshChange() {
  lastChange = (await read("jobs/session").catch(() => null))?.change ?? null;
}
/** @param {{operation:string, part:string, to:string}} change */
function changed(change) {
  const what = change.part === "driver" ? "Driver" : "Motors";
  return what + (change.operation === "undo" ? " back to Pololu " : " changed to Pololu ") + change.to;
}
/** @param {{operation:string, part:string, to:string, base:string}} change */
function rebuilding(change) {
  const what = change.part === "driver" ? "driver" : "both motors";
  return {
    title: (change.operation === "undo" ? "Changing " + what + " back to Pololu " : "Changing " + what + " to Pololu ")
      + change.to,
    run: change.base.split("-")[0],
  };
}
// Before and after a change, side by side: the numbers that moved, the wiring and the 3D comparison.
async function compareChange(change, from) {
  try {
    const before = await read(change.base.split("-")[0] + "/summary");
    if (!info || lastChange !== change) return;
    start(change.part === "driver"
      ? driverView(info, drivers, changeDrive, comparePart, before, n => propose("driver", n))
      : motorView(info, motors, changeDrive, before, n => propose("motor", n)), from);
  } catch {
    say("The earlier version is unavailable.");
  }
}

function undoChange() {
  const change = lastChange;
  if (!change?.undo || trialActive) return;
  if (inspecting) leave();
  else close();
  trialActive = true;
  changing = rebuilding({ operation: "undo", part: change.part, to: change.from, base: change.undo });
  get("result").hidden = true;
  message.hidden = false;
  card(changing.title, "", null, kept(""));
  submitJob("jobs", crypto.randomUUID(), { undo: change.job, base: change.undo });
}
function canChangeMotors() {
  return !trialActive && simpleReview() && info.drive && motors.some(m => m.number === info.drive.number);
}

function canChangeDriver() {
  return canChangeMotors() && drivers.some(board => board.number === info.drive.driver);
}

function partSearch(body) {
  const form = document.createElement("form");
  form.className = "part-search";
  form.innerHTML = `<input type="search" aria-label="Find a replacement part" maxlength="100" required>
    <button type="submit">Check</button><div role="status"></div>`;
  body.append(form);
  const field = form.querySelector("input");
  const example = motors.find(m => m.number !== info.drive.number);
  field.placeholder = example ? "Try Pololu " + example.number : "Find a part";
  const results = form.querySelector("div");
  field.oninput = () => results.replaceChildren();
  function preview({part, number}) {
    if (!canChangeMotors()) return;
    // Back should return to search, even if the temporary choice buttons are gone.
    field.focus({ preventScroll: true });
    if (part === "driver" && canChangeDriver())
      push(driverView(info, drivers, changeDrive, comparePart, null, n => propose("driver", n), number));
    if (part === "motor")
      push(motorView(info, motors, changeDrive, null, n => propose("motor", n), number));
  }
  form.onsubmit = event => {
    event.preventDefault();
    const matches = partRequests(field.value, info.drive, motors, canChangeDriver() ? drivers : []);
    if (matches.length === 1) return preview(matches[0]);
    results.textContent = matches.length ? "Which part?" : "No match. Try a part number or choose below.";
    for (const match of matches) {
      const label = match.part === "driver" ? "Driver" : "Both motors";
      button(label + " · Pololu " + match.number, results, () => preview(match), "wide").type = "button";
    }
  };
}

function openDriver() {
  push(driverView(info, drivers, changeDrive, comparePart, null, n => propose("driver", n)));
}

/** The pre-build check of one part against the newest reviewed run. Reading it changes nothing. */
async function propose(part, number) {
  try {
    const response = await fetch("jobs/proposal/" + part + "/" + encodeURIComponent(number));
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

function changeDrive(number, summary, field = "motor") {
  if (!canChangeMotors() || info.candidate !== summary.candidate) return;
  if (inspecting) leave();
  else close();
  trialActive = true;
  changing = rebuilding({ operation: "revise", part: field, to: number, base: summary.candidate });
  get("result").hidden = true;
  message.hidden = false;
  card(changing.title, "", null, kept(""));
  submitJob("jobs", crypto.randomUUID(), { [field]: number, base: summary.candidate });
}

async function submitJob(route, id = crypto.randomUUID(), payload = {}) {
  stream?.close();
  const control = message.querySelector("button");
  if (control?.getAttribute("aria-disabled") === "true") return;
  control?.setAttribute("aria-disabled", "true");
  try {
    const response = await fetch(route, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Mango-Token": token },
      body: JSON.stringify({ request: id, ...payload }),
    });
    if (response.status === 409 && payload.base) {
      changing = null;
      const { reason } = await response.json().catch(() => ({}));
      const [title, note] = {
        inputs: ["Project files changed", "Your edits are safe. Start a fresh example to change parts."],
        model: ["Driver model unavailable", "Check the local driver files before starting a fresh example."],
        blocked: ["Part doesn’t fit", "Open the part again to see which check failed."],
        stale: ["Design changed", "Refresh to open the newest version."],
      }[reason] ?? ["Change unavailable", "Refresh to check the current design."];
      card(title, "Refresh", () => location.reload(), note);
      return;
    }
    if (response.status === 409) return connect();
    if (!response.ok) return disconnected();
    const { job } = await response.json();
    watch(job);
  } catch {
    card("Connection interrupted", "Retry", () => submitJob(route, id, payload));
  }
}

async function watch(job) {
  stream?.close();
  const route = "jobs/" + job;
  function show(update) {
    if (update.state === "completed") {
      stream?.close();
      trialActive = false;
      if (previewReady || changing) previewCamera = view.save();
      get("intro").hidden = true;
      delete document.body.dataset.trial;
      changing = null;
      // The result card names the change and offers Compare and Undo.
      refreshChange().then(() => switchRun(update.run));
    } else if (update.state === "interrupted") {
      stream?.close();
      fetch("jobs/session").then(response => {
        if (!response.ok) throw new Error();
        return response.json();
      }).then(data => {
        if (data.job !== job) return connect();
        card("Build stopped", "Resume", () => submitJob(route + "/resume"));
      }).catch(disconnected);
    } else if (update.state === "failed") {
      stream?.close();
      changing = null;
      card("Doodle couldn’t finish");
      // A rebuild that fails is kept as a failed run. Open it to show which check failed.
      Promise.all([read("attempts"), refreshChange()]).then(([[failed]]) => {
        const change = lastChange?.job === job && lastChange.status === "failed" ? lastChange : null;
        const id = change ? change.run : failed && Number(failed.id) > Number(run ?? 0) ? failed.id : null;
        if (change) trialActive = false;  // The change is over. Another change or an undo may start.
        if (!id) {
          if (change?.undo) card("Doodle couldn’t finish", "Undo change", undoChange);
          else if (change) card("Doodle couldn’t finish", "Back to the robot", () => switchRun(run));
          return;
        }
        get("intro").hidden = true;
        delete document.body.dataset.trial;  // Show the failed run with its name and number, not the intro
        return switchRun(id);
      }).catch(() => {});
    } else if (update.state === "stopping") {
      card("Stopping Doodle…");
    } else if (changing) {
      // The run the change starts from stays on screen, beside the stage the rebuild has reached.
      card(changing.title, "Stop", () => submitJob(route + "/stop"), kept(update.message));
    } else {
      card(update.stage === "cad" ? "Building Doodle" : "Getting ready", "Stop", () => submitJob(route + "/stop"));
    }
  }
  try {
    const response = await fetch(route);
    if (!response.ok) return disconnected();
    const current = await response.json();
    if (current.state !== "completed" && !changing) preview();
    show(current);
    if (["completed", "interrupted", "failed"].includes(current.state)) return;
    const source = new EventSource(route + "/events?after=" + current.sequence);
    stream = source;
    source.onerror = () => {
      if (stream === source) disconnected();
    };
    source.onmessage = (event) => {
      if (stream === source) show(JSON.parse(event.data));
    };
  } catch {
    disconnected();
  }
}

async function connect() {
  demo = true;
  trialActive = true;
  document.body.dataset.trial = "true";
  canvas.style.visibility = "hidden";
  get("name").textContent = "Doodle";
  try {
    const response = await fetch("jobs/session");
    if (!response.ok) return disconnected();
    const session = await response.json();
    token = session.token;
    motors = session.motors ?? [];
    drivers = session.drivers ?? [];
    lastChange = session.change ?? null;
    if (session.job && session.pending) {
      // Reopened during a part change: show the run it starts from, not the Doodle intro.
      changing = rebuilding(session.pending);
      try {
        parts = view.load(await read(changing.run + "/model"));
        canvas.style.visibility = "visible";
      } catch {
        changing = { ...changing, run: "" };
      }
    }
    if (session.job) return watch(session.job);
    preview();
    card(motors.length ? "Doodle with drive motors" : "Meet Doodle",
      motors.length ? "Build drive" : "Try Doodle", () => submitJob("jobs"));
  } catch {
    disconnected();
  }
}

// Compare a single stable part ID using two verified meshes and one shared camera.
let comparison;
/** @param {string} id @param {string} number @param {string} [earlier] a failed run a correction answered */
async function comparePart(id, number, earlier) {
  if (!comparison) {
    const dialog = document.createElement("dialog");
    dialog.id = "comparison";
    dialog.setAttribute("aria-labelledby", "compare-title");
    dialog.innerHTML = `
      <div class="bar"><h2 id="compare-title"></h2><button aria-label="Close comparison">×</button></div>
      <canvas tabindex="0" aria-label="Part comparison. Drag to turn, scroll to zoom."></canvas>
      <output></output>
      <div class="versions">
        <button>Before</button><button>After</button>
      </div>`;
    document.body.append(dialog);
    dialog.querySelector("button").onclick = () => dialog.close();
    const camera = viewport(dialog.querySelector("canvas"), { select() {}, escape: () => false, fitAll: true });
    comparison = { dialog, camera, generation: 0 };
    dialog.onclose = () => { comparison.generation++; };
  }
  const { dialog, camera } = comparison;
  const version = ++comparison.generation;
  const title = dialog.querySelector("h2");
  const controls = dialog.querySelector(".versions");
  const output = dialog.querySelector("output");
  const scene = dialog.querySelector("canvas");
  controls.hidden = scene.hidden = true;
  title.textContent = "Comparing…";
  output.textContent = "";
  dialog.showModal();
  try {
    const history = await read("runs");
    const index = history.findIndex(row => row.id === number);
    if (index < 0 || !(earlier || history[index + 1])) throw new Error();
    const previous = earlier || history[index + 1].id;
    const models = await Promise.all([previous, number].map(key => read(key + "/model")));
    if (comparison.generation !== version) return;
    const meshes = models.map(model => model.meshes.find(mesh => mesh.id === id));
    if (!meshes.every(Boolean)) {
      title.textContent = "Part missing from one version";
      return;
    }
    title.textContent = meshes[1].name;
    // Preview coordinates are relative to the assembly. Align the two part centers
    // and fit their union once so toggling never rescales a changed dimension away.
    const exact = models.every(model => Object.hasOwn(model.part_bounds_mm ?? {}, id));
    const bounds = meshes.map((mesh, index) => {
      if (exact) return models[index].part_bounds_mm[id];
      const low = [Infinity, Infinity, Infinity], high = low.map(() => -Infinity);
      for (const point of mesh.points) {
        for (let k = 0; k < 3; k++) {
          low[k] = Math.min(low[k], point[k]);
          high[k] = Math.max(high[k], point[k]);
        }
      }
      return [low, high];
    });
    const aligned = meshes.map((mesh, index) => {
      const [low, high] = bounds[index];
      const center = low.map((v, k) => (v + high[k]) / 2);
      return { ...mesh, points: mesh.points.map(point => point.map((x, i) => x - center[i])) };
    });
    scene.hidden = controls.hidden = false;
    const pair = camera.load({ size: models[1].size, meshes: aligned });
    output.textContent = (exact ? "" : "Mesh estimate · ") + compareSizes(bounds);
    const buttons = controls.querySelectorAll("button");
    function show(index) {
      pair.forEach((part, i) => {
        part.input.checked = index === i;
        buttons[i].setAttribute("aria-pressed", String(index === i));
      });
      camera.redraw();
    }
    buttons.forEach((button, i) => {
      button.textContent = i ? "After" : "Before";
      button.title = "Run " + (i ? number : previous + (earlier ? " (failed)" : ""));
      button.onclick = () => show(i);
    });
    show(1);
  } catch {
    if (comparison.generation === version) title.textContent = "Comparison unavailable";
  }
}

let composer;
async function startWorkspace() {
  const mode = document.documentElement.dataset.workspace;
  if (mode === "design") {
    const { design } = await import("./composer.js");
    composer = await design({
      choose,
      compare: comparePart,
      highlight: id => view.highlight(id ? [id] : []),
      current: () => info,
      openRun: switchRun,
      setBusy(busy) {
        trialActive = busy;
        document.body.toggleAttribute("data-building", busy);
      },
    });
    return;
  }
  if (mode === "example") {
    const back = document.createElement("a");
    back.id = "back-design";
    back.href = "../";
    back.textContent = "Back to design";
    document.querySelector("header").append(back);
    return connect();
  }
  if (mode === "doodle") return connect();
  // Already-running trial servers serve new assets without the workspace attribute.
  if (!mode) {
    try {
      if (!(await read("runs")).length) return connect();
    } catch {
      return disconnected();
    }
  }
  load();
}
startWorkspace();
