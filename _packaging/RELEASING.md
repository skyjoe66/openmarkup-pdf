# Releasing OpenMarkup PDF

OpenMarkup PDF ships in three forms from one tag: the Windows app through the Microsoft
Store, the Linux app as an AppImage on GitHub Releases, and the Chrome extension
(OpenMarkup PDF Reader) through the Chrome Web Store, with its zip also on the release.

The Windows app is distributed through the Microsoft Store as an MSIX package. The Store signs
the package after certification, so users get no SmartScreen warning and there is no
certificate to buy. The Inno Setup installer that CI builds is for testing builds only;
it is unsigned and is not published.

## License obligations, in short

OpenMarkup PDF is AGPL-3.0-or-later because it uses PyMuPDF/MuPDF (AGPL). For every version in
the Store:

- the source code of that exact version must be available. The Release workflow drafts a
  GitHub Release for each tag; GitHub attaches the tag's source archive. Publish it when
  the Store version goes live, and keep the repository public;
- LICENSE and the third-party notices ship inside the package.
  `_packaging/bundle_notices.py` runs inside the PyInstaller spec, copies the texts into
  `_internal/openmarkup/licenses`, writes `BUNDLED_COMPONENTS.txt`, and **fails the build
  if a bundled package is not covered in `licenses/THIRD_PARTY_NOTICES.txt`**. When adding
  a runtime dependency, add it to the notices and to `COVERED` in that script, or exclude
  it in `openmarkup.spec`;
- Qt stays as separate, replaceable DLLs (LGPL). The one-folder build does this, and CI
  checks it. Do not switch to a one-file build.

## One-time Store setup (Joe)

1. Create a free **Individual** developer account, starting at
   <https://storedeveloper.microsoft.com> (other entry points can show the old paid flow).
   Verification uses a government ID and a selfie taken on your phone.
2. In Partner Center: Apps and games > New product > MSIX or PWA app, and reserve the
   name **OpenMarkup PDF**.
3. Open the app > Product management > Product identity. Copy three values into
   GitHub > skyjoe66/openmarkup-pdf > Settings > Secrets and variables > Actions > Variables:
   - `MSIX_IDENTITY_NAME` = Package/Identity/Name
   - `MSIX_PUBLISHER` = Package/Identity/Publisher (starts with `CN=`)
   - `MSIX_PUBLISHER_DISPLAY_NAME` = Package/Properties/PublisherDisplayName
4. Make the repository public (Settings > General > Danger Zone > Change visibility).

## Each release

1. Bump `__version__` in `openmarkup/__init__.py` on `dev`, get CI green, merge `dev` into `main`.
2. Tag the merge commit on `main` and push the tag, e.g. `v1.0.0` (the first Store release). (Or on GitHub:
   Releases > Draft a new release > choose a new tag on `main`.)
3. The Release workflow checks the tag, runs the tests, builds the MSIX with your Store
   identity, builds the Linux AppImage and the Chrome extension zip, and drafts the GitHub
   Release with the AppImage, the extension zip and the Linux library sources attached.
4. When all of that succeeds, its last job (**Submit to the Microsoft Store**, workflow
   `store-upload.yml`) uploads the MSIX with the Microsoft Store Developer CLI and submits
   it for certification. The listing, pricing and age ratings carry over from the last
   published submission. Certification usually takes a few business days; Partner Center
   emails you the result. Notes:
   - If you have a submission in progress in Partner Center (for example a listing edit),
     the upload deletes that draft and starts a new one. Finish or submit listing edits
     before you push a tag.
   - To send the MSIX of an earlier Release run: Actions > Store upload > Run workflow,
     and enter that run's ID (the number at the end of the run's page address).
   - To check the Store credentials without changing anything: Actions > Store CLI check >
     Run workflow.
   - Credentials are the repository secrets `PARTNER_CENTER_TENANT_ID`,
     `PARTNER_CENTER_SELLER_ID`, `PARTNER_CENTER_CLIENT_ID` and
     `PARTNER_CENTER_CLIENT_SECRET`, from the Entra app "openmarkup-store-cli" (its client
     secret expires 2028-12-14; make a new one and update the secret before then).
   - To upload by hand instead: download the **OpenMarkupPDF-store-package** artifact from
     the run page, then Partner Center > the app > Update > Packages, and Submit. For a
     brand-new listing you also fill in pricing (Free), properties (Productivity, no
     personal data), age ratings, the listing with the source link
     <https://github.com/skyjoe66/openmarkup-pdf>, and the `runFullTrust` reason
     ("OpenMarkup PDF is a classic Windows desktop application packaged as MSIX; it opens,
     edits and saves PDF files the user chooses.").
5. Publish the draft GitHub Release (Releases > the draft > Edit > Publish release). That
   makes the Linux AppImage available. If the release also goes to the Microsoft Store,
   publish it once the Store version is live.
6. Chrome extension: if `chrome-extension/package.json` has a new version, upload the
   zip from the release in the Chrome Web Store dashboard (steps in
   `chrome-extension/_store/listing.md`). Listing: <https://chromewebstore.google.com/detail/openmarkup-pdf-reader/cmjnhgjjdiaofhenaklhhcbhomkghmpc>.

The release notes link to the Microsoft Store listing; set the `STORE_URL` repository
variable to change that link.

## What changes inside the Store version

- Files the app writes under `%LOCALAPPDATA%` (autosave recovery copies and logs) are
  redirected by Windows into the package's own folder; Help > Open Log Folder opens the
  redirected folder.
- Default apps: the Store registers OpenMarkup PDF for `.pdf`; File > Settings opens the
  package's own Default apps page.
- Uninstalling from Windows Settings removes everything the package added.
- The OpenMarkup PDF printer is not part of the Store version: adding a printer needs
  administrator rights, which an MSIX install cannot ask for.
