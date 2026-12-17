// Use the same orthographic camera as the main scene. Only the STEP bounds
// determine the scale and annotations. The triangle mesh supplies the shading.
const projections = {
  Top:   { axes: [0, 1], yaw: 0, tilt: Math.PI / 2 },
  Front: { axes: [0, 2], yaw: 0, tilt: 0 },
  Right: { axes: [1, 2], yaw: Math.PI / 2, tilt: 0 },
};

export function layout(size, face, width, height) {
  const { axes, yaw, tilt } = projections[face];
  const [horizontal, vertical] = axes.map(i => size[i]);
  const scale = Math.min((width - 96) / horizontal, (height - 96) / vertical);
  const x = width / 2 + 16, y = height / 2 + 16;
  return {
    horizontal, vertical, x, y, dx: horizontal * scale / 2, dy: vertical * scale / 2,
    camera: { yaw, tilt, zoom: 1, radius: 0.44 * Math.min(width, height) / scale,
      panX: x / width - 0.5, panY: y / height - 0.46 },
  };
}

export function compareSizes(bounds) {
  const changes = ["Width", "Depth", "Height"].flatMap((label, axis) => {
    const [before, after] = bounds.map(([low, high]) => Number((high[axis] - low[axis]).toFixed(3)));
    return before === after ? [] : [label + " " + before + " → " + after + " mm"];
  });
  return changes.join(" · ") || "Same outer dimensions";
}

function dimension(ctx, half, length) {
  ctx.beginPath();
  ctx.moveTo(-half, 0);
  ctx.lineTo(half, 0);
  for (const end of [-half, half]) {
    ctx.moveTo(end, -5);
    ctx.lineTo(end, 18);
  }
  ctx.strokeStyle = "#777971";
  ctx.lineWidth = 1;
  ctx.stroke();
  const label = Number(length.toFixed(3)) + " mm";
  ctx.font = "500 13px system-ui";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  const w = ctx.measureText(label).width + 16;
  const y = w < half * 2 ? 0 : -14;
  ctx.fillStyle = "#fffefa";
  ctx.fillRect(-w / 2, y - 9, w, 18);
  ctx.fillStyle = "#272824";
  ctx.fillText(label, 0, y);
}

function draw(canvas, meshes, size, face) {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (w <= 96 || h <= 96) return;
  const ratio = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(1600000 / (w * h)));
  canvas.width = Math.round(w * ratio);
  canvas.height = Math.round(h * ratio);
  const ctx = canvas.getContext("2d");
  const { x, y, dx, dy, horizontal, vertical, camera } = layout(size, face, w, h);
  window.raster(canvas, ctx, meshes, camera);
  ctx.setTransform(canvas.width / w, 0, 0, canvas.height / h, 0, 0);
  ctx.save();
  ctx.translate(x, y - dy - 28);
  dimension(ctx, dx, horizontal);
  ctx.restore();
  ctx.translate(x - dx - 28, y);
  ctx.rotate(-Math.PI / 2);
  dimension(ctx, dy, vertical);
  canvas.setAttribute("aria-label", face + " view, " + Number(horizontal.toFixed(3)) +
    " mm across by " + Number(vertical.toFixed(3)) + " mm high");
}

// A move between displays can change the backing scale without changing any CSS dimensions.
export function observeDrawing(canvas, render) {
  const observer = new ResizeObserver(render);
  observer.observe(canvas);
  // Some embedded views update devicePixelRatio without firing a resolution media query.
  // Read one number while the dialog is open. Only a change does layout or raster work.
  let scale = window.devicePixelRatio;
  const timer = window.setInterval(() => {
    if (scale !== window.devicePixelRatio) {
      scale = window.devicePixelRatio;
      render();
    }
  }, 200);
  return () => {
    window.clearInterval(timer);
    observer.disconnect();
  };
}

export async function dimensions(read, run, candidate, parts, id, title) {
  const dialog = document.createElement("dialog");
  dialog.id = "dimensions";
  dialog.setAttribute("aria-label", "Dimensions");
  dialog.innerHTML = `
    <div><b></b><button aria-label="Close dimensions">×</button></div>
    <p role="status">Checking dimensions…</p>
    <canvas hidden role="img"></canvas>
    <div role="group" aria-label="Drawing view" hidden></div>`;
  dialog.querySelector("b").textContent = title;
  const canvas = dialog.querySelector("canvas");
  const controls = dialog.querySelector("[role=group]");
  const status = dialog.querySelector("p");
  const close = dialog.querySelector("button");
  close.onclick = () => dialog.close();
  let stopObserving;
  dialog.onclose = () => {
    stopObserving?.();
    dialog.remove();
  };
  document.body.append(dialog);
  dialog.showModal();
  try {
    const data = await read(run + "/dimensions");
    if (!dialog.open) return;
    if (data.candidate !== candidate) throw Error();
    const { size, center } = id ? data.parts[id] : { size: data.size, center: [0, 0, 0] };
    const meshes = parts.filter(m => !id || m.id === id).map(({id, points, faces, rgb}) => ({
      id, points, faces, rgb, offset: center.map(v => -v), input: {checked: true},
    }));
    if (!meshes.length) throw Error();
    let face = "Top";
    const render = () => draw(canvas, meshes, size, face);
    for (const name of Object.keys(projections)) {
      const button = document.createElement("button");
      button.textContent = name;
      button.setAttribute("aria-pressed", String(name === face));
      button.onclick = () => {
        face = name;
        for (const other of controls.children) other.setAttribute("aria-pressed", String(other === button));
        render();
      };
      controls.append(button);
    }
    status.hidden = true;
    controls.hidden = canvas.hidden = false;
    stopObserving = observeDrawing(canvas, render);
  } catch {
    status.textContent = "Dimensions unavailable. Rebuild this version to check the model.";
  }
}
