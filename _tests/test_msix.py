"""Microsoft Store package: manifest and logo generation (packing runs in CI)."""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from PySide6.QtGui import QImage

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_packaging"))
import make_msix  # noqa: E402

sys.path.pop(0)

NS = {"m": "http://schemas.microsoft.com/appx/manifest/foundation/windows10"}


def test_store_version_ends_in_zero() -> None:
    assert make_msix.store_version("0.7.2") == "0.7.2.0"
    assert make_msix.store_version("1.0") == "1.0.0.0"


def test_manifest_uses_partner_center_identity() -> None:
    env = {
        "MSIX_IDENTITY_NAME": "12345JoeCaridi.OpenMarkupPDF",
        "MSIX_PUBLISHER": 'CN="ABCD-1234"',
        "MSIX_PUBLISHER_DISPLAY_NAME": "Joe Caridi",
    }
    root = ET.fromstring(make_msix.manifest("0.7.2", env))
    ident = root.find("m:Identity", NS)
    assert ident is not None
    assert ident.get("Name") == "12345JoeCaridi.OpenMarkupPDF"
    assert ident.get("Publisher") == 'CN="ABCD-1234"'
    assert ident.get("Version") == "0.7.2.0"
    assert "runFullTrust" in make_msix.manifest("0.7.2", env)
    assert ".pdf" in make_msix.manifest("0.7.2", env)


def test_manifest_placeholder_identity() -> None:
    root = ET.fromstring(make_msix.manifest("0.7.2", {}))
    ident = root.find("m:Identity", NS)
    assert ident is not None and ident.get("Name") == "OpenMarkupPDF.Test"


def test_assets_have_required_sizes(qapp, tmp_path: Path) -> None:  # noqa: ANN001
    make_msix.write_assets(tmp_path)
    for name, (w, h) in make_msix.ASSETS.items():
        img = QImage(str(tmp_path / name))
        assert (img.width(), img.height()) == (w, h), name


def test_visible_path_maps_local_app_data_into_the_package(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    from openmarkup.core.package_info import visible_path

    local = tmp_path / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    logs = local / "OpenMarkupPDF" / "OpenMarkupPDF" / "logs"
    assert visible_path(logs, family="") == logs
    redirected = (
        local
        / "Packages"
        / "Fam_123"
        / "LocalCache"
        / "Local"
        / "OpenMarkupPDF"
        / "OpenMarkupPDF"
        / "logs"
    )
    redirected.mkdir(parents=True)
    assert visible_path(logs, family="Fam_123") == redirected
    other = tmp_path / "elsewhere"
    assert visible_path(other, family="Fam_123") == other


def test_not_packaged_in_tests() -> None:
    from openmarkup.core.package_info import is_packaged

    assert is_packaged() is False
