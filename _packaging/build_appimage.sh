#!/usr/bin/env bash
# Build OpenMarkup PDF for Linux: one-folder app with PyInstaller, then an AppImage.
# Run from the repo root in an activated venv with requirements-dev.txt installed:
#   bash _packaging/build_appimage.sh            app + AppImage
#   bash _packaging/build_appimage.sh appimage   AppImage only (expects the app output)
# Needs readelf (binutils) and, unless APPIMAGETOOL points at a copy, network access
# to download appimagetool. Writes _packaging/output/OpenMarkupPDF-<version>-x86_64.AppImage.
set -euo pipefail

STAGE="${1:-all}"
APP_ID="io.github.skyjoe66.OpenMarkupPDF"
OUT="_packaging/output"
VERSION="$(python -c 'import openmarkup; print(openmarkup.__version__)')"

if [[ "$STAGE" == "all" || "$STAGE" == "app" ]]; then
    echo "Building OpenMarkup PDF $VERSION (app)"
    pyinstaller --noconfirm --clean \
        --distpath "$OUT/dist" --workpath "$OUT/build" \
        _packaging/openmarkup.spec
fi
[[ "$STAGE" == "app" ]] && exit 0

APPDIR="$OUT/AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib" \
    "$APPDIR/usr/share/applications" \
    "$APPDIR/usr/share/metainfo" \
    "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -a "$OUT/dist/OpenMarkupPDF" "$APPDIR/usr/lib/OpenMarkupPDF"

cp "_packaging/linux/$APP_ID.desktop" "$APPDIR/usr/share/applications/"
cp "_packaging/linux/$APP_ID.desktop" "$APPDIR/"
cp "_packaging/linux/$APP_ID.metainfo.xml" "$APPDIR/usr/share/metainfo/"
cp openmarkup/resources/openmarkup.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/$APP_ID.png"
cp openmarkup/resources/openmarkup.png "$APPDIR/$APP_ID.png"
ln -s "$APP_ID.png" "$APPDIR/.DirIcon"

cat > "$APPDIR/AppRun" <<'APPRUN'
#!/bin/sh
# Start OpenMarkup PDF from inside the mounted AppImage.
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/OpenMarkupPDF/OpenMarkupPDF" "$@"
APPRUN
chmod +x "$APPDIR/AppRun"

TOOL="${APPIMAGETOOL:-}"
if [[ -z "$TOOL" ]]; then
    TOOL="$OUT/appimagetool-x86_64.AppImage"
    if [[ ! -x "$TOOL" ]]; then
        curl -fsSL -o "$TOOL" \
            https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
        chmod +x "$TOOL"
    fi
fi
echo "appimagetool sha256: $(sha256sum "$TOOL" | cut -d' ' -f1)"

TARGET="$OUT/OpenMarkupPDF-$VERSION-x86_64.AppImage"
# --appimage-extract-and-run: works on machines without FUSE, such as CI runners.
ARCH=x86_64 "$TOOL" --appimage-extract-and-run --no-appstream "$APPDIR" "$TARGET"
echo "AppImage: $TARGET"
