// Capture the reviewed identity once. Never substitute a newer candidate on retry.
async function requestRelease(operation, candidate) {
  const session = await fetch("jobs/session");
  if (!session.ok) throw new Error();
  const { token } = await session.json();
  return fetch("jobs/" + operation, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Mango-Token": token },
    body: JSON.stringify({ candidate }),
  });
}

function list(section, label, values) {
  if (!values.length) return;
  const details = document.createElement("details");
  details.open = values.length <= 2;
  const heading = document.createElement("summary");
  heading.textContent = label + " (" + values.length + ")";
  const items = document.createElement("ul");
  for (const value of values) {
    const item = document.createElement("li");
    item.textContent = value;
    items.append(item);
  }
  details.append(heading, items);
  section.append(details);
}

function control(section, label, onClick) {
  const button = document.createElement("button");
  button.className = "primary";
  button.textContent = label;
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  button.onclick = async () => {
    button.disabled = true;
    status.textContent = "Checking files…";
    try {
      await onClick(status);
    } catch {
      status.textContent = "Studio lost the connection. Reopen Review to check this version.";
    } finally {
      button.disabled = false;
    }
  };
  section.append(button, status);
}

export function verificationNote(study) {
  if (!study) return "";
  if (study.result === "pass") return "Motor simulation and controller software checks passed.";
  if (study.result !== "partial") return "The controller still needs review.";
  if (study.plant !== "resolved") {
    return study.firmware === "pass"
      ? "Controller software passed. Motor behavior still needs checking."
      : "Only the controller logic was checked.";
  }
  return "Motor simulation passed. The controller software couldn’t be compiled and checked.";
}

export function manualChecks(summary) {
  return summary.decision.checks.filter(row =>
    row.status === "manual" && !(summary.verification && row.id === "controller_verification"));
}

export function doodleQuestions(summary) {
  const power = "Can the robot finish the drawing without losing power or overheating?";
  const drawing = "Does the pen stay in place and draw the square on paper?";
  const fit = "Do the parts fit and both wheels turn freely?";
  const questions = new Map([
    ["running_fit", fit],
    ["retention", drawing],
    ["trace", drawing],
    ["static_balance", "Does the robot stay balanced with all parts installed?"],
    ["motion_energy", power],
    ["electrical_sweep", power],
    ["electrical_motor_supply", power],
    ["electrical_system_supply", power],
    ["electrical_capacity", power],
    ["electrical_load", power],
  ]);
  const prompts = manualChecks(summary).map(row => {
    if (row.id.startsWith("component_")) return fit;
    return questions.get(row.id) || row.detail || row.requirement_text || "Review the remaining checks in Technical details.";
  });
  return [...new Set(prompts)];
}

function showVerification(section, summary) {
  const text = verificationNote(summary.verification);
  if (!text) return;
  const note = document.createElement("p");
  note.textContent = text;
  section.append(note);
}

function approved(section, summary) {
  const { candidate, decision } = summary;
  const heading = document.createElement("h3");
  heading.textContent = decision.revision;
  section.append(heading);
  showVerification(section, summary);
  save("Save approved ZIP", "bundle", "application/zip", ".zip");
  save("Save offline review", "offline", "text/html", ".html");

  function save(label, operation, mime, extension) {
    control(section, label, async status => {
      const response = await requestRelease(operation, candidate);
      if (!response.ok || response.headers.get("Content-Type") !== mime) {
        status.textContent = "Couldn’t verify this version. Reopen the latest design before exporting.";
        return;
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = "v" + decision.run + extension;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      status.textContent = "Files verified. Download started.";
    });
  }
}

function confirmation(body, summary, refresh) {
  const { candidate, decision } = summary;
  const section = document.createElement("section");
  section.className = "release lead";
  section.innerHTML = `
    <h3></h3>
    <p>Save a fixed version of the design. Physical performance remains unverified.</p>`;
  section.querySelector("h3").textContent = summary.name || "Design";
  body.append(section);
  showVerification(section, summary);
  const open = manualChecks(summary);
  list(section, "Still to check", open.map(row => row.detail || row.requirement_text || row.id));
  list(section, "Assumptions", summary.assumptions ?? []);
  const identity = document.createElement("details");
  identity.innerHTML = "<summary>Version ID</summary><code></code>";
  identity.querySelector("code").textContent = candidate;
  section.append(identity);
  control(section, "Confirm approval", async status => {
    const response = await requestRelease("approve", candidate);
    if (!response.ok) {
      status.textContent = "This version couldn’t be verified. Refresh review to see what changed.";
      const retry = document.createElement("button");
      retry.textContent = "Refresh review";
      retry.onclick = () => location.reload();
      status.append(retry);
      return;
    }
    status.textContent = "Approved.";
    await refresh();
  });
}

/** @param {HTMLElement} body @param {import("./studio.js").Summary} summary */
export function releaseAction(body, summary, open, refresh) {
  const mode = document.documentElement.dataset.workspace;
  if (!["design", "example", "doodle"].includes(mode) || !summary.candidate) return;
  const section = document.createElement("section");
  section.className = "release";
  if (summary.decision.state === "approved") {
    approved(section, summary);
  } else if (open && summary.decision.approval.allowed) {
    if (summary.verification?.result !== "pass") showVerification(section, summary);
    const review = document.createElement("button");
    review.textContent = "Approve design";
    review.className = "wide";
    review.onclick = () => open({
      title: "Approve version " + summary.decision.run + "?",
      render: panel => confirmation(panel, summary, refresh),
    });
    section.append(review);
  } else return;
  body.append(section);
}
