"""PeeDeeF printer: helper that picks up printed jobs, and the app side that opens them."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from conftest import make_pdf
from pytestqt.qtbot import QtBot

from peedeef import printmon
from peedeef.ui import single_instance as si


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ("Microsoft Word - Report.docx", "Report"),
        ("Quarterly plan.docx", "Quarterly plan"),
        ("notes.txt - Notepad", "notes"),
        ("Budget 2027.xlsx", "Budget 2027"),
        ("Order #12: shipping/billing", "Order #12 shipping billing"),
        ("  ", printmon.DEFAULT_JOB_NAME),
        (None, printmon.DEFAULT_JOB_NAME),
        ("...", printmon.DEFAULT_JOB_NAME),
        ("x" * 200, "x" * printmon.MAX_NAME_LENGTH),
    ],
)
def test_clean_job_name(document: str | None, expected: str) -> None:
    assert printmon.clean_job_name(document) == expected


def test_unique_path(tmp_path: Path) -> None:
    assert printmon.unique_path(tmp_path, "Report") == tmp_path / "Report.pdf"
    (tmp_path / "Report.pdf").write_bytes(b"x")
    (tmp_path / "Report (2).pdf").write_bytes(b"x")
    assert printmon.unique_path(tmp_path, "Report") == tmp_path / "Report (3).pdf"


def test_is_complete_pdf(tmp_path: Path) -> None:
    whole = make_pdf(tmp_path / "whole.pdf")
    assert printmon.is_complete_pdf(whole)
    data = whole.read_bytes()
    half = tmp_path / "half.pdf"
    half.write_bytes(data[: len(data) // 2])
    assert not printmon.is_complete_pdf(half)
    assert not printmon.is_complete_pdf(tmp_path / "missing.pdf")
    other = tmp_path / "other.pdf"
    other.write_bytes(b"not a pdf at all, but long enough %%EOF")
    assert not printmon.is_complete_pdf(other)


def test_paths_follow_local_app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert printmon.port_file() == tmp_path / "PeeDeeF" / "PeeDeeF" / "print" / "PeeDeeF-print.pdf"


def test_job_names_oldest_first() -> None:
    names = printmon.JobNames()
    assert names.peek() is None
    names.record(7, "Second.docx")
    names.record(5, "First.docx")
    names.record(5, "First.docx")
    assert names.peek() == "First.docx"
    assert names.next_name() == "First.docx"
    names.record(5, "First.docx")  # still in the queue for a moment: not reused
    assert names.next_name() == "Second.docx"
    assert names.next_name() is None


def _monitor(tmp_path: Path) -> tuple[printmon.Monitor, list[Path], list[float]]:
    launched: list[Path] = []
    now = [0.0]
    monitor = printmon.Monitor(tmp_path, launch=launched.append, clock=lambda: now[0])
    monitor.prepare()
    return monitor, launched, now


def test_monitor_hands_finished_job_to_app(tmp_path: Path) -> None:
    monitor, launched, _now = _monitor(tmp_path)
    assert monitor.check() is None
    monitor.names.record(3, "Microsoft Word - Report.docx")
    make_pdf(monitor.port)
    taken = monitor.check()
    assert taken == monitor.jobs_dir / "Report.pdf"
    assert launched == [taken]
    assert not monitor.port.exists()
    assert printmon.is_complete_pdf(taken)
    # Next job, no name seen in the queue.
    make_pdf(monitor.port)
    assert monitor.check() == monitor.jobs_dir / f"{printmon.DEFAULT_JOB_NAME}.pdf"


def test_monitor_waits_for_unfinished_job(tmp_path: Path) -> None:
    monitor, launched, now = _monitor(tmp_path)
    monitor.port.write_bytes(b"%PDF-1.7\n partial content still being written")
    assert monitor.check() is None
    now[0] = printmon.INCOMPLETE_GRACE_SECONDS / 2
    assert monitor.check() is None
    assert launched == []
    # Never finished: passed on after the grace period so it is not stuck.
    now[0] = printmon.INCOMPLETE_GRACE_SECONDS + 1
    assert monitor.check() is not None
    assert len(launched) == 1


def test_monitor_ignores_empty_port_file(tmp_path: Path) -> None:
    monitor, launched, now = _monitor(tmp_path)
    monitor.port.write_bytes(b"")
    now[0] = 1000.0
    assert monitor.check() is None
    now[0] = 2000.0
    assert monitor.check() is None
    assert launched == []


def test_remove_stale_jobs(tmp_path: Path) -> None:
    old = tmp_path / "old.pdf"
    new = tmp_path / "new.pdf"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    week_ago = time.time() - (printmon.STALE_JOB_DAYS + 1) * 86400
    os.utime(old, (week_ago, week_ago))
    assert printmon.remove_stale_jobs(tmp_path) == 1
    assert not old.exists()
    assert new.exists()


def test_app_command_in_development() -> None:
    command = printmon.app_command(Path("job.pdf"))
    assert command[-3:] == ["peedeef", "--printed", "job.pdf"]


def test_helper_does_not_load_qt_or_mupdf() -> None:
    import subprocess
    import sys

    code = (
        "import sys, peedeef.printmon; "
        "bad = [m for m in ('PySide6', 'pymupdf', 'fitz') if m in sys.modules]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


# ----- app side ----------------------------------------------------------------------------


def test_split_printed_arguments() -> None:
    assert si.split_printed(["a.pdf", "--printed", "p.pdf", "q.pdf"]) == (
        ["a.pdf"],
        ["p.pdf", "q.pdf"],
    )
    assert si.split_printed(["a.pdf", "--unknown"]) == (["a.pdf"], [])


def test_hand_off_message_carries_printed_files() -> None:
    data = si.encode_request(["a.pdf"], ["p.pdf"])
    assert si.decode_message(data.strip()) == (["a.pdf"], ["p.pdf"])
    assert si.decode_request(data.strip()) == ["a.pdf"]
    assert si.decode_message(si.encode_request(["a.pdf"]).strip()) == (["a.pdf"], [])
    assert si.decode_message(b'{"printed": "x"}') == ([], [])


def test_printed_file_opens_as_unsaved_document(
    qtbot: QtBot, window_factory, tmp_path: Path
) -> None:
    w = window_factory()
    printed = make_pdf(tmp_path / "Report (2).pdf")
    assert w.open_printed_files([str(printed)]) == 1
    tab = w.current_tab
    assert tab is not None
    assert tab.session.document.path is None
    assert tab.session.file_label == "Report"
    assert tab.session.editor.dirty
    assert not printed.exists()


def test_unreadable_printed_file_is_kept(qtbot: QtBot, window_factory, tmp_path: Path) -> None:
    w = window_factory()
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    assert w.open_printed_files([str(bad), str(tmp_path / "missing.pdf")]) == 0
    assert w.tabs.count() == 0
    assert bad.exists()
