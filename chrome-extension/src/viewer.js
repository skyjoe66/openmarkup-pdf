// OpenMarkup PDF for Chrome: reader page.
// Copyright (C) 2026 Joe Caridi. AGPL-3.0-or-later (see LICENSE).
//
// Chrome loads this page for every PDF it opens (manifest mime_types_handler).
// It fetches the PDF stream once, hands the bytes to the MuPDF worker, and
// draws pages on canvases. Text selection, search hits and highlight outlines
// are drawn as boxes over each page from quads the worker returns.

/** CSS pixels per PDF point at 100% zoom (96 / 72), as in Chrome's own viewer. */
const PT = 96 / 72;
const ZOOM_STEPS = [0.25, 0.33, 0.5, 0.67, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 5];
const MAX_CANVAS_PIXELS = 16_000_000;
const PRINT_DPI = 150;
const THUMB_WIDTH = 150;
const COLORS = [
  { name: "Yellow", rgb: [1, 0.85, 0] },
  { name: "Green", rgb: [0.45, 0.88, 0.35] },
  { name: "Blue", rgb: [0.4, 0.75, 1] },
  { name: "Pink", rgb: [1, 0.5, 0.75] },
];

const $ = (id) => document.getElementById(id);
const mimeHandler = globalThis.browser?.mimeHandler ?? globalThis.chrome?.mimeHandler;

// ---------------------------------------------------------------- worker RPC

const worker = new Worker("worker.js", { type: "module" });
const pending = new Map();
let nextId = 1;
const workerReady = new Promise((resolve) => {
  worker.addEventListener("message", function onReady(event) {
    if (event.data && event.data.ready) {
      worker.removeEventListener("message", onReady);
      resolve();
    }
  });
});

worker.addEventListener("message", (event) => {
  const { id, result, error } = event.data;
  const call = pending.get(id);
  if (!call) return;
  pending.delete(id);
  if (error) call.reject(new Error(error));
  else call.resolve(result);
});

/** Call a worker command. */
async function rpc(cmd, args = {}, transferList = []) {
  await workerReady;
  return new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    worker.postMessage({ id, cmd, args }, transferList);
  });
}

// --------------------------------------------------------------------- state

const state = {
  info: null, // {pageCount, sizes, labels, outline, title}
  fileName: "document.pdf",
  zoom: 1,
  zoomMode: "fit-width", // "fit-width" | "fit-page" | null (fixed zoom)
  tool: "select", // "select" | "highlight"
  color: Number(localStorage.getItem("color") || 0) % COLORS.length,
  current: 0,
  dirty: false,
  exportPending: false, // saved in the engine but the copy was not written out
  selection: null, // {page, quads, text}
  selectedAnnot: null, // {page, annot, quads}
  search: { needle: "", hits: [], index: -1, running: 0 },
};

/** Per-page view data. */
let views = [];
let renderQueue = [];
let rendering = false;
let pageObserver = null;
let thumbObserver = null;
const visible = new Set();

// --------------------------------------------------------------------- icons

