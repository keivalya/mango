// Run three times in one document. Keep a non-default camera and drawing open between moves.
async ({ step, scale }) => {
  const next = () => new Promise(resolve => requestAnimationFrame(resolve));
  const until = async (condition, message) => {
    const deadline = performance.now() + 6500;
    while (!condition()) {
      if (performance.now() > deadline) throw Error(message);
      await next();
    }
  };
  const key = (target, key) => target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  const pixels = async canvas => {
    const data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    if (!data.some((v, i) => i % 4 === 3 && v)) throw Error("Empty canvas");
    const hash = await crypto.subtle.digest("SHA-256", data);
    return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
  };
  const review = () => document.querySelector("#actions [data-action=review]");
  const model = document.querySelector("article > canvas");
  const dialog = () => document.querySelector("#dimensions[open]");
  const drawing = () => dialog()?.querySelector("canvas:not([hidden])");
  const front = () => [...(dialog()?.querySelectorAll("[role=group] button") ?? [])]
    .find(button => button.textContent === "Front");
  if (step === 0) {
    await until(() => review() && model?.style.visibility === "visible", "Studio unavailable");
    // The first result changes the available canvas height through a resize observer.
    await document.fonts.ready;
    await next();
    await next();
    key(model, "r");
    await next();
    const initial = await pixels(model);
    key(model, "ArrowRight");
    await next();
    if (await pixels(model) === initial) throw Error("Orbit did not change the model");
    review().focus();
    review().click();
    const measure = [...document.querySelectorAll("#panel button")].find(b => b.textContent === "Dimensions");
    if (!measure) throw Error("Dimensions control unavailable");
    measure.click();
    await until(() => drawing() && front(), "Drawing unavailable");
    front().click();
    front().focus();
    window.displayStudy = { initial, dialog: dialog(), face: front() };
  }
  const state = window.displayStudy;
  if (!state || state.dialog !== dialog() || state.face !== front()) throw Error("Drawing was reopened");
  await until(() => devicePixelRatio === scale, "Web view scale did not follow the window");
  await next();
  await next();
  const canvas = drawing();
  await until(() => {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const ratio = Math.min(scale, 2, Math.sqrt(1600000 / (w * h)));
    return w > 96 && h > 96 && Math.round(w * ratio) === canvas.width && Math.round(h * ratio) === canvas.height;
  }, "Drawing backing pixels did not follow the display");
  if (document.hidden || document.activeElement !== front() || front().getAttribute("aria-pressed") !== "true")
    throw Error("Drawing lost visibility, focus or projection");
  const response = await fetch("latest/summary");
  if (!response.ok) throw Error("Summary unavailable");
  const result = {
    candidate: (await response.json()).candidate, scale: devicePixelRatio,
    viewport: [innerWidth, innerHeight], css: [canvas.clientWidth, canvas.clientHeight],
    backing: [canvas.width, canvas.height], label: canvas.getAttribute("aria-label"),
    model: await pixels(model), drawing: await pixels(canvas), focused: true,
  };
  if (step === 2) {
    dialog().close();
    await next();
    key(document.activeElement, "Escape");
    if (document.activeElement !== review()) throw Error("Review did not restore focus");
    key(model, "r");
    await next();
    await next();
    if (await pixels(model) !== state.initial) throw Error("Reset did not restore the model");
    result.restored = true;
    delete window.displayStudy;
  }
  return result;
}
