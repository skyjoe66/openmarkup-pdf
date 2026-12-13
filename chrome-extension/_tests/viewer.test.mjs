// End-to-end tests: load the built extension into Chromium, open PDFs the
// way a user would (a link and a local file), highlight text, search, undo,
// and save. Run after `npm run build`. Needs a display (use xvfb-run on Linux)
// because Chrome only hands PDFs to extensions in headed mode.

import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import * as mupdf from "mupdf";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const extension = path.join(root, "build", "extension");
const work = fs.mkdtempSync(path.join(os.tmpdir(), "openmarkup-ext-"));
const pdfPath = path.join(work, "sample.pdf");
const SCREENSHOT = process.env.SCREENSHOT_DIR;

/** Three pages of known text, made with MuPDF so no fixture file is needed. */
function makeSample() {
  const doc = new mupdf.PDFDocument();
  const font = doc.addSimpleFont(new mupdf.Font("Helvetica"));
  const resources = doc.addObject({ Font: { F1: font } });
  for (let i = 1; i <= 3; i++) {
    const contents = [
      "BT /F1 18 Tf 72 720 Td (Chapter " + i + ") Tj ET",
      "BT /F1 12 Tf 72 690 Td (The quick brown fox jumps over the lazy dog.) Tj ET",
      "BT /F1 12 Tf 72 672 Td (A second line of sample text for reading.) Tj ET",
    ].join("\n");
    const page = doc.addPage([0, 0, 612, 792], 0, resources, contents);
    doc.insertPage(-1, page);
  }
  fs.writeFileSync(pdfPath, doc.saveToBuffer("").asUint8Array());
}

let server;
let context;
let port;