async function loadIcons() {
  const cache = new Map();
  await Promise.all(
    [...document.querySelectorAll("[data-icon]")].map(async (el) => {
      const name = el.dataset.icon;
      if (!cache.has(name)) {
        cache.set(
          name,
          fetch(`toolbar/${name}.svg`)
            .then((r) => r.text())
            .then((svg) => svg.replace(/\scolor='[^']*'/, "")),
        );
      }
      el.innerHTML = await cache.get(name);
    }),
  );
}

function buildColorButtons() {
  const box = $("colors");
  COLORS.forEach((c, i) => {
    const b = document.createElement("button");
    b.className = "swatch";
    b.title = `${c.name} highlight`;
    b.setAttribute("role", "radio");
    b.style.background = rgbCss(c.rgb);
    b.addEventListener("click", () => setColor(i));
    box.append(b);
  });
  setColor(state.color);
}

function setColor(i) {
  state.color = i;
  localStorage.setItem("color", String(i));
  [...$("colors").children].forEach((b, j) => {
    b.classList.toggle("on", i === j);
    b.setAttribute("aria-checked", String(i === j));
  });
}

function rgbCss([r, g, b]) {
  return `rgb(${Math.round(r * 255)}, ${Math.round(g * 255)}, ${Math.round(b * 255)})`;
}

// ------------------------------------------------------------------- loading

function fileNameFrom(url, headers) {
  const disposition = headers && (headers["content-disposition"] || headers["Content-Disposition"]);
  if (disposition) {
    const star = /filename\*\s*=\s*[^']*''([^;]+)/i.exec(disposition);
    if (star) return decodeURIComponent(star[1].trim().replace(/"/g, ""));
    const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(disposition);
    if (plain) return plain[1].trim();
  }
  try {
    const last = new URL(url).pathname.split("/").filter(Boolean).pop();
    if (last) return decodeURIComponent(last);
  } catch {
    // fall through
  }
  return "document.pdf";
}

/** Load the PDF Chrome handed this page, if there is one. */
async function loadFromStream() {
  if (!mimeHandler) return false;
  let info;
  try {
    info = await mimeHandler.getStreamInfo();
  } catch {
    return false; // Opened as a normal tab (toolbar button), not for a PDF.
  }
  showBusy("Opening…");
  try {
    const response = await fetch(info.streamUrl);
    const data = await response.arrayBuffer();
    await openBytes(data, fileNameFrom(info.originalUrl, info.responseHeaders));
  } catch (err) {
    hideBusy();
    // MuPDF could not read it: give it back to Chrome's own viewer.
    try {
      await mimeHandler.abortAndFallbackToNativeHandler();
    } catch {
      showError(`This PDF could not be opened. ${err.message}`);
    }
  }
  return true;
}

async function openFile(file) {
  if (state.dirty && !confirm("You have unsaved highlights. Open another file and lose them?")) return;
  showBusy("Opening…");
  try {
    await openBytes(await file.arrayBuffer(), file.name);
  } catch (err) {
    hideBusy();
    showError(`This PDF could not be opened. ${err.message}`);
  }
}

async function openBytes(data, name) {
  let info = await rpc("open", { data }, [data]);
  while (info.needsPassword) {
    hideBusy();
    const password = await askPassword(info.tried);
    if (password === null) {
      showError("This PDF needs a password.");
      return;
    }
    showBusy("Opening…");
    info = { ...(await rpc("authenticate", { password })), tried: true };
  }
  state.info = info;
  state.fileName = name;
  state.dirty = false;
  state.exportPending = false;
  state.current = 0;
  $("page-input").value = "";
  state.selection = null;
  state.selectedAnnot = null;
  state.search = { needle: "", hits: [], index: -1, running: 0 };
  document.title = info.title || name;
  buildPages();
  buildThumbs();
  buildOutline();
  enableControls(true);
  $("empty").hidden = true;
  hideBusy();
  await refreshState();
  $("viewer").focus();
}

function askPassword(tried) {
  const dialog = $("password-dialog");
  $("password-input").value = "";
  $("password-error").hidden = !tried;
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener(
      "close",
      () => resolve(dialog.returnValue === "ok" ? $("password-input").value : null),
      { once: true },
    );
  });
}

function enableControls(on) {
  for (const id of [
    "btn-save", "btn-print", "btn-prev", "btn-next", "page-input", "btn-zoom-out", "zoom-select",
    "btn-zoom-in", "btn-select", "btn-highlight", "btn-find",
  ]) {
    $(id).disabled = !on;
  }
  $("page-count").textContent = `/ ${on ? state.info.pageCount : 0}`;
}

// -------------------------------------------------------------------- layout

function pageCssSize(i) {
  const [x0, y0, x1, y1] = state.info.sizes[i];
  const s = state.zoom * PT;
  return { width: (x1 - x0) * s, height: (y1 - y0) * s };
}

function buildPages() {
  const box = $("pages");
  box.replaceChildren();
  pageObserver?.disconnect();
  visible.clear();
  renderQueue = [];
  views = state.info.sizes.map((_, i) => {
    const el = document.createElement("div");
    el.className = "page";
    el.dataset.index = String(i);
    const canvas = document.createElement("canvas");
    canvas.width = 0;
    canvas.height = 0;
    const layer = document.createElement("div");
    layer.className = "layer";
    el.append(canvas, layer);
    box.append(el);
    attachPointer(layer, i);
    return { el, canvas, layer, scale: 0, highlights: null, links: null, thumb: null, thumbDone: false };
  });
  pageObserver = new IntersectionObserver(onPagesVisible, { root: $("viewer"), rootMargin: "100% 0px" });
  views.forEach((v) => pageObserver.observe(v.el));
  applyZoom(state.zoomMode || state.zoom, { keepPosition: false });
}

function fitZoom(mode) {
  const viewer = $("viewer");
  const avail = viewer.clientWidth - 40;
  const widest = Math.max(...state.info.sizes.map(([x0, , x1]) => x1 - x0));
  const byWidth = avail / (widest * PT);
  if (mode === "fit-width") return clampZoom(byWidth);
  const [, y0, , y1] = state.info.sizes[state.current];
  const byHeight = (viewer.clientHeight - 32) / ((y1 - y0) * PT);
  return clampZoom(Math.min(byWidth, byHeight));
}

function clampZoom(z) {
  return Math.min(5, Math.max(0.1, z));
}

/**
 * Set zoom to a number or a fit mode and lay pages out again, keeping the
 * spot at the top of the window in place.
 */
function applyZoom(target, { keepPosition = true } = {}) {
  if (!state.info) return;
  const viewer = $("viewer");
  let anchor = null;
  if (keepPosition && views.length) {
    const v = views[state.current];
    const fraction = (viewer.scrollTop - v.el.offsetTop) / v.el.offsetHeight;
    const fx = viewer.scrollWidth > viewer.clientWidth ? (viewer.scrollLeft + viewer.clientWidth / 2) / viewer.scrollWidth : 0.5;
    anchor = { page: state.current, fraction, fx };
  }
  if (typeof target === "string") {
    state.zoomMode = target;
    state.zoom = fitZoom(target);
  } else {
    state.zoomMode = null;
    state.zoom = clampZoom(target);
  }
  views.forEach((v, i) => {
    const { width, height } = pageCssSize(i);
    v.el.style.width = `${width}px`;
    v.el.style.height = `${height}px`;
  });
  redrawOverlays();
  updateZoomControl();
  if (anchor) {
    const v = views[anchor.page];
    viewer.scrollTop = v.el.offsetTop + anchor.fraction * v.el.offsetHeight;
    viewer.scrollLeft = anchor.fx * viewer.scrollWidth - viewer.clientWidth / 2;
  }
  scheduleRender();
}

function updateZoomControl() {
  const select = $("zoom-select");
  const custom = select.querySelector('option[value="custom"]');
  if (state.zoomMode) {
    select.value = state.zoomMode;
    custom.hidden = true;
    return;
  }
  const match = [...select.options].find((o) => Number(o.value) === state.zoom);
  if (match) {
    select.value = match.value;
    custom.hidden = true;
  } else {
    custom.textContent = `${Math.round(state.zoom * 100)}%`;
    custom.hidden = false;
    select.value = "custom";
  }
}

function zoomStep(direction) {
  const z = state.zoom;
  const next = direction > 0 ? ZOOM_STEPS.find((s) => s > z + 0.001) : [...ZOOM_STEPS].reverse().find((s) => s < z - 0.001);
  if (next) applyZoom(next);
}

// ----------------------------------------------------------------- rendering

function onPagesVisible(entries) {
  for (const entry of entries) {
    const i = Number(entry.target.dataset.index);
    if (entry.isIntersecting) visible.add(i);
    else {
      visible.delete(i);
      releasePage(i);
    }
  }
  scheduleRender();
}

/** Free the canvas memory of pages far off screen. */
function releasePage(i) {
  const v = views[i];
  v.canvas.width = 0;
  v.canvas.height = 0;
  v.scale = 0;
}

function wantedScale(i) {
  let scale = state.zoom * PT * devicePixelRatio;
  const [x0, y0, x1, y1] = state.info.sizes[i];
  const pixels = (x1 - x0) * (y1 - y0) * scale * scale;
  if (pixels > MAX_CANVAS_PIXELS) scale *= Math.sqrt(MAX_CANVAS_PIXELS / pixels);
  return scale;
}

function scheduleRender() {
  renderQueue = [...visible].filter((i) => Math.abs(views[i].scale - wantedScale(i)) > 1e-6);
  renderQueue.sort((a, b) => Math.abs(a - state.current) - Math.abs(b - state.current));
  pump();
}

async function pump() {
  if (rendering) return;
  rendering = true;
  try {
    while (renderQueue.length) {
      const i = renderQueue.shift();
      if (!visible.has(i)) continue;
      const scale = wantedScale(i);
      if (Math.abs(views[i].scale - scale) < 1e-6) continue;
      const img = await rpc("render", { index: i, scale });
      if (!state.info || !views[i]) break;
      const v = views[i];
      v.canvas.width = img.width;
      v.canvas.height = img.height;
      v.canvas.getContext("2d").putImageData(new ImageData(img.pixels, img.width, img.height), 0, 0);
      v.scale = scale;
      if (!v.links) {
        v.links = await rpc("links", { index: i });
      }
      if (!v.highlights) {
        v.highlights = await rpc("highlights", { index: i });
      }
    }
  } catch (err) {
    console.error(err);
  } finally {
    rendering = false;
  }
}

/** Re-render one page (and its thumbnail) after its annotations changed. */
function refreshPage(i) {
  const v = views[i];
  v.scale = 0;
  v.highlights = null;
  v.thumbDone = false;
  if (v.thumb && isThumbVisible(v.thumb)) renderThumb(i);
  scheduleRender();
}

function refreshAll() {
  views.forEach((_, i) => refreshPage(i));
}

// ------------------------------------------------------------------ overlays

function quadBox(i, quad) {
  const [x0, y0] = state.info.sizes[i];
  const s = state.zoom * PT;
  const xs = [quad[0], quad[2], quad[4], quad[6]];
  const ys = [quad[1], quad[3], quad[5], quad[7]];
  const left = (Math.min(...xs) - x0) * s;
  const top = (Math.min(...ys) - y0) * s;
  return { left, top, width: (Math.max(...xs) - x0) * s - left, height: (Math.max(...ys) - y0) * s - top };
}

function drawQuads(i, quads, className) {
  const layer = views[i].layer;
  for (const quad of quads) {
    const box = quadBox(i, quad);
    const d = document.createElement("div");
    d.className = `quad ${className}`;
    Object.assign(d.style, {
      left: `${box.left}px`,
      top: `${box.top}px`,
      width: `${box.width}px`,
      height: `${box.height}px`,
    });
    layer.append(d);
  }
}

function clearQuads(i, className) {
  views[i]?.layer.querySelectorAll(`.quad.${className}`).forEach((d) => d.remove());
}

function redrawOverlays() {
  views.forEach((v) => v.layer.replaceChildren());
  const { selection, selectedAnnot, search } = state;
  if (selection) drawQuads(selection.page, selection.quads, "sel");
  if (selectedAnnot) drawQuads(selectedAnnot.page, selectedAnnot.quads, "annot");
  search.hits.forEach((hit, n) => drawQuads(hit.page, hit.quads, n === search.index ? "hit current" : "hit"));
  hidePops();
}

// ----------------------------------------------------------------- selection

function toPagePoint(i, event) {
  const rect = views[i].el.getBoundingClientRect();
  const s = state.zoom * PT;
  const [x0, y0] = state.info.sizes[i];
  return [x0 + (event.clientX - rect.left) / s, y0 + (event.clientY - rect.top) / s];
}

function inRect([x, y], [x0, y0, x1, y1]) {
  return x >= x0 && x <= x1 && y >= y0 && y <= y1;
}

function inQuad(p, quad) {
  const xs = [quad[0], quad[2], quad[4], quad[6]];
  const ys = [quad[1], quad[3], quad[5], quad[7]];
  return inRect(p, [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]);
}

function linkAt(i, p) {
  return views[i].links?.find((l) => inRect(p, l.rect)) || null;
}

function highlightAt(i, p) {
  return views[i].highlights?.find((h) => h.quads.some((q) => inQuad(p, q))) || null;
}

function attachPointer(layer, i) {
  let drag = null;
  let hoverBusy = false;

  layer.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    $("viewer").focus({ preventScroll: true });
    layer.setPointerCapture(event.pointerId);
    drag = { start: toPagePoint(i, event), x: event.clientX, y: event.clientY, moved: false, busy: false, last: null };
  });

  layer.addEventListener("pointermove", async (event) => {
    if (!drag) {
      if (hoverBusy) return;
      hoverBusy = true;
      const p = toPagePoint(i, event);
      const onLink = state.tool === "select" && !!linkAt(i, p);
      let onText = false;
      if (!onLink) {
        try {
          onText = await rpc("hitText", { index: i, p });
        } catch {
          onText = false;
        }
      }
      layer.classList.toggle("link", onLink);
      layer.classList.toggle("text", onText);
      hoverBusy = false;
      return;
    }
    if (!drag.moved && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 4) return;
    drag.moved = true;
    drag.last = toPagePoint(i, event);
    hidePops();
    if (drag.busy) return;
    drag.busy = true;
    try {
      while (drag && drag.last) {
        const q = drag.last;
        drag.last = null;
        const result = await rpc("select", { index: i, p: drag.start, q });
        if (!drag) break;
        setSelection(result.quads.length ? { page: i, quads: result.quads, text: result.text } : null);
      }
    } finally {
      if (drag) drag.busy = false;
    }
  });

  const finish = async (event) => {
    if (!drag) return;
    const d = drag;
    drag = null;
    if (!d.moved) {
      onClick(i, d.start);
      return;
    }
    if (d.last) {
      const result = await rpc("select", { index: i, p: d.start, q: d.last });
      setSelection(result.quads.length ? { page: i, quads: result.quads, text: result.text } : null);
    }
    if (!state.selection) return;
    if (state.tool === "highlight") await highlightSelection();
    else showSelectionPop(event.clientX, event.clientY);
  };
  layer.addEventListener("pointerup", finish);
  layer.addEventListener("pointercancel", () => {
    drag = null;
  });
}

