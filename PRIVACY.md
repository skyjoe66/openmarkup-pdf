# OpenMarkup PDF Privacy Policy

Effective date: December 15, 2026

OpenMarkup PDF is a free, open source PDF reader and editor for Windows and Linux. OpenMarkup PDF Reader is its companion extension for Google Chrome. This policy explains what the app and the extension do with your information. The short version is that the app does not collect, store on any server, sell, or share any personal data. It has no accounts, no advertising, no analytics, and no telemetry.

## Your documents stay on your computer

OpenMarkup PDF works on files that you open from your own computer. Viewing, annotating, editing, redacting, signing forms, scanning, and text recognition (OCR) all happen on your device. Your documents and their contents are never uploaded anywhere by the app.

When you scan, the app talks to your scanner through the scanning service built into your system: the Windows scanner service on Windows, or SANE on Linux. The scanned pages are kept in a temporary folder on your computer until they become a PDF, and text recognition runs locally using the Tesseract engine included with the app.

## The one network request the app can make

The app connects to the internet in only one situation: when you choose an extra text recognition language in Settings. English and Spanish are included with the app. If you tick another language, the app downloads that language's data file from the Tesseract project's public repository on GitHub, at `raw.githubusercontent.com`. The file is checked against a fixed SHA-256 fingerprint before it is used and is then kept on your computer so it does not need to be downloaded again. As with any web request, GitHub receives your IP address and a standard request header. The request contains no information about you or your documents. GitHub's handling of that request is covered by the [GitHub Privacy Statement](https://docs.github.com/site-policy/privacy-policies/github-general-privacy-statement).

The Help menu and the About window also have links to the app's source code and to its Chrome extension in the Chrome Web Store. Clicking one opens the page in your web browser; the app itself sends nothing.

## Information kept on your computer

A few things are saved locally so the app works well. None of them leave your device.

Your preferences, such as default zoom, window position, scanner choices, recognition languages, recovery interval, and author name, are stored in your user settings on your computer. The author name defaults to your user name on the computer and is written into comments and annotations you add to a PDF, the same way other PDF editors do. You can change it in Settings.

Recovery copies of documents with unsaved changes are kept in the app's local data folder so your work can be restored after a crash or power loss. They are deleted when you save or close the document.

An error log is kept in the app's local data folder to help diagnose problems. It records error details, which can include the names of files involved, along with the app, Python, and operating system versions. It is never sent automatically. If you choose to share it when reporting a problem, you decide what to send.

Extra text recognition languages you download are stored in the app's local data folder.

When the app is installed from the Microsoft Store, uninstalling it removes these settings and files. On Linux, settings are in `~/.config/OpenMarkupPDF` and the other files in `~/.local/share/OpenMarkupPDF`; deleting the AppImage leaves them in place, and deleting those two folders removes them.

## Microsoft Store and Windows

If you install OpenMarkup PDF from the Microsoft Store, Microsoft handles the download, installation, and updates, and may collect information under its own terms. That data is governed by the [Microsoft Privacy Statement](https://privacy.microsoft.com/privacystatement), not by this policy. The developer of OpenMarkup PDF does not receive personal information about you from Microsoft beyond the aggregate, anonymous reports Microsoft provides to all Store publishers.

## Linux downloads

The Linux version is downloaded from the project's GitHub Releases page. GitHub handles that download under the [GitHub Privacy Statement](https://docs.github.com/site-policy/privacy-policies/github-general-privacy-statement). The Linux version does not update itself and does not contact any server except for the optional language download described above.

## OpenMarkup PDF Reader for Chrome

The Chrome extension shows PDFs that Chrome opens, from web links or from files on your computer. Chrome downloads the PDF the same way it would for its own viewer and hands the file to the extension. The extension reads, displays, searches, and highlights it entirely inside your browser on your device. It does not upload your documents, make network requests of its own, or collect, sell, or share any data. It asks for no browser permissions.

When you save a copy with your highlights, the file is written only where you choose on your computer. The extension remembers your highlight color and whether the side panel is open in the browser's local storage on your device. Links inside a PDF open in a new tab only when you click them.

If you install the extension from the Chrome Web Store, Google handles the download and updates under the [Google Privacy Policy](https://policies.google.com/privacy).

## Children

The app and the extension do not collect personal data from anyone, including children under 13.

## Changes to this policy

If the app's handling of data changes, this policy will be updated and the effective date above will change. The full history of this file is public in the project's repository.

## Contact

Questions about this policy, the app, or the extension can be raised on the project's issue tracker at <https://github.com/skyjoe66/openmarkup-pdf/issues>.