before(async () => {
  assert.ok(fs.existsSync(path.join(extension, "manifest.json")), "Run npm run build first");
  makeSample();
  server = http.createServer((req, res) => {
    res.writeHead(200, { "content-type": "application/pdf" });
    res.end(fs.readFileSync(pdfPath));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  port = server.address().port;
  context = await chromium.launchPersistentContext(path.join(work, "profile"), {
    headless: false,
    acceptDownloads: true,
    viewport: { width: 1200, height: 900 },
    args: [`--disable-extensions-except=${extension}`, `--load-extension=${extension}`],
  });
});

after(async () => {
  await context?.close();
  server?.close();
});

/** Open a URL and return the page plus the reader frame once the PDF is loaded. */
async function openPdf(url) {
  const page = await context.newPage();
  await page.goto(url).catch(() => {});
  let frame = null;
  for (let t = 0; t < 100 && !frame; t++) {
    frame = page.frames().find((f) => f.url().startsWith("chrome-extension://") && f.url().endsWith("/viewer.html"));
    if (!frame) await page.waitForTimeout(100);
  }
  assert.ok(frame, `reader frame did not load for ${url}`);
  await frame.waitForFunction(() => globalThis.__openmarkup?.state.info?.pageCount > 0, null, { timeout: 15000 });
  await frame.waitForFunction(() => globalThis.__openmarkup.views[0].scale > 0, null, { timeout: 15000 });
  return { page, frame };
}

/** Page-space point (PDF points, top-left origin) to screen coordinates. */
async function screenPoint(frame, index, x, y) {
  const box = await frame.locator(".page").nth(index).boundingBox();
  const zoom = await frame.evaluate(() => globalThis.__openmarkup.state.zoom);
  const s = (zoom * 96) / 72;
  return { x: box.x + x * s, y: box.y + y * s };
}

async function drag(page, from, to) {
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move((from.x + to.x) / 2, (from.y + to.y) / 2, { steps: 4 });
  await page.mouse.move(to.x, to.y, { steps: 4 });
  await page.mouse.up();
}

/** Poll until an async check in the test process is true. */
async function until(check, timeout = 10000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    if (await check()) return;
    await new Promise((r) => setTimeout(r, 100));
  }
  assert.fail("timed out waiting for " + check);
}

async function highlightCount(frame, index) {
  return frame.evaluate(async (i) => (await globalThis.__openmarkup.rpc("highlights", { index: i })).length, index);
}

test("opens a PDF link, highlights text, searches, undoes and saves", async () => {
  const { page, frame } = await openPdf(`http://127.0.0.1:${port}/files/sample.pdf`);
  const info = await frame.evaluate(() => globalThis.__openmarkup.state.info);
  assert.equal(info.pageCount, 3);
  const fileName = await frame.evaluate(() => globalThis.__openmarkup.state.fileName);
  assert.equal(fileName, "sample.pdf");

  // The first page has dark (text) pixels drawn.
  const inked = await frame.evaluate(() => {
    const c = globalThis.__openmarkup.views[0].canvas;
    const data = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
    let dark = 0;
    for (let k = 0; k < data.length; k += 4) if (data[k] < 100) dark++;
    return dark;
  });
  assert.ok(inked > 100, "page 1 should show text");

  // Select text on page 1 and highlight it from the pop-up.
  // Line 2 baseline is at y = 792 - 690 = 102 in top-left page space.
  await drag(page, await screenPoint(frame, 0, 74, 98), await screenPoint(frame, 0, 200, 98));
  const selected = await frame.evaluate(() => globalThis.__openmarkup.state.selection?.text);
  assert.match(selected, /quick brown/);
  await frame.locator("#pop-highlight").click();
  await frame.waitForFunction(() => !globalThis.__openmarkup.state.selection);
  assert.equal(await highlightCount(frame, 0), 1);

  if (SCREENSHOT) {
    await frame.locator("#btn-sidebar").click();
    await drag(page, await screenPoint(frame, 0, 74, 116), await screenPoint(frame, 0, 230, 116));
    await page.waitForTimeout(500);
    await page.screenshot({ path: path.join(SCREENSHOT, "reader.png") });
    await page.keyboard.press("Escape");
    await frame.locator("#btn-sidebar").click();
  }

  // Highlighter tool: dragging highlights straight away. Then undo it.
  await frame.locator("#btn-highlight").click();
  await frame.locator("#page-input").fill("2");
  await frame.locator("#page-input").press("Enter");
  await drag(page, await screenPoint(frame, 1, 74, 116), await screenPoint(frame, 1, 180, 116));
  await until(async () => (await highlightCount(frame, 1)) === 1);
  await frame.locator("#btn-undo").click();
  await until(async () => (await highlightCount(frame, 1)) === 0);
  assert.equal(await highlightCount(frame, 0), 1, "undo only removes the last highlight");
  await frame.locator("#btn-select").click();

  // Find finds the word on every page.
  await page.keyboard.press("Control+f");
  await frame.locator("#find-input").fill("lazy");
  await frame.locator("#find-input").press("Enter");
  await frame.waitForFunction(() => /^[1-3] of 3$/.test(document.getElementById("find-status").textContent));
  await frame.locator("#find-input").press("Escape");

  // Save: Chrome shows its Save As dialog (showSaveFilePicker). Automation
  // can't drive the native dialog, so stand in a handle that keeps the bytes.
  await frame.evaluate(() => {
    window.showSaveFilePicker = async (options) => ({
      name: options.suggestedName,
      createWritable: async () => ({
        write: async (blob) => {
          window.__saved = { name: options.suggestedName, bytes: [...new Uint8Array(await blob.arrayBuffer())] };
        },
        close: async () => {},
      }),
    });
  });
  await frame.locator("#btn-save").click();
  await frame.waitForFunction(() => !!window.__saved, null, { timeout: 15000 });
  const result = await frame.evaluate(() => window.__saved);
  assert.equal(result.name, "sample.pdf");
  const doc = mupdf.Document.openDocument(Uint8Array.from(result.bytes), "application/pdf");
  assert.equal(doc.countPages(), 3);
  const annots = doc.asPDF().loadPage(0).getAnnotations();
  assert.deepEqual(annots.map((a) => a.getType()), ["Highlight"]);
  assert.equal(doc.asPDF().loadPage(1).getAnnotations().length, 0);
  // The saved file keeps the original bytes and appends the highlight.
  const original = fs.readFileSync(pdfPath);
  assert.ok(Buffer.from(result.bytes.slice(0, original.length)).equals(original), "incremental save");

  // Print renders every page to an image, then opens Chrome's print dialog.
  const printed = await frame.evaluate(async () => {
    let count = -1;
    window.print = () => {
      count = document.querySelectorAll("#print-root img").length;
    };
    document.getElementById("btn-print").click();
    for (let t = 0; t < 100 && count < 0; t++) await new Promise((r) => setTimeout(r, 100));
    return count;
  });
  assert.equal(printed, 3);

  // Without the picker (older Chrome), saving falls back to a download.
  await frame.evaluate(() => {
    window.showSaveFilePicker = undefined;
  });
  const downloadPromise = page.waitForEvent("download", { timeout: 15000 });
  await frame.locator("#btn-save").click();
  const download = await downloadPromise;
  assert.equal(download.suggestedFilename(), "sample.pdf");
  const again = mupdf.Document.openDocument(fs.readFileSync(await download.path()), "application/pdf");
  assert.equal(again.asPDF().loadPage(0).getAnnotations().length, 1);
  await frame.waitForFunction(() => !globalThis.__openmarkup.state.dirty);

  // Clicking the highlight selects it; Delete removes it.
  await page.keyboard.press("Home");
  await page.mouse.click(...Object.values(await screenPoint(frame, 0, 100, 98)));
  await frame.waitForFunction(() => !!globalThis.__openmarkup.state.selectedAnnot);
  await page.keyboard.press("Delete");
  await until(async () => (await highlightCount(frame, 0)) === 0);
  await page.close();
});

test("opens a local file without file access permission", async () => {
  const { page, frame } = await openPdf(`file://${pdfPath}`);
  assert.equal(await frame.evaluate(() => globalThis.__openmarkup.state.info.pageCount), 3);
  await page.close();
});

test("toolbar button opens an empty reader", async () => {
  const [sw] = context.serviceWorkers().length ? context.serviceWorkers() : [await context.waitForEvent("serviceworker")];
  const id = new URL(sw.url()).host;
  const page = await context.newPage();
  await page.goto(`chrome-extension://${id}/viewer.html`);
  await page.waitForSelector("#empty:not([hidden])");
  const [chooser] = await Promise.all([page.waitForEvent("filechooser"), page.click("#btn-open-empty")]);
  await chooser.setFiles(pdfPath);
  await page.waitForFunction(() => globalThis.__openmarkup.state.info?.pageCount === 3);
  await page.close();
});