function onClick(i, p) {
  const hl = highlightAt(i, p);
  if (hl && state.tool === "select") {
    setSelection(null);
    state.selectedAnnot = { page: i, annot: hl.annot, quads: hl.quads };
    redrawOverlays();
    const box = views[i].el.getBoundingClientRect();
    const qb = quadBox(i, hl.quads[hl.quads.length - 1]);
    showPop($("annot-pop"), box.left + qb.left + qb.width, box.top + qb.top + qb.height);
    return;
  }
  const link = state.tool === "select" ? linkAt(i, p) : null;
  clearSelection();
  if (link) followLink(link);
}

function setSelection(selection) {
  state.selection = selection;
  state.selectedAnnot = null;
  views.forEach((_, i) => {
    clearQuads(i, "sel");
    clearQuads(i, "annot");
  });
  if (selection) drawQuads(selection.page, selection.quads, "sel");
}

function clearSelection() {
  if (!state.selection && !state.selectedAnnot) return;
  setSelection(null);
  hidePops();
}

function showPop(pop, x, y) {
  pop.hidden = false;
  const w = pop.offsetWidth;
  const h = pop.offsetHeight;
  pop.style.left = `${Math.max(4, Math.min(x - w / 2, innerWidth - w - 4))}px`;
  pop.style.top = `${Math.min(y + 10, innerHeight - h - 4)}px`;
}

