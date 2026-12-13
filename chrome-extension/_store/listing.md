# Chrome Web Store listing: OpenMarkup PDF Reader

Copy for the Chrome Web Store developer dashboard. Assets in this folder.

## Upload

1. Open the latest green CI run for the branch (Actions > CI), download the artifact `OpenMarkupPDF-chrome-extension`, and unzip it once. Inside is `openmarkup-pdf-chrome-<version>.zip`. Upload that inner zip as-is; do not unzip it.
2. Developer dashboard > Items > New item > upload the zip. For an update, open the item > Package > Upload new package. Bump `version` in `chrome-extension/package.json` first; the Store rejects a version it has already seen.
3. Fill in the tabs below, then Submit for review.

To try it before publishing: unzip the inner zip to a folder, open `chrome://extensions`, turn on Developer mode, and choose Load unpacked.

## Store listing tab

**Name** (from the manifest): OpenMarkup PDF Reader

**Summary** (from the manifest, 132 characters max): Open PDF links in a clean reader. Highlight text and save a copy with your highlights. Free and open source.

**Description:**

OpenMarkup PDF Reader opens the PDFs you click in Chrome, from websites or from files on your computer, in a clean reader built for reading and marking up.

Read
- Smooth scrolling with page thumbnails and the document's outline
- Zoom to fit width, fit page, or any size
- Find words and phrases across the whole document
- Click links inside the PDF to jump to sections or open web pages

Highlight
- Select text and click Highlight, or turn on the highlighter and drag across text
- Four colors: yellow, green, blue, and pink
- Click a highlight to remove it; undo and redo any change
- Copy selected text

Save and print
- Save a copy of the PDF with your highlights to any folder. Highlights are standard PDF annotations, so they show in Adobe Acrobat, Chrome, Edge, and other readers.
- Print with your highlights

Private by design
- Your PDFs never leave your computer. The reader runs entirely in your browser, makes no network requests of its own, and collects no data.
- No account, no ads, no tracking, and no browser permissions.

Free and open source under the GNU AGPL v3.0 or later. Built on the MuPDF engine, the same engine as OpenMarkup PDF for Windows, available free in the Microsoft Store.

**Category:** Tools (or Productivity > Tools, depending on the dashboard's list)

**Language:** English

**Graphic assets:**
- Store icon: `src/icons/icon128.png`
- Screenshots (1280 x 800): `screenshot-1-highlight.png`, `screenshot-2-find-dark.png`
- Small promo tile (440 x 280): `promo-tile-440x280.png`

**Official URL / homepage:** https://github.com/skyjoe66/openmarkup-pdf

**Support URL:** https://github.com/skyjoe66/openmarkup-pdf/issues

## Privacy tab

**Single purpose:** View PDF documents in Chrome and highlight their text.

**Permission justification:** The extension requests no permissions. It registers as Chrome's PDF viewer through the `mime_types_handler` manifest key so that PDFs open in it. Remote code: No. All code, including the MuPDF WebAssembly engine, ships inside the package.

**Data usage:** The extension does not collect or transmit any of the listed data types. Tick none, then certify that you do not sell or transfer user data to third parties, do not use or transfer it for purposes unrelated to the item's single purpose, and do not use or transfer it to determine creditworthiness or for lending.

**Privacy policy URL:** https://github.com/skyjoe66/openmarkup-pdf/blob/main/PRIVACY.md

## Distribution tab

Visibility: Public. Regions: All regions. Price: Free.
