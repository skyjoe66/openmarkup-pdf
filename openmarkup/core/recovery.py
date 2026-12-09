"""Autosave copies of documents with unsaved changes, for crash recovery."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class RecoveryEntry:
    """One recoverable document."""

    key: str
    pdf_path: Path
    original: str  # original file path, or a display name for unsaved documents
    saved_at: float


class RecoveryStore:
    """Keeps one recovery PDF plus a small JSON record per open document."""

    def __init__(self, folder: Path) -> None:
        """Use ``folder`` (created if needed) for recovery files."""
        self.folder = folder

    @staticmethod
    def key_for(original: str) -> str:
        """Stable file-name-safe key for a document."""
        return hashlib.sha1(original.encode("utf-8")).hexdigest()[:16]

    def save(self, original: str, data: bytes) -> RecoveryEntry:
        """Write (or overwrite) the recovery copy for ``original``."""
        self.folder.mkdir(parents=True, exist_ok=True)
        key = self.key_for(original)
        pdf = self.folder / f"{key}.pdf"
        tmp = pdf.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(pdf)  # atomic, so a crash mid-write never leaves a half file
        entry = RecoveryEntry(key, pdf, original, time.time())
        (self.folder / f"{key}.json").write_text(
            json.dumps({"original": original, "saved_at": entry.saved_at}), encoding="utf-8"
        )
        return entry

    def remove(self, original: str) -> None:
        """Delete the recovery copy for ``original``, if any."""
        key = self.key_for(original)
        for suffix in (".pdf", ".json", ".tmp"):
            (self.folder / f"{key}{suffix}").unlink(missing_ok=True)

    def entries(self) -> list[RecoveryEntry]:
        """All recoverable documents, newest first. Skips damaged records."""
        if not self.folder.is_dir():
            return []
        found: list[RecoveryEntry] = []
        for meta in self.folder.glob("*.json"):
            pdf = meta.with_suffix(".pdf")
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
                found.append(
                    RecoveryEntry(meta.stem, pdf, str(data["original"]), float(data["saved_at"]))
                )
            except (OSError, ValueError, KeyError):
                continue
            if not pdf.is_file():
                found.pop()
        return sorted(found, key=lambda e: e.saved_at, reverse=True)

    def discard(self, entry: RecoveryEntry) -> None:
        """Delete one recovery entry."""
        for suffix in (".pdf", ".json", ".tmp"):
            (self.folder / f"{entry.key}{suffix}").unlink(missing_ok=True)