function showSelectionPop(x, y) {
  showPop($("selection-pop"), x, y);
}

function hidePops() {
  $("selection-pop").hidden = true;
  $("annot-pop").hidden = true;
}

async function highlightSelection() {
  const sel = state.selection;
  if (!sel) return;
  await rpc("addHighlight", { index: sel.page, quads: sel.quads, color: COLORS[state.color].rgb });
  clearSelection();
  refreshPage(sel.page);
  await refreshState();
}

async function removeSelectedHighlight() {
  const a = state.selectedAnnot;
  if (!a) return;
  await rpc("removeHighlight", { index: a.page, annot: a.annot });
  clearSelection();
  refreshPage(a.page);
  await refreshState();
}

function copySelection() {
  if (!state.selection) return;
  document.execCommand("copy");
}

document.addEventListener("copy", (event) => {
  const text = state.selection?.text;
  if (!text || isTyping(event.target)) return;
  event.clipboardData.setData("text/plain", text);
  event.preventDefault();
  toast("Copied");
});

function setTool(tool) {
  state.tool = tool;
  $("btn-select").classList.toggle("on", tool === "select");
  $("btn-highlight").classList.toggle("on", tool === "highlight");
  document.body.classList.toggle("highlighter", tool === "highlight");
  clearSelection();
}

