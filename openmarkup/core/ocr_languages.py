"""Language data for text recognition: what ships, what can be downloaded, where it lives.

English and Spanish ship inside the app. The others come from the official
Tesseract "fast" data at a fixed release, and each download is checked
against the SHA-256 hash recorded here, so a changed or damaged file is
refused. The files are data (Apache License 2.0), not code.
"""

from __future__ import annotations

import hashlib
import shutil
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# Fixed release of https://github.com/tesseract-ocr/tessdata_fast
TESSDATA_RELEASE = "4.1.0"
TESSDATA_URL = (
    "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/"
    f"{TESSDATA_RELEASE}/{{code}}.traineddata"
)
SUFFIX = ".traineddata"
CHUNK = 64 * 1024
DOWNLOAD_TIMEOUT = 60  # seconds without data before a download gives up


@dataclass(frozen=True, slots=True)
class Language:
    """One recognition language.

    Attributes:
        code: Tesseract's code, also the file name (``eng`` -> ``eng.traineddata``).
        name: Name shown to people.
        size: File size in bytes.
        sha256: Expected SHA-256 of the file.
        bundled: True if the file ships inside the app.

    """

    code: str
    name: str
    size: int
    sha256: str
    bundled: bool = False


# Sizes and hashes measured from the 4.1.0 release on 2026-12-10.
LANGUAGES: tuple[Language, ...] = (
    Language(
        "eng",
        "English",
        4113088,
        "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
        True,
    ),
    Language(
        "spa",
        "Spanish",
        2294433,
        "6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464",
        True,
    ),
    Language(
        "ara", "Arabic", 1432056, "e3206d3dc87fd50c24a0fb9f01838615911d25168f4e64415244b67d2bb3e729"
    ),
    Language(
        "bul",
        "Bulgarian",
        1675212,
        "aebc9b0fcc8cfaf8a9f38a02bb7b85052bd850744696a2c11cf0081820e5b21e",
    ),
    Language(
        "chi_sim",
        "Chinese (Simplified)",
        2469156,
        "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730",
    ),
    Language(
        "chi_tra",
        "Chinese (Traditional)",
        2366642,
        "529c5b5797d64b126065cd55f2bb4c7fd7b15790798091b1ff259941a829330b",
    ),
    Language(
        "ces", "Czech", 3795684, "934bcaf97ef3348413263331131c9fa7f55f30db333c711929c124fb635f7e1b"
    ),
    Language(
        "dan", "Danish", 2580059, "acb1fd074487a31d1294fcdfd7d7c673467ffd8aeacb2ccd61ebcbf04eb4e2fa"
    ),
    Language(
        "nld", "Dutch", 6050296, "ced0e5e046a84c908a6aa7accbef9a232c4a5d9a8276691b81c6ee64d02963f6"
    ),
    Language(
        "fin",
        "Finnish",
        7865732,
        "61a04cd62b507c3d9ae0e1cda399e6715ebf49dea9df47897c8acdcd3bd3e13c",
    ),
    Language(
        "fra", "French", 1130365, "ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca"
    ),
    Language(
        "deu", "German", 1525436, "19d219bbb6672c869d20a9636c6816a81eb9a71796cb93ebe0cb1530e2cdb22d"
    ),
    Language(
        "ell", "Greek", 1419514, "4fba8a0b461038d51f1c20d043d4f2ac38c4e778f1b90830847f7bd8fa3ba726"
    ),
    Language(
        "heb", "Hebrew", 961404, "11f9e43ab227f786352a50f75c94c2e9906f1baba86d93276da19da7ce0904db"
    ),
    Language(
        "hin", "Hindi", 1122751, "4c73ffc59d497c186b19d1e90f5d721d678ea6b2e277b719bee4e2af12271825"
    ),
    Language(
        "hun",
        "Hungarian",
        5296273,
        "35067e7cfe102dcdc953f9a758fdfaa6296b17a1ee6d874ee780fa306430b9fb",
    ),
    Language(
        "ind",
        "Indonesian",
        1122661,
        "69786901da87ab8766c1ea7fbb10b28f2110c14da3f6c8f2735df131fba95d88",
    ),
    Language(
        "ita",
        "Italian",
        2701314,
        "b8f89e1e785118dac4d51ae042c029a64edb5c3ee42ef73027a6d412748d8827",
    ),
    Language(
        "jpn",
        "Japanese",
        2471260,
        "1f5de9236d2e85f5fdf4b3c500f2d4926f8d9449f28f5394472d9e8d83b91b4d",
    ),
    Language(
        "kor", "Korean", 1677415, "6b85e11d9bbf07863b97b3523b1b112844c43e713df8b66418a081fd1060b3b2"
    ),
    Language(
        "msa", "Malay", 1747801, "e41a3e5febfec50c90371eb1cbb17a48b10cad387900e3420b1f134c1b766cba"
    ),
    Language(
        "nor",
        "Norwegian",
        3610079,
        "0451eb4f8049ae78196806bf878a389a2f40f1386fe038568cf4441226ba6ef2",
    ),
    Language(
        "pol", "Polish", 4765518, "c4476cdbc0e33d898d32345122b7be1cbf85ace15f920f06c7714756e1ef79b2"
    ),
    Language(
        "por",
        "Portuguese",
        1982756,
        "c4932b937207a9514b7514d518b931a99938c02a28a5a5a553f8599ed58b7deb",
    ),
    Language(
        "ron",
        "Romanian",
        2376323,
        "9adfde6b51ba4b97efd10ea37c3070fd3fc2bad7815e81f5c3c198cd96216cc9",
    ),
    Language(
        "rus",
        "Russian",
        3861738,
        "e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225",
    ),
    Language(
        "slk", "Slovak", 4427661, "fbcc400a9c74c6a13d922fcb1211b655d1b165387b675ed75cd2dbd756b974a5"
    ),
    Language(
        "swe",
        "Swedish",
        4167034,
        "f7304988d41f833efebcc2d529df54b1903ecebbc3da1faabd19a0fddd4fe586",
    ),
    Language(
        "tha", "Thai", 1072600, "294227cc2d1292b0acb28d61d4115c88252b96d466ca90b417cf4cf0c67bf07c"
    ),
    Language(
        "tur",
        "Turkish",
        4550554,
        "7393381111e1152420fc4092cb44eef4237580d21b92bf30d7d221aad192c6b7",
    ),
    Language(
        "ukr",
        "Ukrainian",
        3825102,
        "d59e53e2bded32f4445f124b4b00240fcac7e8044c003ab822ccb94f0b3db59b",
    ),
    Language(
        "vie",
        "Vietnamese",
        531275,
        "79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1",
    ),
)

