// Account recovery for Studio and desktop editing.
// CLI availability on PATH stays separate from sign-in. Never store account state.

/**
 * @typedef {{
 *   provider: string | null,
 *   label: string,
 *   model?: string | null,
 *   available: boolean,
 *   state: string,
 *   login: string,
 *   needs_provider?: boolean,
 *   can_check?: boolean,
 * }} Account
 */

/** @param {Account | null | undefined} account */
export function providerNotice(account) {
  if (!account?.provider) {
    return {
      status: "Install Codex, Claude Code or Gemini CLI to start designing.",
      label: "Check again",
      kind: "recheck",
    };
  }
  const name = account.label || account.provider;
  return {
    status: `Mango couldn’t find ${name}. Install it, then check again.`,
    label: "Check again",
    kind: "recheck",
  };
}

/**
 * Choose one clear recovery status and action for an interrupted job.
 * @param {Account | null | undefined} account
 * @param {string} [message]
 */
export function interruptedRecovery(account, message = "") {
  if (account && account.needs_provider === false) {
    return { status: "Progress saved", label: "Resume", kind: "resume" };
  }
  if (account && !account.available) {
    return providerNotice(account);
  }
  const name = account?.label || "your provider";
  const state = account?.state || (message.startsWith("Provider") ? "unavailable" : "installed");
  const canLogin = Boolean(account?.available && account?.login);
  if (state === "expired") {
    return {
      status: `${name} session expired.`,
      label: canLogin ? "Sign in again" : "Resume",
      kind: canLogin ? "login" : "resume",
    };
  }
  if (state === "signed_out") {
    return {
      status: `Sign in to ${name} to continue.`,
      label: canLogin ? "Sign in" : "Resume",
      kind: canLogin ? "login" : "resume",
    };
  }
  if (state === "quota") {
    return { status: `${name} reached a usage limit.`, label: "Resume", kind: "resume" };
  }
  if (state === "timeout") {
    return { status: `${name} timed out.`, label: "Resume", kind: "resume" };
  }
  if (state === "update") {
    return { status: `Update ${name} to continue.`, label: "Resume", kind: "resume" };
  }
  if (state === "unavailable") {
    return { status: `${name} didn’t respond.`, label: "Resume", kind: "resume" };
  }
  return { status: "Progress saved", label: "Resume", kind: "resume" };
}

// A check can confirm local sign-in. Opening Terminal cannot.
export function accountStep(account, state, launched) {
  if (!account.available || state === "missing") return providerNotice(account);
  if (state === "signed_in") return { status: "Signed in on this device.", label: "Done", kind: "done" };
  if (state === "waiting") {
    const status = launched ? "Follow the prompts in your terminal." : `Run ${account.login} in a terminal to sign in.`;
    return account.can_check
      ? { status, label: "Check sign-in", kind: "check" }
      : { status, label: "Continue", kind: "done" };
  }
  if (state === "signed_out" || state === "expired") {
    return interruptedRecovery({ ...account, state, needs_provider: true });
  }
  if (state === "unconfirmed") {
    return { status: "Couldn’t confirm sign-in. You can try your request.", label: "Continue", kind: "done" };
  }
  if (account.can_check) return { status: "Couldn’t confirm sign-in.", label: "Sign in", kind: "login" };
  return { status: "Use your terminal to sign in.", label: "Sign in", kind: "login" };
}

export async function accountRequest(action, { token, job, account }, signal) {
  const response = await fetch("jobs/provider/" + action, {
    method: "POST", signal,
    headers: { "Content-Type": "application/json", "X-Mango-Token": token },
    body: JSON.stringify({ job, provider: account.provider }),
  });
  if (response.status === 409) return { state: "changed" };
  if (!response.ok) throw new Error();
  return response.json();
}

// Account actions never submit a design. Cancel and Escape leave the underlying
// prompt or paused job in place, even if a check is still returning.
export function accountDialog() {
  const dialog = document.createElement("dialog");
  dialog.id = "provider-dialog";
  dialog.setAttribute("aria-labelledby", "provider-name");
  dialog.innerHTML = `
    <h2 id="provider-name"></h2>
    <p role="status"></p>
    <div><button type="button">Cancel</button><button type="button" class="primary"></button></div>`;
  document.body.append(dialog);
  const name = dialog.querySelector("h2");
  const status = dialog.querySelector("p");
  const cancel = dialog.querySelector("button");
  const next = dialog.querySelector(".primary");
  cancel.onclick = () => dialog.close();

  return function open(session, initial, ready, refresh) {
    if (dialog.open) return;
    const { account } = session;
    const controller = new AbortController();
    let waiting = false;
    dialog.addEventListener("close", () => controller.abort(), { once: true });
    name.textContent = account.label || "Design provider";
    function show(step) {
      status.textContent = step.status;
      cancel.hidden = step.kind === "done" && account.can_check && !waiting;
      next.textContent = step.label || "";
      next.hidden = !step.label;
      next.onclick = () => act(step.kind);
      if (dialog.open && !next.hidden) next.focus();
    }
    async function act(kind) {
      if (kind === "done" || kind === "recheck") {
        dialog.close();
        return kind === "done" ? ready() : refresh();
      }
      if (kind !== "check" && kind !== "login") return show(accountStep(account, kind));
      show({ status: kind === "check" ? "Checking sign-in…" : "Opening Terminal…" });
      try {
        const result = await accountRequest(kind, session, controller.signal);
        if (!dialog.open || controller.signal.aborted) return;
        if (result.state === "changed") return act("recheck");
        if (kind === "login") {
          waiting = true;
          return show(accountStep(account, "waiting", result.launched));
        }
        if (waiting && result.state === "signed_in") return act("done");
        show(accountStep(account, waiting && result.state === "unknown" ? "unconfirmed" : result.state));
      } catch {
        if (dialog.open && !controller.signal.aborted) {
          show({ status: "Couldn’t reach Studio.", label: "Reconnect", kind: "recheck" });
        }
      }
    }
    act(initial);
    dialog.showModal();
    if (!next.hidden) next.focus();
  };
}

/**
 * Follow-up prompt after requesting the provider CLI's own login flow.
 * @param {{label?: string, login?: string, launched?: boolean} | null | undefined} result
 * @param {boolean} canResume
 */
export function loginFollowup(result, canResume) {
  const name = result?.label || "your provider";
  const command = result?.login || "mango providers";
  const verb = canResume ? "resume" : "continue";
  const status = result?.launched
    ? `Finish signing in to ${name}, then ${verb}.`
    : `Run ${command} in a terminal, then ${verb}.`;
  return {
    status,
    label: canResume ? "Resume" : "Continue",
    kind: canResume ? "resume" : "edit",
  };
}