// --------------------------------------------------------------- navigation

function goToPage(i, y = null) {
  if (!state.info) return;
  i = Math.max(0, Math.min(state.info.pageCount - 1, i));
  const v = views[i];
  let top = v.el.offsetTop - 8;
  if (y !== null) top = v.el.offsetTop + (y - state.info.sizes[i][1]) * state.zoom * PT - 8;
  $("viewer").scrollTop = top;
  setCurrent(i);
}

function followLink(link) {
  if (link.uri) {
    if (/^(https?|mailto):/i.test(link.uri)) window.open(link.uri, "_blank", "noopener");
    return;
  }
  if (link.target && link.target.page >= 0) goToPage(link.target.page, link.target.y);
}

function setCurrent(i) {
  if (i === state.current && $("page-input").value) return;
  state.current = i;
  $("page-input").value = state.info.labels[i];
  $("btn-prev").disabled = i <= 0;
  $("btn-next").disabled = i >= state.info.pageCount - 1;
  views.forEach((v, j) => v.thumb?.classList.toggle("current", i === j));
  const thumb = views[i].thumb;
  if (thumb && !$("sidebar").hidden) {
    const panel = $("thumbs");
    if (thumb.offsetTop < panel.scrollTop || thumb.offsetTop + thumb.offsetHeight > panel.scrollTop + panel.clientHeight) {
      panel.scrollTop = thumb.offsetTop - panel.clientHeight / 3;
    }
  }
}

function updateCurrentFromScroll() {
  if (!state.info) return;
  const viewer = $("viewer");
  const line = viewer.scrollTop + viewer.clientHeight / 3;
  let lo = 0;
  let hi = views.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (views[mid].el.offsetTop <= line) lo = mid;
    else hi = mid - 1;
  }
  setCurrent(lo);
}

function pageFromInput() {
  const text = $("page-input").value.trim();
  const byLabel = state.info.labels.indexOf(text);
  if (byLabel >= 0) return byLabel;
  const n = parseInt(text, 10);
  return Number.isFinite(n) ? n - 1 : state.current;
}

// ------------------------------------------------------------------- sidebar

function buildThumbs() {
  const panel = $("thumbs");
  panel.replaceChildren();
  thumbObserver?.disconnect();
  thumbObserver = new IntersectionObserver(
    (entries) => {
      for (const e of entries) if (e.isIntersecting) renderThumb(Number(e.target.dataset.index));
    },
    { root: panel, rootMargin: "200px 0px" },
  );
  views.forEach((v, i) => {
    const [x0, y0, x1, y1] = state.info.sizes[i];
    const box = document.createElement("div");
    box.className = "thumb";
    box.dataset.index = String(i);
    const canvas = document.createElement("canvas");
    canvas.style.width = `${THUMB_WIDTH}px`;
    canvas.style.height = `${(THUMB_WIDTH * (y1 - y0)) / (x1 - x0)}px`;
    const label = document.createElement("span");
    label.textContent = state.info.labels[i];
    box.append(canvas, label);
    box.addEventListener("click", () => goToPage(i));
    panel.append(box);
    v.thumb = box;
    v.thumbDone = false;
    thumbObserver.observe(box);
  });
}

