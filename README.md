# OpenMarkup PDF

OpenMarkup PDF is a free PDF reader, creator and editor for Windows 10 and 11.

- Read PDFs in tabs with thumbnails, bookmarks, search and text selection
- Highlight, underline, strike out, add notes and comments, with undo and redo
- Redact: remove text, images and drawings for good, then check the saved file
- Insert, delete, move, rotate, extract and split pages; combine PDFs and pictures into a new PDF
- Add text boxes, shapes, drawings and pictures; fill in PDF forms; print
- Scan pages from any Windows (WIA) scanner into a new PDF or an open one
- Recognize text on scanned pages (OCR, English and Spanish built in, more to download) so it can be searched, selected, redacted and edited

## Download

Install OpenMarkup PDF from the Microsoft Store (link coming with the first release). The Store keeps
it up to date. The source code of every Store version is on the
[Releases page](https://github.com/skyjoe66/openmarkup-pdf/releases).

## License

OpenMarkup PDF is free software: you can redistribute it and/or modify it under the terms of the
[GNU Affero General Public License](LICENSE), version 3 or (at your option) any later
version. It comes with no warranty.

Copyright (C) 2026 Joe Caridi

OpenMarkup PDF uses [PyMuPDF and MuPDF](https://mupdf.com) (AGPL) for PDF work and
[Qt for Python](https://doc.qt.io/qtforpython-6/) (LGPL) for its interface. The full list of
bundled components and their licenses is in
[licenses/THIRD_PARTY_NOTICES.txt](licenses/THIRD_PARTY_NOTICES.txt), and in the app under
Help > Licenses and Notices.

## Build from source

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

### Linux (test builds)

A Linux version is in progress. Scanning is not available on Linux yet. On Ubuntu 22.04 or
later, with Python 3.13:

```bash
sudo apt install libegl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
    libxcb-image0 libxcb-render-util0 libxcb-shape0 binutils
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python _packaging/fetch_tessdata.py
QT_QPA_PLATFORM=offscreen pytest -q          # tests
python -m openmarkup                         # run from source
bash _packaging/build_appimage.sh            # app + AppImage in _packaging/output
```

CI builds the AppImage on every push (artifact "OpenMarkupPDF-linux-appimage").

## Reporting problems

Open an [issue](https://github.com/skyjoe66/openmarkup-pdf/issues). Help > Open Log Folder in the
app shows the error log, which helps with crashes.