BY_CODE: dict[str, Language] = {lang.code: lang for lang in LANGUAGES}
DEFAULT_LANGUAGES = ("eng",)

# A downloader takes a URL and returns a readable binary stream (tests swap it).
Opener = Callable[[str], object]


class LanguageError(Exception):
    """A language file could not be found, downloaded or checked."""


def bundled_dir() -> Path:
    """Folder holding the language files that ship with the app."""
    return Path(__file__).resolve().parent.parent / "resources" / "tessdata"


def file_matches(path: Path, lang: Language) -> bool:
    """True if ``path`` is the expected file for ``lang`` (size and SHA-256)."""
    try:
        if path.stat().st_size != lang.size:
            return False
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(CHUNK), b""):
                digest.update(chunk)
    except OSError:
        return False
    return digest.hexdigest() == lang.sha256


def installed(user_dir: Path) -> set[str]:
    """Codes of languages ready to use: bundled ones plus checked downloads.

    Downloads are checked by size only here (a full hash check of every file on
    every call would be slow); they were hashed when downloaded.
    """
    ready: set[str] = set()
    for lang in BY_CODE.values():
        for folder in (bundled_dir(), user_dir):
            path = folder / f"{lang.code}{SUFFIX}"
            try:
                if path.stat().st_size == lang.size:
                    ready.add(lang.code)
                    break
            except OSError:
                continue
    return ready