function isThumbVisible(thumb) {
  if ($("sidebar").hidden) return false;
  const panel = $("thumbs");
  return thumb.offsetTop + thumb.offsetHeight >= panel.scrollTop - 200 && thumb.offsetTop <= panel.scrollTop + panel.clientHeight + 200;
}

async function renderThumb(i) {
  const v = views[i];
  if (!v || v.thumbDone || $("sidebar").hidden) return;
  v.thumbDone = true;
  const [x0, , x1] = state.info.sizes[i];
  const scale = (THUMB_WIDTH * devicePixelRatio) / (x1 - x0);
  try {
    const img = await rpc("render", { index: i, scale });
    const canvas = v.thumb.querySelector("canvas");
    canvas.width = img.width;
    canvas.height = img.height;
    canvas.getContext("2d").putImageData(new ImageData(img.pixels, img.width, img.height), 0, 0);
  } catch {
    v.thumbDone = false;
  }
}

function buildOutline() {
  const panel = $("outline");
  panel.replaceChildren();
  const items = state.info.outline;
  if (!items || !items.length) {
    const p = document.createElement("div");
    p.className = "none";
    p.textContent = "This PDF has no outline.";
    panel.append(p);
    return;
  }
  const build = (list) => {
    const ul = document.createElement("ul");
    for (const item of list) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.textContent = item.title || "(untitled)";
      a.addEventListener("click", () => {
        if (typeof item.page === "number" && item.page >= 0) goToPage(item.page);
        else if (item.uri && /^https?:/i.test(item.uri)) window.open(item.uri, "_blank", "noopener");
      });
      li.append(a);
      if (item.down) li.append(build(item.down));
      ul.append(li);
    }
    return ul;
  };
  panel.append(build(items));
}

function toggleSidebar(show = $("sidebar").hidden) {
  $("sidebar").hidden = !show;
  $("btn-sidebar").classList.toggle("on", show);
  localStorage.setItem("sidebar", show ? "1" : "0");
  if (state.info) {
    if (state.zoomMode) applyZoom(state.zoomMode);
    views.forEach((v) => {
      if (v.thumb && isThumbVisible(v.thumb)) renderThumb(Number(v.thumb.dataset.index));
    });
    setCurrent(state.current);
  }
}

function showSidebarTab(tab) {
  $("tab-pages").classList.toggle("on", tab === "pages");
  $("tab-outline").classList.toggle("on", tab === "outline");
  $("thumbs").hidden = tab !== "pages";
  $("outline").hidden = tab !== "outline";
}

// -------------------------------------------------------------------- search

function openFind() {
  if (!state.info) return;
  $("findbar").hidden = false;
  const input = $("find-input");
  if (state.selection?.text && state.selection.text.length < 100) input.value = state.selection.text.trim();
  input.focus();
  input.select();
}

function closeFind() {
  $("findbar").hidden = true;
  state.search = { needle: "", hits: [], index: -1, running: state.search.running + 1 };
  $("find-status").textContent = "";
  redrawOverlays();
  $("viewer").focus();
}

async function runSearch(needle) {
  const run = state.search.running + 1;
  state.search = { needle, hits: [], index: -1, running: run };
  redrawOverlays();
  if (!needle) {
    $("find-status").textContent = "";
    return;
  }
  const count = state.info.pageCount;
  const order = [...Array(count).keys()].map((k) => (state.current + k) % count);
  for (const i of order) {
    const hits = await rpc("search", { index: i, needle });
    if (state.search.running !== run) return;
    for (const quads of hits) state.search.hits.push({ page: i, quads });
    drawQuads(i, hits.flat(), "hit");
    if (state.search.index < 0 && state.search.hits.length) gotoHit(0);
    $("find-status").textContent = state.search.hits.length ? `${state.search.index + 1} of ${state.search.hits.length}…` : "Searching…";
  }
  state.search.hits.sort((a, b) => a.page - b.page || a.quads[0][1] - b.quads[0][1]);
  const first = state.search.hits.findIndex((h) => h.page >= state.current);
  if (state.search.hits.length) gotoHit(Math.max(0, first));
  else $("find-status").textContent = "No matches";
}

function gotoHit(n) {
  const { hits } = state.search;
  if (!hits.length) return;
  state.search.index = (n + hits.length) % hits.length;
  const hit = hits[state.search.index];
  redrawOverlays();
  const box = quadBox(hit.page, hit.quads[0]);
  const viewer = $("viewer");
  const el = views[hit.page].el;
  const top = el.offsetTop + box.top;
  if (top < viewer.scrollTop || top + box.height > viewer.scrollTop + viewer.clientHeight) {
    viewer.scrollTop = top - viewer.clientHeight / 3;
  }
  const left = el.offsetLeft + box.left;
  if (left < viewer.scrollLeft || left + box.width > viewer.scrollLeft + viewer.clientWidth) {
    viewer.scrollLeft = left - viewer.clientWidth / 3;
  }
  $("find-status").textContent = `${state.search.index + 1} of ${hits.length}`;
}

