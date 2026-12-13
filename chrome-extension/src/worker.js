// OpenMarkup PDF for Chrome: PDF engine worker.
// Copyright (C) 2026 Joe Caridi. AGPL-3.0-or-later (see LICENSE).
//
// Runs MuPDF.js off the UI thread. The page sends {id, cmd, args} and gets
// back {id, result} or {id, error}. All coordinates are PDF points in
// MuPDF's page space (the space page.getBounds() reports, rotation applied).

import * as mupdf from "./lib/mupdf.js";

/** @type {mupdf.PDFDocument | null} */
let doc = null;
/** Password that unlocked the document, reused when it is reopened after a save. */
let password = "";
/** @type {Map<number, mupdf.PDFPage>} */
const pages = new Map();
/** @type {Map<number, mupdf.StructuredText>} */
const texts = new Map();

const HIGHLIGHT_AUTHOR = "OpenMarkup PDF";

function page(index) {
  let p = pages.get(index);
  if (!p) {
    p = doc.loadPage(index);
    pages.set(index, p);
  }
  return p;
}

function text(index) {
  let t = texts.get(index);
  if (!t) {
    t = page(index).toStructuredText("preserve-whitespace");
    texts.set(index, t);
  }
  return t;
}

/** Drop cached page objects so annotations are re-read after undo/redo. */
function dropPages() {
  for (const p of pages.values()) p.destroy();
  pages.clear();
}

function dropAll() {
  dropPages();
  for (const t of texts.values()) t.destroy();
  texts.clear();
}

function info() {
  const count = doc.countPages();
  const sizes = [];
  for (let i = 0; i < count; i++) sizes.push(page(i).getBounds());
  let outline = null;
  try {
    outline = doc.loadOutline();
  } catch {
    outline = null;
  }
  const labels = [];
  for (let i = 0; i < count; i++) {
    try {
      labels.push(page(i).getLabel() || String(i + 1));
    } catch {
      labels.push(String(i + 1));
    }
  }
  return {
    pageCount: count,
    sizes,
    labels,
    outline,
    title: doc.getMetaData("info:Title") || "",
  };
}

function isHighlight(annot) {
  return annot.getType() === "Highlight";
}

const commands = {
  open({ data }) {
    if (doc) {
      dropAll();
      doc.destroy();
    }
    const opened = mupdf.Document.openDocument(new Uint8Array(data), "application/pdf");
    doc = opened.asPDF();
    password = "";
    if (!doc) throw new Error("This file is not a PDF.");
    if (doc.needsPassword()) return { needsPassword: true };
    doc.enableJournal();
    return info();
  },

  authenticate({ password: attempt }) {
    if (!doc.authenticatePassword(attempt)) return { needsPassword: true };
    password = attempt;
    doc.enableJournal();
    return info();
  },

  render({ index, scale, quality }) {
    const p = page(index);
    const matrix = mupdf.Matrix.scale(scale, scale);
    if (quality === "print") {
      const pix = p.toPixmap(matrix, mupdf.ColorSpace.DeviceRGB, false, true, "Print");
      const jpeg = pix.asJPEG(92);
      const result = { width: pix.getWidth(), height: pix.getHeight(), jpeg };
      pix.destroy();
      return transfer(result, [jpeg.buffer]);
    }
    const pix = p.toPixmap(matrix, mupdf.ColorSpace.DeviceRGB, true, true);
    const pixels = new Uint8ClampedArray(pix.getPixels());
    const result = { width: pix.getWidth(), height: pix.getHeight(), pixels };
    pix.destroy();
    return transfer(result, [pixels.buffer]);
  },

  /** Text selection between two points: quads to draw and the text to copy. */
  select({ index, p, q }) {
    const t = text(index);
    return { quads: t.highlight(p, q), text: t.copy(p, q) };
  },

  /** Whether a point sits on text (to show the text cursor). */
  hitText({ index, p }) {
    const quads = text(index).highlight(p, p);
    return quads.length > 0;
  },

  links({ index }) {
    return page(index)
      .getLinks()
      .map((link) => {
        const uri = link.getURI();
        const external = link.isExternal();
        let target = null;
        if (!external) {
          try {
            const dest = doc.resolveLinkDestination(link);
            target = { page: dest.page, y: Number.isFinite(dest.y) ? dest.y : null };
          } catch {
            target = null;
          }
        }
        return { rect: link.getBounds(), uri: external ? uri : null, target };
      });
  },

  highlights({ index }) {
    const out = [];
    page(index)
      .getAnnotations()
      .forEach((annot, i) => {
        if (isHighlight(annot)) out.push({ annot: i, quads: annot.getQuadPoints(), rect: annot.getBounds() });
      });
    return out;
  },

  addHighlight({ index, quads, color }) {
    if (!quads.length) return false;
    const p = page(index);
    doc.beginOperation("Highlight");
    try {
      const annot = p.createAnnotation("Highlight");
      annot.setColor(color);
      annot.setQuadPoints(quads);
      annot.setAuthor(HIGHLIGHT_AUTHOR);
      annot.update();
    } finally {
      doc.endOperation();
    }
    p.update();
    return true;
  },

  removeHighlight({ index, annot }) {
    const p = page(index);
    const target = p.getAnnotations()[annot];
    if (!target || !isHighlight(target)) return false;
    doc.beginOperation("Remove highlight");
    try {
      p.deleteAnnotation(target);
    } finally {
      doc.endOperation();
    }
    p.update();
    return true;
  },

  undo() {
    if (!doc.canUndo()) return false;
    doc.undo();
    dropPages();
    return true;
  },

  redo() {
    if (!doc.canRedo()) return false;
    doc.redo();
    dropPages();
    return true;
  },

  /** Undo history (used by tests). */
  journal() {
    return doc.getJournal();
  },

  state() {
    return { canUndo: doc.canUndo(), canRedo: doc.canRedo(), dirty: doc.hasUnsavedChanges() };
  },

  /** Find every hit on one page: a list of hits, each a list of quads. */
  search({ index, needle }) {
    return text(index).search(needle);
  },

  /**
   * Save with highlights. Incremental keeps the original bytes (and any
   * signatures) intact. The saved bytes are then reopened, because a second
   * incremental save from the same open document writes a broken xref chain.
   * Reopening clears undo history, as Save As does in the desktop app.
   */
  save() {
    const options = doc.canBeSavedIncrementally() ? "incremental" : "";
    const buffer = doc.saveToBuffer(options);
    const bytes = new Uint8Array(buffer.asUint8Array());
    buffer.destroy();
    dropAll();
    doc.destroy();
    doc = mupdf.Document.openDocument(bytes.slice(), "application/pdf").asPDF();
    if (doc.needsPassword()) doc.authenticatePassword(password);
    doc.enableJournal();
    return transfer(bytes, [bytes.buffer]);
  },
};

const TRANSFER = Symbol("transfer");

function transfer(value, list) {
  return { [TRANSFER]: list, value };
}

self.onmessage = (event) => {
  const { id, cmd, args } = event.data;
  try {
    const fn = commands[cmd];
    if (!fn) throw new Error(`Unknown command ${cmd}`);
    if (!doc && cmd !== "open") throw new Error("No document is open.");
    const out = fn(args || {});
    if (out && out[TRANSFER]) self.postMessage({ id, result: out.value }, out[TRANSFER]);
    else self.postMessage({ id, result: out });
  } catch (err) {
    self.postMessage({ id, error: String(err && err.message ? err.message : err) });
  }
};

self.postMessage({ ready: true });
