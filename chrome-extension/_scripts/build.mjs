// Build the Chrome extension into build/extension and zip it for the
// Chrome Web Store as build/openmarkup-pdf-chrome-<version>.zip.
//
//   npm ci && npm run build
//
// Copies src/, the pinned MuPDF.js engine from node_modules, the shared
// toolbar icons from the desktop app, and the license files. Stamps the
// version from package.json into manifest.json.

import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repo = path.resolve(root, "..");
const out = path.join(root, "build", "extension");
const pkg = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));

/** Toolbar icons shared with the desktop app (openmarkup/resources/icons). */
const ICONS = [
  "panel", "open", "save", "print", "prev", "next", "zoom_in", "zoom_out",
  "fit_width", "fit_page", "select", "highlight", "undo", "redo", "find", "close",
];

/** MuPDF.js files the worker loads. */
const MUPDF = ["mupdf.js", "mupdf-wasm.js", "mupdf-wasm.wasm"];

function copy(from, to) {
  fs.mkdirSync(path.dirname(to), { recursive: true });
  fs.copyFileSync(from, to);
}

function copyDir(from, to) {
  for (const entry of fs.readdirSync(from, { withFileTypes: true })) {
    const src = path.join(from, entry.name);
    const dst = path.join(to, entry.name);
    if (entry.isDirectory()) copyDir(src, dst);
    else copy(src, dst);
  }
}

fs.rmSync(path.join(root, "build"), { recursive: true, force: true });
copyDir(path.join(root, "src"), out);

const mupdfDir = path.join(root, "node_modules", "mupdf");
const mupdfPkg = JSON.parse(fs.readFileSync(path.join(mupdfDir, "package.json"), "utf8"));
if (mupdfPkg.version !== pkg.dependencies.mupdf) {
  throw new Error(`node_modules has mupdf ${mupdfPkg.version}, package.json pins ${pkg.dependencies.mupdf}. Run npm ci.`);
}
for (const name of MUPDF) copy(path.join(mupdfDir, "dist", name), path.join(out, "lib", name));

for (const name of ICONS) {
  copy(path.join(repo, "openmarkup", "resources", "icons", `${name}.svg`), path.join(out, "toolbar", `${name}.svg`));
}

copy(path.join(repo, "LICENSE"), path.join(out, "LICENSE.txt"));
copy(path.join(mupdfDir, "LICENSE"), path.join(out, "licenses", "MuPDF-LICENSE.txt"));
fs.writeFileSync(
  path.join(out, "licenses", "NOTICES.txt"),
  [
    "OpenMarkup PDF Reader for Chrome",
    "Copyright (C) 2026 Joe Caridi",
    "Licensed under the GNU Affero General Public License v3.0 or later (LICENSE.txt).",
    "Source code: https://github.com/skyjoe66/openmarkup-pdf (folder chrome-extension).",
    "",
    `MuPDF.js ${mupdfPkg.version}`,
    "Copyright (C) Artifex Software, Inc.",
    "Licensed under the GNU Affero General Public License v3.0 or later (MuPDF-LICENSE.txt).",
    "Source code: https://mupdf.com/releases and https://cgit.ghostscript.com/mupdf.git/",
    "",
  ].join("\n"),
);

const manifestPath = path.join(out, "manifest.json");
const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
manifest.version = pkg.version;
fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + "\n");

// Zip (deflate) without extra dependencies.
function listFiles(dir, base = dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const full = path.join(dir, e.name);
    return e.isDirectory() ? listFiles(full, base) : [path.relative(base, full).split(path.sep).join("/")];
  });
}

const CRC_TABLE = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});

function crc32(buf) {
  let c = 0xffffffff;
  for (const b of buf) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function zip(files, dir) {
  const parts = [];
  const central = [];
  let offset = 0;
  for (const name of files.sort()) {
    const data = fs.readFileSync(path.join(dir, name));
    const packed = zlib.deflateRawSync(data, { level: 9 });
    const nameBuf = Buffer.from(name, "utf8");
    const crc = crc32(data);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0x0800, 6); // UTF-8 names
    local.writeUInt16LE(8, 8); // deflate
    local.writeUInt16LE(0, 10);
    local.writeUInt16LE(0x5a21, 12); // fixed date: 2025-01-01
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(packed.length, 18);
    local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(nameBuf.length, 26);
    local.writeUInt16LE(0, 28);
    const head = Buffer.alloc(46);
    head.writeUInt32LE(0x02014b50, 0);
    head.writeUInt16LE(20, 4);
    head.writeUInt16LE(20, 6);
    head.writeUInt16LE(0x0800, 8);
    head.writeUInt16LE(8, 10);
    head.writeUInt16LE(0, 12);
    head.writeUInt16LE(0x5a21, 14);
    head.writeUInt32LE(crc, 16);
    head.writeUInt32LE(packed.length, 20);
    head.writeUInt32LE(data.length, 24);
    head.writeUInt16LE(nameBuf.length, 28);
    head.writeUInt32LE(offset, 42);
    parts.push(local, nameBuf, packed);
    central.push(head, nameBuf);
    offset += local.length + nameBuf.length + packed.length;
  }
  const centralBuf = Buffer.concat(central);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(files.length, 8);
  end.writeUInt16LE(files.length, 10);
  end.writeUInt32LE(centralBuf.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...parts, centralBuf, end]);
}

const zipPath = path.join(root, "build", `openmarkup-pdf-chrome-${pkg.version}.zip`);
fs.writeFileSync(zipPath, zip(listFiles(out), out));
console.log(`Built ${path.relative(root, out)} and ${path.relative(root, zipPath)}`);