// ---------------------------------------------------------- undo, save, print

async function refreshState() {
  const s = await rpc("state");
  state.dirty = s.dirty || state.exportPending;
  $("btn-undo").disabled = !s.canUndo;
  $("btn-redo").disabled = !s.canRedo;
  $("btn-save").classList.toggle("dirty", state.dirty);
  $("btn-save").title = state.dirty ? "Save a copy with your highlights (Ctrl+S): unsaved changes" : "Save a copy (Ctrl+S)";
}

async function undo() {
  if (await rpc("undo")) afterHistoryChange();
}

async function redo() {
  if (await rpc("redo")) afterHistoryChange();
}

async function afterHistoryChange() {
  clearSelection();
  refreshAll();
  await refreshState();
}

async function save() {
  if (!state.info) return;
  showBusy("Saving…");
  let bytes;
  try {
    bytes = await rpc("save");
  } catch (err) {
    hideBusy();
    showError(`Could not save. ${err.message}`);
    return;
  }
  hideBusy();
  state.exportPending = true;
  // The worker reopened the saved copy, so cached annotation data is stale.
  clearSelection();
  refreshAll();
  await refreshState();
  const blob = new Blob([bytes], { type: "application/pdf" });
  if (window.showSaveFilePicker) {
    try {
      const handle = await window.showSaveFilePicker({
        suggestedName: state.fileName,
        types: [{ description: "PDF document", accept: { "application/pdf": [".pdf"] } }],
      });
      const out = await handle.createWritable();
      await out.write(blob);
      await out.close();
      toast(`Saved ${handle.name}`);
      await markExported();
      return;
    } catch (err) {
      if (err.name === "AbortError") return;
      // Pickers are blocked in some frames: fall back to a download.
    }
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = state.fileName;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
  toast(`Saved ${state.fileName} to your downloads`);
  await markExported();
}

async function markExported() {
  state.exportPending = false;
  await refreshState();
}

async function print() {
  if (!state.info) return;
  const root = $("print-root");
  const urls = [];
  root.replaceChildren();
  try {
    for (let i = 0; i < state.info.pageCount; i++) {
      showBusy(`Preparing page ${i + 1} of ${state.info.pageCount} for printing…`);
      const img = await rpc("render", { index: i, scale: PRINT_DPI / 72, quality: "print" });
      const url = URL.createObjectURL(new Blob([img.jpeg], { type: "image/jpeg" }));
      urls.push(url);
      const el = new Image();
      el.src = url;
      await el.decode();
      root.append(el);
    }
    hideBusy();
    window.print();
  } catch (err) {
    hideBusy();
    showError(`Could not print. ${err.message}`);
  } finally {
    root.replaceChildren();
    urls.forEach((u) => URL.revokeObjectURL(u));
  }
}

// ------------------------------------------------------------------ feedback

function showBusy(text) {
  $("busy-text").textContent = text;
  $("busy").hidden = false;
}

function hideBusy() {
  $("busy").hidden = true;
}

let toastTimer = 0;
function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.hidden = true;
  }, 2500);
}

function showError(text) {
  if (!state.info) {
    $("empty").hidden = false;
    $("empty").querySelector("p").textContent = text;
  } else {
    toast(text);
  }
}

// ------------------------------------------------------------------- wiring

function isTyping(target) {
  return target instanceof HTMLInputElement || target instanceof HTMLSelectElement || target instanceof HTMLTextAreaElement;
}

