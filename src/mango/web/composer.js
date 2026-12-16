import { accountDialog, accountRequest, interruptedRecovery, loginFollowup, providerNotice } from "./account.js";
import { matchingMeasurements, referenceTool } from "./reference.js";
import { createBoardChanges } from "./component-changes.js";
import { createJobs } from "./jobs.js";
import { viewport } from "./viewport.js";

// A single prompt follows the user from a blank project to each revision.
export function design({ openRun, current, setBusy, highlight, compare, choose }) {
  const dock = document.createElement("div");
  dock.id = "design";
  dock.innerHTML = `
    <canvas id="starter" hidden tabindex="0" aria-label="Doodle. Drag or use arrow keys to rotate."></canvas>
    <h1>What should we build?</h1>
    <button type="button" id="undo-board" hidden>Undo</button>
    <button type="button" id="compare-change" hidden>Compare</button>
    <button type="button" id="provider-account" aria-haspopup="dialog" hidden></button>
    <details><summary>Conversation</summary><ol></ol></details>
    <button type="button" id="target-part" hidden></button>
    <p id="paused-request" hidden></p>
    <form>
      <textarea rows="2" required maxlength="3000" aria-label="Robot request"
        placeholder="A two-wheel rover that fits in my hand"></textarea>
      <strong role="status"></strong>
      <button type="submit" class="primary">Create</button>
    </form>
    <button type="button" id="try-doodle" hidden>Try Doodle</button>`;
  document.body.append(dock);
  const form = dock.querySelector("form");
  const input = dock.querySelector("textarea");
  const submit = form.querySelector("button");
  const starter = dock.querySelector("canvas");
  const demo = /** @type {HTMLButtonElement} */ (document.getElementById("try-doodle"));
  const shortcut = document.getElementById("compare-change");
  const undo = document.getElementById("undo-board");
  const providerButton = dock.querySelector("#provider-account");
  const paused = dock.querySelector("#paused-request");
  let showAccount;
  const changes = createBoardChanges({
    current, enabled: () => !input.disabled, read, submit: payload => send("jobs", payload),
  });
  const target = document.getElementById("target-part");
  let focus = null;
  // A recorded failure this correction answers: the failed run, its check and one part it names.
  let answer = null;
  function selectPart(part) {
    focus = part;
    answer = null;
    if (part) save("part", part);
    else save("part", null);
    target.hidden = !part;
    target.textContent = part ? part.name + " ×" : "";
    target.setAttribute("aria-label", part ? "Clear selection of " + part.name : "Clear selection");
    highlight(part?.id);
    showComparison();
    input.focus();
  }
  function aim(next) {
    answer = next;
    if (next) {
      focus = null;
      save("part", null);
    }
    target.hidden = !next;
    target.textContent = next ? next.name + " · " + next.label + " ×" : "";
    target.setAttribute("aria-label", next ? "Stop answering " + next.label + " for " + next.name : "Clear selection");
    highlight(next?.part);
    showComparison();
    input.focus();
  }
  target.onclick = () => (answer ? aim(null) : selectPart(null));
  const status = dock.querySelector("strong");
  const history = dock.querySelector("details");
  const list = dock.querySelector("ol");
  const heading = dock.querySelector("h1");
  const message = document.getElementById("message");
  message.hidden = true;
  document.querySelector("canvas").style.visibility = "hidden";
  let token, action, correction;
  const jobs = createJobs({
    read, connected, prepare, progress, finish,
    disconnect: () => display("Connection lost", "Reconnect", reconnect),
  });
  let measurements = [];
  const saved = document.createElement("button");
  saved.id = "saved-measurements";
  saved.type = "button";
  saved.hidden = true;
  form.before(saved);
  const reference = referenceTool(input, () => token, item => {
    if (measurements.length >= 8 || input.value.trimEnd().split("\n").includes(item.line)) return false;
    measurements.push(item);
    return true;
  });
  function syncMeasurements() {
    measurements = matchingMeasurements(measurements, input.value);
    save("measurements", measurements.length ? measurements : null);
    saved.hidden = input.hidden || !measurements.length;
    saved.textContent = measurements.length === 1 ? "1 measurement ×" : measurements.length + " measurements ×";
    saved.setAttribute("aria-label", "Remove measurement records and keep draft text");
  }
  saved.onclick = () => {
    measurements = [];
    syncMeasurements();
    input.focus();
  };
  let previewModel;
  let previewCamera;
  let account = null;
  let providerBlocked = false;
  let allowExample = true;

  async function preview() {
    try {
      previewModel ??= read("doodle.json");
      const model = await previewModel;
      if (demo.hidden) return;
      starter.hidden = false;
      if (!previewCamera) {
        previewCamera = viewport(starter, {
          select: id => previewCamera.highlight(id ? [id] : []),
          escape: () => false,
        });
        previewCamera.load(model);
      }
    } catch {
      starter.hidden = true; // The example can still build without its preview.
    }
  }

  window.addEventListener("pageshow", event => {
    if (event.persisted && demo.disabled) location.reload();
  });
  demo.onclick = async () => {
    if (demo.disabled) return;
    demo.disabled = true;
    submit.disabled = true;
    input.readOnly = true;
    demo.textContent = "Opening Doodle…";
    try {
      const response = await fetch("jobs/example", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Mango-Token": token },
        body: "{}",
      });
      if (!response.ok) throw new Error();
      location.assign("example/");
    } catch {
      demo.disabled = submit.disabled = input.readOnly = false;
      demo.textContent = "Retry Doodle";
    }
  };

  function showComparison() {
    const run = current()?.decision.run;
    const reply = Object.values(replies).find(item => item.run === run && item.part);
    shortcut.hidden = !reply || input.disabled || !!focus || !!answer || !!correction;
    undo.onclick = shortcut.hidden ? null : changes.undoAction();
    undo.hidden = !undo.onclick;
    shortcut.onclick = reply ? () => compare(reply.part, run, reply.corrects?.run) : null;
  }
  /** @type {Record<string, {run:string, part?:string, corrects?:{run:string, attempt:string, check:string}}>} */
  let replies = {};
  // The list floats over the model and its actions, so it closes like a menu: outside or with Escape.
  // A comparison opened from the list keeps it open for the next step.
  document.addEventListener("pointerdown", event => {
    const target = event.target instanceof Element ? event.target : null;
    const inside = target && (history.contains(target) || target.closest("dialog"));
    if (history.open && !inside) history.open = false;
  }, true);
  history.addEventListener("keydown", event => {
    if (event.key !== "Escape" || !history.open) return;
    event.stopPropagation();
    history.open = false;
    history.querySelector("summary").focus();
  });
  // A reused localhost port may serve another project. Storage is optional in private tabs.
  let workspace;
  // An incognito desktop window gets a new origin on every open. Only its bound
  // service can persist draft text. Keep at most one save in flight.
  let savedDraft, savingDraft;
  function syncDraft() {
    if (savedDraft === undefined) return;
    savingDraft ??= writeDraft().finally(() => { savingDraft = null; });
    return savingDraft;
  }
  async function writeDraft() {
    try {
      while (savedDraft !== input.value) {
        const text = input.value;
        const response = await fetch("jobs/draft", {
          method: "POST", keepalive: true,
          headers: { "Content-Type": "application/json", "X-Mango-Token": token },
          body: JSON.stringify({ text, previous: savedDraft }),
        });
        if (!response.ok) throw new Error();
        savedDraft = text;
      }
    } catch {
      if (!input.disabled) {
        status.textContent = "Draft saved in this window only";
        status.hidden = false;
      }
    }
  }
  function save(name, value) {
    if (!workspace) return;
    if (name === "draft" && savedDraft !== undefined) return void syncDraft();
    const key = "mango:" + workspace + ":" + name;
    try {
      if (value) sessionStorage.setItem(key, JSON.stringify(value));
      else sessionStorage.removeItem(key);
    } catch { /* Keep the live editor usable even when browser storage is blocked. */ }
  }
  function restore(name) {
    try {
      return JSON.parse(sessionStorage.getItem("mango:" + workspace + ":" + name) ?? "null");
    } catch {
      save(name, null);
      return null;
    }
  }
  input.oninput = () => {
    if (providerBlocked) {
      providerBlocked = false;
      edit();
    }
    save("draft", input.value);
    syncMeasurements();
  };

  async function recheckProvider() {
    submit.disabled = true;
    status.textContent = "Checking providers…";
    status.hidden = false;
    try {
      const data = await read("jobs/session");
      if (data.job !== jobs.job) return reconnect();
      applySession(data);
      if (account?.available) return edit();
      showProviderNotice();
    } catch {
      display("Connection lost", "Reconnect", reconnect);
    }
  }

  function showProviderNotice() {
    const notice = providerNotice(account);
    providerBlocked = true;
    providerButton.hidden = true;
    status.textContent = notice.status;
    status.hidden = false;
    submit.textContent = notice.label;
    submit.disabled = false;
    submit.hidden = false;
    action = recheckProvider;
  }

  function accountSession() {
    return { token, job: jobs.job, account };
  }

  function openAccount(initial, ready = () => input.focus(), refresh = recheckProvider) {
    showAccount ??= accountDialog();
    showAccount(accountSession(), initial, ready, refresh);
  }

  function offerAccount(ready, refresh) {
    if (savedDraft === undefined) return;
    providerButton.hidden = false;
    providerButton.textContent = account.available ? account.label : "Set up";
    providerButton.setAttribute("aria-label", account.available ? account.label + " account" : "Set up provider");
    providerButton.onclick = () => {
      const initial = !account.available ? "missing" : account.can_check ? "check" : "unknown";
      openAccount(initial, ready, refresh);
    };
  }

  async function launchLogin(jobId) {
    const name = account?.label || "provider";
    display(`Opening ${name} sign-in…`, "", null);
    try {
      const response = await fetch("jobs/provider/login", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Mango-Token": token },
        body: "{}",
      });
      if (response.status === 409) return reconnect();
      if (!response.ok) throw new Error();
      const launched = await response.json();
      const next = loginFollowup(launched, Boolean(jobId));
      display(next.status, next.label, next.kind === "resume" ? () => send("jobs/" + jobId + "/resume") : edit);
    } catch {
      display("Connection lost", "Reconnect", reconnect);
    }
  }

  function display(text, label, handler, editing = false) {
    providerBlocked = false;
    providerButton.hidden = paused.hidden = true;
    if (editing) {
      offerAccount();
      history.open = false;
    }
    status.textContent = text;
    status.hidden = editing;
    input.hidden = input.disabled = !editing;
    reference.hidden = !editing;
    syncMeasurements();
    submit.textContent = label;
    submit.disabled = !label;
    submit.hidden = !label;
    action = handler;
    const first = !current() && !jobs.job && editing;
    heading.hidden = !first;
    demo.hidden = !first || !allowExample;
    if (first && allowExample) preview();
    else starter.hidden = true;
    showComparison();
    document.body.dataset.design = current() ? "model" : "new";
    input.placeholder = current() ? "What would you like to change?" : "A two-wheel rover that fits in my hand";
  }

  function edit() {
    setBusy(false);
    display("", correction ? "Correct" : current() ? "Update" : "Create", () => {
      const prompt = input.value.trim();
      if (!prompt) return input.focus();
      if (current()?.decision.state === "previous" && !correction) {
        return display("Editing requires the latest design", "Open latest", reconnect);
      }
      if (current()?.attempt && !correction) {
        // A failed run is evidence only. Changes start from the run that reached review.
        const back = current().decision.actions.find(item => item.id === "reviewable")?.run;
        return back
          ? display("Changes start from run " + back, "Open run " + back, () => openRun(back).then(edit))
          : display("This run failed before review", "Refresh", reconnect);
      }
      const base = current()?.candidate;
      if (correction && answer) {
        if (!account?.available) return showProviderNotice();
        const { attempt, check, part } = answer;
        return send("jobs", { prompt, correct: correction, attempt, check, part });
      }
      if (correction) {
        if (!account?.available) return showProviderNotice();
        return send("jobs", { prompt, correct: correction });
      }
      // Exact catalog requests preview the same checked choice as selecting the board in 3D.
      const matches = changes.matches(prompt, focus);
      if (matches.length === 1) return choose(matches[0]);
      if (matches.length > 1) return display("Select a driver on the model", "Back", edit);
      if (!account?.available) return showProviderNotice();
      if (focus) {
        if (base !== focus.base) {
          selectPart(null);
          return display("Select the part again", "Edit", edit);
        }
        return send("jobs", { prompt, base, part: focus.id });
      }
      send("jobs", base ? { prompt, base } : { prompt });
    }, true);
  }

  form.onsubmit = event => {
    event.preventDefault();
    if (!submit.disabled) action?.();
  };
  input.onkeydown = event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  };

  async function read(path) {
    const response = await fetch(path);
    if (!response.ok) throw new Error();
    return response.json();
  }

  function applySession(data) {
    if (workspace && workspace !== data.workspace) throw new Error("Workspace changed");
    if (!workspace) {
      workspace = data.workspace;
      savedDraft = data.draft;
      const draft = savedDraft ?? restore("draft");
      if (typeof draft === "string") input.value = draft;
      const records = restore("measurements");
      if (Array.isArray(records)) measurements = records.filter(item => typeof item?.line === "string");
    }
    token = data.token;
    allowExample = data.example !== false;
    account = data.account ?? {
      provider: data.provider ?? null,
      label: data.provider ?? "",
      available: Boolean(data.provider),
      state: data.provider ? "installed" : "missing",
      login: "",
      needs_provider: true,
    };
    changes.restore(data);
    replies = data.replies ?? {};
    history.hidden = !data.turns.length;
    list.replaceChildren();
    for (const [index, turn] of data.turns.entries()) {
      const item = document.createElement("li");
      item.textContent = turn;
      const reply = data.replies?.[index + 1];
      if (reply) {
        const result = document.createElement("div");
        result.textContent = (index ? "Updated " : "Created ") + reply.name + " · " + reply.run;
        item.append(result);
        if (reply.part) {
          const button = document.createElement("button");
          button.textContent = "Compare";
          // A correction compares with the failed run it answered, not the earlier reviewable one.
          button.onclick = () => compare(reply.part, reply.run, reply.corrects?.run);
          item.append(button);
        }
        if (reply.corrects) {
          const check = reply.corrects.check.replace(/_/g, " ");
          const note = document.createElement("small");
          note.textContent = "Corrects " + check + " from run " + reply.corrects.run;
          result.after(note);
          const evidence = document.createElement("button");
          evidence.textContent = "Open run " + reply.corrects.run;
          evidence.onclick = () => openRun(reply.corrects.run);
          item.append(evidence);
        }
      }
      list.append(item);
    }
  }

  // Keep the prompt or saved request visible during the check. Neither a
  // confirmed login nor a canceled dialog should start work on its own.
  async function canSend(ready, refresh) {
    dock.inert = true;
    const label = submit.textContent;
    submit.textContent = "Checking…";
    let result;
    try {
      await syncDraft();
      result = await accountRequest("check", accountSession());
    } catch {
      result = { state: "disconnected" };
    } finally {
      dock.inert = false;
      submit.textContent = label;
    }
    if (result.state === "disconnected") {
      display("Connection lost", "Reconnect", reconnect);
      return false;
    }
    if (result.state === "changed" || result.state === "missing") {
      reconnect();
      return false;
    }
    if (result.state === "signed_out") {
      // The inert dock lost focus during the check. Give the native dialog
      // a return target so Escape goes straight back to the request.
      (input.hidden ? submit : input).focus();
      openAccount("signed_out", ready, refresh);
      return false;
    }
    return true;
  }

  async function send(route, payload = {}) {
    if (route === "jobs" && payload.prompt && !payload.measurements) {
      const matches = matchingMeasurements(measurements, payload.prompt);
      if (matches.length) payload = {...payload, measurements: matches};
    }
    if (route === "jobs" && payload.prompt && account?.can_check && !await canSend()) return;
    return jobs.submit({ route, token, payload }, {
      sending() {
        setBusy(true);
        display("Saving…", "", null);
      },
      retry: resend => display("Connection lost", "Retry", resend),
      rejected(status, reason) {
        if (reason === "exists") {
          setBusy(false);
          return display("That folder already exists. Choose a new folder.", "Back", edit);
        }
        if (reason === "provider") {
          setBusy(false);
          if (route.endsWith("/resume")) return reconnect();
          edit();
          if (account) account = { ...account, available: false, state: "missing" };
          return showProviderNotice();
        }
        if (status === 409) return display("This design changed", "Refresh", reconnect);
        if (status === 400 || status === 413) {
          const message = payload.measurements ? "Check the measurements or remove them and retry." : "Try a shorter request";
          return display(message, "Edit", edit);
        }
        display("Connection lost", "Reconnect", reconnect);
      },
      accepted() {
        correction = null;
        if (route === "jobs") {
          history.hidden = false;
          const item = document.createElement("li");
          const named = focus?.name ?? answer?.name;
          item.textContent = payload.undo ? "Restoring driver" : payload.board ? "Changing to Pololu " + payload.board
            : named ? named + " · " + payload.prompt : payload.prompt;
          if (focus) selectPart(null);
          if (answer) aim(null);
          list.append(item);
          if (changes.consumesDraft(payload, input.value)) {
            input.value = "";
            save("draft", null);
            syncMeasurements();
          }
        }
      },
    });
  }

  function connected(data) {
    correction = null;
    if (data.job) return;
    applySession(data);
    edit();
    if (matchMedia("(pointer: fine)").matches) input.focus();
  }

  async function prepare(data, active) {
    applySession(data);
    setBusy(true);
    if (current()) return;
    const runs = await read("runs");
    if (active() && runs.length) await openRun(runs[0].id);
  }

  function progress(update) {
    if (update.state === "stopping") return display("Stopping…", "", null);
    const stage = { cad: "Building in 3D", repair: "Adjusting the design", requirements: "Planning" };
    display(stage[update.stage] || "Getting started", "Stop", () => send("jobs/" + update.job + "/stop"));
  }

  async function finish(update, data, active) {
    if (update.state === "completed") {
      // Read the reply first, so the result can say what this run corrected.
      applySession(data);
      display("Opening model…", "", null);
      await openRun(update.run);
      if (!active()) return;
      if (!current()) return display("Model unavailable", "Retry", reconnect);
      return edit();
    }
    await prepare(data, active);
    if (!active()) return;
    if (update.state === "interrupted") {
      const resume = async () => {
        if (account?.needs_provider && account.can_check && !await canSend(ready, reconnect)) return;
        return send("jobs/" + update.job + "/resume");
      };
      const ready = () => {
        display("Progress saved", "Resume", resume);
        showPending();
        submit.focus();
      };
      function showPending() {
        paused.textContent = data.pendingPrompt || "";
        paused.hidden = !paused.textContent;
        if (account?.available && account.needs_provider) offerAccount(ready, reconnect);
      }
      const recovery = interruptedRecovery(account, update.message);
      const handler = {
        resume,
        login: () => savedDraft === undefined ? launchLogin(update.job) : openAccount("login", ready, reconnect),
        recheck: reconnect,
      }[recovery.kind];
      display(recovery.status, recovery.label, handler);
      showPending();
      return;
    }
    correction = data.turns.length ? update.job : null;
    // A failed run can be inspected and corrected like any other.
    const [failed] = await read("attempts");
    if (!active()) return;
    setBusy(false);
    if (failed && Number(failed.id) > Number(current()?.decision.run ?? 0)) await openRun(failed.id);
    if (active()) display("Design needs a change", "Edit", edit);
  }

  function reconnect() {
    display("Opening…", "", null);
    return jobs.connect();
  }

  // Install the editor before reopening a run so its correction actions are available on first render.
  async function start() {
    await reconnect();
    const part = restore("part");
    if (part && !input.disabled) {
      if (part.base && part.base === current()?.candidate && typeof part.id === "string" && typeof part.name === "string") {
        selectPart(part);
      } else {
        save("part", null);
        display("Select the part again", "Edit", edit);
      }
    }
  }

  return {
    start,
    board: changes.board,
    showComparison,
    selectPart,
    clear() {
      if (focus) selectPart(null);
      if (answer) aim(null);
    },
    /** The failure a reviewable run corrected, as the session recorded it, or null. */
    answered: number => Object.values(replies).find(reply => reply.run === number)?.corrects ?? null,
    /** The failed request a correction would answer, or null. */
    correctable: () => correction ?? null,
    /** Start a correction aimed at one recorded failure, with a proposed wording to edit. */
    correct(failure) {
      if (!correction) return false;
      edit();
      aim(failure);
      input.value = failure.proposal;
      save("draft", input.value);
      return true;
    },
  };
}
