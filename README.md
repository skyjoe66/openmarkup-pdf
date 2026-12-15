# OpenMarkup PDF

OpenMarkup PDF is a free PDF reader, creator and editor for Windows and Linux, with a
companion Chrome extension for reading and highlighting PDFs in the browser. It has no
accounts, no advertising and no tracking, and your files stay on your computer.

## Get OpenMarkup PDF

| Version | What it does | Get it |
| --- | --- | --- |
| **Windows** 10 and 11 | The full editor | [Microsoft Store](https://apps.microsoft.com/detail/9nc9z454qjh2) (keeps itself up to date) |
| **Linux** (64-bit Intel/AMD) | The full editor, as an AppImage | [Download the AppImage](https://github.com/skyjoe66/openmarkup-pdf/releases/latest/download/OpenMarkupPDF-x86_64.AppImage) (`OpenMarkupPDF-x86_64.AppImage`) |
| **Chrome** extension | OpenMarkup PDF Reader: opens PDF links in Chrome to read, search and highlight | [Chrome Web Store](https://chromewebstore.google.com/detail/openmarkup-pdf-reader/cmjnhgjjdiaofhenaklhhcbhomkghmpc) (keeps itself up to date) |

The source code of every version is on the [Releases page](https://github.com/skyjoe66/openmarkup-pdf/releases).

## The editor (Windows and Linux)

- Read PDFs in tabs with thumbnails, bookmarks, search and text selection
- Highlight, underline, strike out, add notes and comments, with undo and redo
- Redact: remove text, images and drawings for good, then check the saved file
- Insert, delete, move, rotate, extract and split pages; combine PDFs and pictures into a new PDF
- Add text boxes, shapes, drawings and pictures; fill in PDF forms; print
- Scan pages from any Windows (WIA) or Linux (SANE) scanner into a new PDF or an open one
- Recognize text on scanned pages (OCR, English and Spanish built in, more to download) so it can be searched, selected, redacted and edited

### Installing the Linux AppImage

An AppImage is a single file that holds the whole app, so nothing is installed
system-wide. Keep it in an apps folder rather than in Downloads. `~/Applications` is the
usual place (`~` means your home folder).

[Download the AppImage](https://github.com/skyjoe66/openmarkup-pdf/releases/latest/download/OpenMarkupPDF-x86_64.AppImage),
then move it to `~/Applications`, make it executable and open it:

```bash
mkdir -p ~/Applications
mv ~/Downloads/OpenMarkupPDF-x86_64.AppImage ~/Applications/
chmod +x ~/Applications/OpenMarkupPDF-x86_64.AppImage
~/Applications/OpenMarkupPDF-x86_64.AppImage
```

The release page's "Source code" files are the program's source, not the app; you do
not need them to run it.

#### Add it to your app menu

To start the app from the menu, pin it to the panel or dock, and see it under Open With
for PDFs, add a launcher (a `.desktop` file) and its icon. Run this once after the steps
above:

```bash
cd ~/Applications
./OpenMarkupPDF-x86_64.AppImage --appimage-extract io.github.skyjoe66.OpenMarkupPDF.png
mkdir -p ~/.local/share/icons ~/.local/share/applications
mv squashfs-root/io.github.skyjoe66.OpenMarkupPDF.png ~/.local/share/icons/
rm -r squashfs-root
cat > ~/.local/share/applications/io.github.skyjoe66.OpenMarkupPDF.desktop <<EOF
[Desktop Entry]
Type=Application
Name=OpenMarkup PDF
Comment=Read, mark up, redact, scan and edit PDFs
Exec="$HOME/Applications/OpenMarkupPDF-x86_64.AppImage" %F
Icon=$HOME/.local/share/icons/io.github.skyjoe66.OpenMarkupPDF.png
Terminal=false
Categories=Office;Viewer;
MimeType=application/pdf;
StartupWMClass=OpenMarkupPDF
EOF
update-desktop-database ~/.local/share/applications
```

OpenMarkup PDF then appears in the menu under Office. The `StartupWMClass` line ties the
app's window to the launcher, so a pinned icon and the open window share one panel
button. For a new version, download it and replace the file in `~/Applications`, keeping
the same name; the launcher keeps working.

To remove the app, delete `~/Applications/OpenMarkupPDF-x86_64.AppImage`,
`~/.local/share/applications/io.github.skyjoe66.OpenMarkupPDF.desktop` and
`~/.local/share/icons/io.github.skyjoe66.OpenMarkupPDF.png`.

#### Requirements

It runs on Ubuntu 22.04 and later, Linux Mint 21 and later, and other distributions of
the same age or newer. Desktop systems already have everything it needs. On a minimal
system or in WSL on Windows, first install the graphics libraries:
`sudo apt install libgl1 libegl1`.

Scanning uses your system's scanner service (SANE). Many scanners work as they are. Network
scanners need the `sane-airscan` package, and some brands need the maker's Linux driver,
for example Brother's brscan. If `scanimage -L` in a terminal lists your scanner, OpenMarkup
PDF can use it.

## The Chrome extension

OpenMarkup PDF Reader opens the PDFs you click in Chrome, from websites or from files on
your computer, in a clean reader. You can find text, follow links, highlight text in four
colors, and save a copy with your highlights. It asks for no browser permissions and makes
no network requests of its own. It needs Chrome 151 or later.

Install it from the [Chrome Web Store](https://chromewebstore.google.com/detail/openmarkup-pdf-reader/cmjnhgjjdiaofhenaklhhcbhomkghmpc). Each release also
attaches `openmarkup-pdf-chrome-<version>.zip`, which you can unzip and add with Load
unpacked in `chrome://extensions` (Developer mode on). The extension's code is in
[chrome-extension/](chrome-extension/).

## Privacy

The app and the extension collect no personal data. Details are in the
[privacy policy](PRIVACY.md).

## License

OpenMarkup PDF is free software: you can redistribute it and/or modify it under the terms of the
[GNU Affero General Public License](LICENSE), version 3 or (at your option) any later
version. It comes with no warranty.

Copyright (C) 2026 Joe Caridi

OpenMarkup PDF uses [PyMuPDF and MuPDF](https://mupdf.com) (AGPL) for PDF work and
[Qt for Python](https://doc.qt.io/qtforpython-6/) (LGPL) for its interface. The Chrome
extension uses [MuPDF.js](https://mupdf.com) (AGPL). The full list of bundled components and
their licenses is in [licenses/THIRD_PARTY_NOTICES.txt](licenses/THIRD_PARTY_NOTICES.txt),
and in the app under Help > Licenses and Notices.

## Build from source

### Windows

You need Windows, Python 3.13 and [Inno Setup 6](https://jrsoftware.org/isinfo.php)
(`winget install JRSoftware.InnoSetup`).

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python _packaging\fetch_tessdata.py         # English + Spanish OCR files (checked by hash)
pytest -q                                    # tests
python -m openmarkup                         # run from source
python -m openmarkup --fake-scanner          # try the Scan dialog without a scanner
powershell -ExecutionPolicy Bypass -File _packaging\build.ps1   # app + installer
```

The installer is written to `_packaging\output`. Release steps are in
[_packaging/RELEASING.md](_packaging/RELEASING.md).

### Linux

On Ubuntu 22.04 or later, with Python 3.13:

```bash
sudo apt install libegl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
    libxcb-image0 libxcb-render-util0 libxcb-shape0 binutils libsane-dev
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python _packaging/fetch_tessdata.py
QT_QPA_PLATFORM=offscreen pytest -q          # tests
python -m openmarkup                         # run from source
bash _packaging/build_appimage.sh            # app + AppImage in _packaging/output
```

CI builds the AppImage on every push (artifact "OpenMarkupPDF-linux-appimage").

### Chrome extension

You need Node.js 22.

```bash
cd chrome-extension
npm ci
npm run build                                # build/extension and the store zip
npx playwright install chromium && xvfb-run -a npm test
```

## Reporting problems

Open an [issue](https://github.com/skyjoe66/openmarkup-pdf/issues). In the app, Help > Open Log
Folder shows the error log, which helps with crashes.