function wire() {
  $("btn-sidebar").addEventListener("click", () => toggleSidebar());
  $("tab-pages").addEventListener("click", () => showSidebarTab("pages"));
  $("tab-outline").addEventListener("click", () => showSidebarTab("outline"));
  $("btn-open").addEventListener("click", () => $("file-input").click());
  $("btn-open-empty").addEventListener("click", () => $("file-input").click());
  $("file-input").addEventListener("change", (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (file) openFile(file);
  });
  $("btn-save").addEventListener("click", save);
  $("btn-print").addEventListener("click", print);
  $("btn-prev").addEventListener("click", () => goToPage(state.current - 1));
  $("btn-next").addEventListener("click", () => goToPage(state.current + 1));
  $("page-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      goToPage(pageFromInput());
      $("viewer").focus();
    }
  });
  $("page-input").addEventListener("blur", () => {
    if (state.info) $("page-input").value = state.info.labels[state.current];
  });
  $("btn-zoom-in").addEventListener("click", () => zoomStep(1));
  $("btn-zoom-out").addEventListener("click", () => zoomStep(-1));
  $("zoom-select").addEventListener("change", (e) => {
    const v = e.target.value;
    if (v === "custom") return;
    applyZoom(v.startsWith("fit") ? v : Number(v));
    $("viewer").focus();
  });
  $("btn-select").addEventListener("click", () => setTool("select"));
  $("btn-highlight").addEventListener("click", () => setTool(state.tool === "highlight" ? "select" : "highlight"));
  $("btn-undo").addEventListener("click", undo);
  $("btn-redo").addEventListener("click", redo);
  $("btn-find").addEventListener("click", openFind);
  $("pop-highlight").addEventListener("click", highlightSelection);
  $("pop-copy").addEventListener("click", () => {
    copySelection();
    hidePops();
  });
  $("pop-remove").addEventListener("click", removeSelectedHighlight);

  const findInput = $("find-input");
  findInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      if (findInput.value !== state.search.needle) runSearch(findInput.value);
      else gotoHit(state.search.index + (e.shiftKey ? -1 : 1));
    } else if (e.key === "Escape") {
      closeFind();
    }
  });
  $("find-next").addEventListener("click", () => {
    if (findInput.value !== state.search.needle) runSearch(findInput.value);
    else gotoHit(state.search.index + 1);
  });
  $("find-prev").addEventListener("click", () => gotoHit(state.search.index - 1));
  $("find-close").addEventListener("click", closeFind);

  const viewer = $("viewer");
  let scrollFrame = 0;
  viewer.addEventListener("scroll", () => {
    hidePops();
    cancelAnimationFrame(scrollFrame);
    scrollFrame = requestAnimationFrame(updateCurrentFromScroll);
  });
  viewer.addEventListener(
    "wheel",
    (e) => {
      if (!e.ctrlKey || !state.info) return;
      e.preventDefault();
      zoomStep(e.deltaY < 0 ? 1 : -1);
    },
    { passive: false },
  );
  let resizeTimer = 0;
  new ResizeObserver(() => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (state.info && state.zoomMode) applyZoom(state.zoomMode);
    }, 100);
  }).observe(viewer);

  viewer.addEventListener("dragover", (e) => {
    e.preventDefault();
    viewer.classList.add("drop");
  });
  viewer.addEventListener("dragleave", () => viewer.classList.remove("drop"));
  viewer.addEventListener("drop", (e) => {
    e.preventDefault();
    viewer.classList.remove("drop");
    const file = [...e.dataTransfer.files].find((f) => f.type === "application/pdf" || /\.pdf$/i.test(f.name));
    if (file) openFile(file);
  });

  document.addEventListener("keydown", onKey);
  window.addEventListener("beforeunload", (e) => {
    if (state.dirty) e.preventDefault();
  });
}

function onKey(e) {
  const mod = e.ctrlKey || e.metaKey;
  const key = e.key.toLowerCase();
  if (mod && key === "o") {
    e.preventDefault();
    $("file-input").click();
    return;
  }
  if (!state.info) return;
  if (mod && key === "s") return void (e.preventDefault(), save());
  if (mod && key === "p") return void (e.preventDefault(), print());
  if (mod && key === "f") return void (e.preventDefault(), openFind());
  if (mod && (key === "=" || key === "+")) return void (e.preventDefault(), zoomStep(1));
  if (mod && key === "-") return void (e.preventDefault(), zoomStep(-1));
  if (mod && key === "0") return void (e.preventDefault(), applyZoom(1));
  if (isTyping(e.target) || $("password-dialog").open) return;
  if (mod && key === "z" && !e.shiftKey) return void (e.preventDefault(), undo());
  if (mod && (key === "y" || (key === "z" && e.shiftKey))) return void (e.preventDefault(), redo());
  if (mod) return;
  const viewer = $("viewer");
  const noSideScroll = viewer.scrollWidth <= viewer.clientWidth;
  switch (e.key) {
    case "Escape":
      if (!$("findbar").hidden) closeFind();
      else clearSelection();
      break;
    case "Delete":
    case "Backspace":
      if (state.selectedAnnot) {
        e.preventDefault();
        removeSelectedHighlight();
      }
      break;
    case "h":
    case "H":
      if (state.selection && state.tool === "select") highlightSelection();
      else setTool(state.tool === "highlight" ? "select" : "highlight");
      break;
    case "s":
    case "S":
      setTool("select");
      break;
    case "Home":
      e.preventDefault();
      goToPage(0);
      break;
    case "End":
      e.preventDefault();
      goToPage(state.info.pageCount - 1);
      break;
    case "ArrowLeft":
      if (noSideScroll) {
        e.preventDefault();
        goToPage(state.current - 1);
      }
      break;
    case "ArrowRight":
      if (noSideScroll) {
        e.preventDefault();
        goToPage(state.current + 1);
      }
      break;
    default:
  }
}

// --------------------------------------------------------------------- start

async function start() {
  wire();
  buildColorButtons();
  if (localStorage.getItem("sidebar") === "1") toggleSidebar(true);
  await loadIcons();
  const handled = await loadFromStream();
  if (!handled) $("empty").hidden = false;
  window.focus();
}

$("empty").hidden = true;
start();

// For tests: expose read-only hooks.
globalThis.__openmarkup = {
  state,
  rpc,
  get views() {
    return views;
  },
};