def tessdata_for(codes: list[str], user_dir: Path) -> Path:
    """Return one folder holding every language in ``codes``.

    Tesseract reads all languages of a run from one folder. If they all ship
    with the app, that is the app's folder; otherwise the bundled files are
    copied next to the downloaded ones first.
    """
    if not codes:
        raise LanguageError("Choose at least one recognition language.")
    unknown = [c for c in codes if c not in BY_CODE]
    if unknown:
        raise LanguageError(f"Unknown recognition language: {', '.join(unknown)}")
    bundled = bundled_dir()
    if all((bundled / f"{c}{SUFFIX}").is_file() for c in codes):
        return bundled
    missing = [c for c in codes if c not in installed(user_dir)]
    if missing:
        names = ", ".join(BY_CODE[c].name for c in missing)
        raise LanguageError(f"Download these languages first (Settings > OCR): {names}")
    user_dir.mkdir(parents=True, exist_ok=True)
    for code in codes:
        target = user_dir / f"{code}{SUFFIX}"
        source = bundled / f"{code}{SUFFIX}"
        if not target.is_file() and source.is_file():
            shutil.copyfile(source, target)
    return user_dir


def _open_url(url: str) -> object:
    return urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT)  # noqa: S310 (fixed https URL)


def download(
    code: str,
    folder: Path,
    progress: Callable[[int, int], bool] | None = None,
    opener: Opener | None = None,
) -> Path:
    """Download one language into ``folder`` and check it. Return the file's path.

    ``progress(done, total)`` is called as bytes arrive; returning False cancels.
    A file that fails the check is deleted and ``LanguageError`` raised.
    """
    lang = BY_CODE.get(code)
    if lang is None:
        raise LanguageError(f"Unknown recognition language: {code}")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{code}{SUFFIX}"
    partial = folder / f"{code}{SUFFIX}.part"
    url = TESSDATA_URL.format(code=code)
    done = 0
    try:
        response = (opener or _open_url)(url)
        with partial.open("wb") as out:
            while True:
                chunk = response.read(CHUNK)  # type: ignore[attr-defined]
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if done > lang.size:
                    raise LanguageError(f"The {lang.name} file is larger than expected.")
                if progress is not None and not progress(done, lang.size):
                    raise LanguageError("Download cancelled.")
        close = getattr(response, "close", None)
        if callable(close):
            close()
    except LanguageError:
        partial.unlink(missing_ok=True)
        raise
    except Exception as exc:
        partial.unlink(missing_ok=True)
        raise LanguageError(f"Could not download {lang.name}: {exc}") from exc
    if not file_matches(partial, lang):
        partial.unlink(missing_ok=True)
        raise LanguageError(
            f"The downloaded {lang.name} file did not match its expected checksum, "
            "so it was not installed."
        )
    partial.replace(target)
    return target


def remove(code: str, folder: Path) -> bool:
    """Delete a downloaded language. Bundled languages cannot be removed."""
    lang = BY_CODE.get(code)
    if lang is None or lang.bundled:
        return False
    path = folder / f"{code}{SUFFIX}"
    if path.is_file():
        path.unlink()
        return True
    return False


def language_string(codes: list[str]) -> str:
    """Tesseract's form of a language list: ``eng+spa``."""
    return "+".join(codes)


def parse_codes(value: str) -> list[str]:
    """Read a stored language list (``eng+spa``), dropping unknown codes."""
    codes = [c for c in value.replace(",", "+").split("+") if c in BY_CODE]
    return codes or list(DEFAULT_LANGUAGES)
