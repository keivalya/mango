import assert from "node:assert/strict";
import test from "node:test";
import { accountStep, interruptedRecovery, loginFollowup, providerNotice } from "../src/mango/web/account.js";

test("missing provider offers one check-again action without switching providers", () => {
  const named = providerNotice({ provider: "codex", label: "Codex", available: false, state: "missing", login: "codex login" });
  assert.equal(named.kind, "recheck");
  assert.equal(named.label, "Check again");
  assert.match(named.status, /Codex/);
  assert.doesNotMatch(named.status, /PATH/);

  const unknown = providerNotice({ provider: null, label: "", available: false, state: "missing", login: "" });
  assert.equal(unknown.kind, "recheck");
  assert.equal(unknown.label, "Check again");
  assert.match(unknown.status, /Codex, Claude Code or Gemini CLI/);
});

test("interrupted jobs map each provider state to one relevant recovery action", () => {
  const base = { provider: "codex", label: "Codex", model: "o3-mini", available: true, login: "codex login", needs_provider: true };

  assert.deepEqual(interruptedRecovery({ ...base, available: false, state: "missing" }), {
    status: "Mango couldn’t find Codex. Install it, then check again.",
    label: "Check again",
    kind: "recheck",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "installed" }), {
    status: "Progress saved",
    label: "Resume",
    kind: "resume",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "signed_out" }), {
    status: "Sign in to Codex to continue.",
    label: "Sign in",
    kind: "login",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "expired" }), {
    status: "Codex session expired.",
    label: "Sign in again",
    kind: "login",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "quota" }), {
    status: "Codex reached a usage limit.",
    label: "Resume",
    kind: "resume",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "timeout" }), {
    status: "Codex timed out.",
    label: "Resume",
    kind: "resume",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "update" }), {
    status: "Update Codex to continue.",
    label: "Resume",
    kind: "resume",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "unavailable" }), {
    status: "Codex didn’t respond.",
    label: "Resume",
    kind: "resume",
  });
});

test("opening a terminal never confirms sign-in or resubmits a request", () => {
  const account = { provider: "claude", label: "Claude Code", available: true, login: "claude auth login", can_check: true };
  assert.equal(accountStep(account, "expired").label, "Sign in again");
  assert.equal(accountStep(account, "waiting", true).kind, "check");
  assert.match(accountStep(account, "waiting", false).status, /claude auth login/);
  assert.equal(accountStep(account, "signed_out").kind, "login");
  assert.equal(accountStep(account, "missing").kind, "recheck");
  assert.equal(accountStep(account, "unknown").kind, "login");
  assert.deepEqual(accountStep(account, "signed_in"), {
    status: "Signed in on this device.", label: "Done", kind: "done",
  });
  assert.equal(accountStep(account, "unconfirmed").label, "Continue");
  assert.doesNotMatch(accountStep(account, "unconfirmed").status, /signed in/i);
});

test("interactive sign-in can return without claiming a successful check", () => {
  const account = { provider: "gemini", label: "Gemini CLI", available: true, login: "gemini", can_check: false };
  assert.equal(accountStep(account, "unknown").kind, "login");
  assert.equal(accountStep(account, "waiting", true).label, "Continue");
  assert.match(accountStep(account, "waiting", false).status, /Run gemini/);
});

test("saved publish or CAD builds still resume offline when the provider CLI is missing", () => {
  const offline = interruptedRecovery({
    provider: "codex",
    label: "Codex",
    available: false,
    state: "missing",
    login: "codex login",
    needs_provider: false,
  });
  assert.deepEqual(offline, { status: "Progress saved", label: "Resume", kind: "resume" });
});

test("login follow-up tells the user how to finish signing in and return to the saved step", () => {
  assert.deepEqual(
    loginFollowup({ label: "Codex", login: "codex login", launched: true }, true),
    { status: "Finish signing in to Codex, then resume.", label: "Resume", kind: "resume" },
  );
  assert.deepEqual(
    loginFollowup({ label: "Claude Code", login: "claude auth login", launched: false }, true),
    { status: "Run claude auth login in a terminal, then resume.", label: "Resume", kind: "resume" },
  );
  assert.deepEqual(
    loginFollowup({ label: "Gemini CLI", login: "gemini", launched: true }, false),
    { status: "Finish signing in to Gemini CLI, then continue.", label: "Continue", kind: "edit" },
  );
});
