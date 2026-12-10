"""Hardening pass: single window, crash log, preferences, settings and icon."""

from __future__ import annotations

import json
import socket
import struct
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import pytest
from conftest import make_pdf
from pytestqt.qtbot import QtBot

from openmarkup.core import crashlog
from openmarkup.core.preferences import (
    FIT_WIDTH_CAP,
    OpenZoom,
    Preferences,
    open_zoom_level,
)
from openmarkup.ui import single_instance as si

ROOT = Path(__file__).resolve().parent.parent
RESOURCES = ROOT / "openmarkup" / "resources"


# ----- preferences -------------------------------------------------------------------------


def test_preferences_defaults_and_round_trip(settings) -> None:
    prefs = Preferences.load(settings, "joe")
    assert prefs == Preferences(author="joe")
    prefs.author = "Joe C"
    prefs.open_zoom = OpenZoom.FIT_PAGE
    prefs.autosave_minutes = 5
    prefs.highlight_fields = False
    prefs.restore_window = False
    prefs.save(settings)
    assert Preferences.load(settings, "someone else") == prefs


def test_preferences_ignore_bad_values(settings) -> None:
    settings.setValue("open_zoom", "huge")
    settings.setValue("autosave_minutes", "7")
    settings.setValue("author", "   ")
    prefs = Preferences.load(settings, "joe")
    assert prefs.open_zoom is OpenZoom.FIT_WIDTH_CAPPED
    assert prefs.autosave_minutes == 1
    assert prefs.author == "joe"


def test_open_zoom_level() -> None:
    assert open_zoom_level(OpenZoom.FIT_WIDTH_CAPPED, 3.0, 0.8, 0.1, 8) == FIT_WIDTH_CAP
    assert open_zoom_level(OpenZoom.FIT_WIDTH_CAPPED, 1.2, 0.8, 0.1, 8) == 1.2
    assert open_zoom_level(OpenZoom.FIT_WIDTH, 3.0, 0.8, 0.1, 8) == 3.0
    assert open_zoom_level(OpenZoom.FIT_PAGE, 3.0, 0.8, 0.1, 8) == 0.8
    assert open_zoom_level(OpenZoom.ACTUAL_SIZE, 3.0, 0.8, 0.1, 8) == 1.0
    assert open_zoom_level(OpenZoom.FIT_WIDTH, 20.0, 0.8, 0.1, 8) == 8


# ----- crash log ---------------------------------------------------------------------------


def test_crash_log_records_unhandled_exception(tmp_path: Path) -> None:
    log = crashlog.install(tmp_path / "logs", "9.9.9")
    seen: list[str] = []
    log.set_error_callback(seen.append)
    try:
        try:
            raise ValueError("bad page")
        except ValueError:
            sys.excepthook(*sys.exc_info())  # type: ignore[arg-type]
    finally:
        log.shutdown()
    text = log.log_path.read_text(encoding="utf-8")
    assert "OpenMarkup PDF 9.9.9 starting" in text
    assert "ValueError: bad page" in text
    assert "Traceback" in text
    assert seen == ["ValueError: bad page"]
    assert sys.excepthook is not log.handle_exception


def test_crash_log_records_thread_exception(tmp_path: Path) -> None:
    log = crashlog.install(tmp_path / "logs", "9.9.9")
    try:

        def boom() -> None:
            raise RuntimeError("worker failed")

        worker = threading.Thread(target=boom, name="render-worker")
        worker.start()
        worker.join()
    finally:
        log.shutdown()
    text = log.log_path.read_text(encoding="utf-8")
    assert "render-worker" in text
    assert "RuntimeError: worker failed" in text


def test_crash_log_reports_native_crash_from_last_run(tmp_path: Path) -> None:
    folder = tmp_path / "logs"
    folder.mkdir()
    (folder / crashlog.NATIVE_NAME).write_text("Fatal Python error: Segmentation fault\n")
    log = crashlog.install(folder, "9.9.9")
    log.shutdown()
    assert log.previous_native_crash is not None
    assert "Segmentation fault" in log.previous_native_crash
    assert "previous run crashed" in log.log_path.read_text(encoding="utf-8")
    # A clean exit leaves the native file empty, so the next start reports nothing.
    again = crashlog.install(folder, "9.9.9")
    again.shutdown()
    assert again.previous_native_crash is None


def test_error_callback_failure_is_contained(tmp_path: Path) -> None:
    log = crashlog.install(tmp_path / "logs", "9.9.9")

    def broken(_summary: str) -> None:
        raise OSError("no display")

    log.set_error_callback(broken)
    try:
        log.handle_exception(KeyError, KeyError("x"), None)
    finally:
        log.shutdown()
    assert "Error callback failed" in log.log_path.read_text(encoding="utf-8")


# ----- single window -----------------------------------------------------------------------


def test_request_encoding_round_trip() -> None:
    paths = [r"C:\Users\Joe\My Files\tax form.pdf", "/tmp/ü.pdf"]
    data = si.encode_request(paths)
    assert data.endswith(b"\n")
    assert si.decode_request(data.strip()) == paths
    assert si.decode_request(b"not json") == []
    assert si.decode_request(b'{"open": "x"}') == []
    assert si.decode_request(b'{"open": ["a", 3]}') == ["a"]


def test_absolute_paths(tmp_path: Path) -> None:
    assert si.absolute_paths(["a.pdf", "", str(tmp_path / "b.pdf")], cwd=tmp_path) == [
        str(tmp_path / "a.pdf"),
        str(tmp_path / "b.pdf"),
    ]


def test_server_name_is_per_user() -> None:
    assert si.server_name("OpenMarkupPDF", "joe") != si.server_name("OpenMarkupPDF", "ann")
    assert si.server_name("OpenMarkupPDF", "joe smith") == si.server_name(
        "OpenMarkupPDF", "joe smith"
    )
    assert " " not in si.server_name("OpenMarkupPDF", "joe smith")


def _unique_app() -> str:
    return f"OpenMarkupPDFTest{uuid.uuid4().hex[:8]}"


def test_second_launch_hands_files_to_first(qtbot: QtBot, tmp_path: Path) -> None:
    app_name = _unique_app()
    first = si.SingleInstance(app_name, tmp_path)
    assert first.acquire()
    assert first.server is not None
    assert not si.SingleInstance(app_name, tmp_path).acquire()

    # The later launch is a separate process, as it is when Explorer starts one.
    # (A thread would not do: PySide keeps the GIL during blocking socket waits.)
    files = [str(tmp_path / "a.pdf"), str(tmp_path / "b ü.pdf")]
    script = (
        "import sys, json\n"
        "from PySide6.QtCore import QCoreApplication\n"
        "from openmarkup.ui import single_instance as si\n"
        "app = QCoreApplication([])\n"
        "inst = si.SingleInstance(sys.argv[1], __import__('pathlib').Path(sys.argv[2]))\n"
        "assert not inst.acquire()\n"
        "sys.exit(0 if inst.hand_off(json.loads(sys.argv[3])) else 3)\n"
    )
    with qtbot.waitSignal(first.server.files_requested, timeout=10000) as blocker:
        proc = subprocess.Popen(
            [sys.executable, "-c", script, app_name, str(tmp_path), json.dumps(files)],
            cwd=ROOT,
        )
    qtbot.waitUntil(lambda: proc.poll() is not None, timeout=10000)
    assert blocker.args == [files]
    assert proc.returncode == 0
    first.release()

    # Once the first copy has gone, the next launch becomes the primary.
    third = si.SingleInstance(app_name, tmp_path)
    assert third.acquire()
    third.release()


def test_hand_off_gives_up_without_a_server(tmp_path: Path) -> None:
    assert not si.send_to_running(_unique_app(), ["x.pdf"], wait_ms=300)


@pytest.mark.skipif(sys.platform == "win32", reason="writes a Unix-style lock file by hand")
def test_lock_left_by_a_crashed_copy_is_taken_over(tmp_path: Path) -> None:
    app_name = _unique_app()
    name = si.server_name(app_name)
    # QLockFile format: pid, app name, host name. PID 2**22 + 1 is above Linux's limit.
    (tmp_path / f"{name}.lock").write_text(f"{2**22 + 1}\npython\n{socket.gethostname()}\n")
    instance = si.SingleInstance(app_name, tmp_path)
    assert instance.acquire()
    instance.release()


# ----- main window -------------------------------------------------------------------------


def test_open_files_from_another_launch(qtbot: QtBot, window_factory, tmp_path: Path) -> None:
    w = window_factory()
    a = make_pdf(tmp_path / "a.pdf")
    b = make_pdf(tmp_path / "b.pdf")
    assert w.open_files([str(a), str(b), str(a)]) == 3  # the repeat switches to a's tab
    assert w.tabs.count() == 2
    assert w.current_tab is not None
    assert w.current_tab.session.document.path == a


def test_open_files_waits_for_open_dialog(qtbot: QtBot, window_factory, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QDialog

    w = window_factory()
    a = make_pdf(tmp_path / "a.pdf")
    dialog = QDialog(w)
    dialog.setModal(True)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.isVisible())
    try:
        assert w.open_files([str(a)]) == 0
        assert w.tabs.count() == 0
    finally:
        dialog.close()
    qtbot.waitUntil(lambda: w.tabs.count() == 1, timeout=3000)


def test_settings_apply_to_window(qtbot: QtBot, window_factory, settings, sample_pdf) -> None:
    w = window_factory()
    w.open_path(sample_pdf, interactive=False)
    prefs = Preferences(
        author="Reviewer",
        open_zoom=OpenZoom.ACTUAL_SIZE,
        autosave_minutes=0,
        highlight_fields=False,
    )
    w.apply_preferences(prefs)
    assert w.author == "Reviewer"
    assert w.current_tab is not None
    assert w.current_tab.session.editor.author == "Reviewer"
    assert not w._autosave_timer.isActive()
    assert not w.act_highlight_fields.isChecked()
    assert Preferences.load(settings, "x") == prefs

    w.apply_preferences(Preferences(author="", autosave_minutes=5))
    assert w.author  # blank falls back to the Windows user name
    assert w._autosave_timer.interval() == 5 * 60_000


def test_open_zoom_preference_used_on_open(
    qtbot: QtBot, window_factory, settings, sample_pdf
) -> None:
    Preferences(author="x", open_zoom=OpenZoom.ACTUAL_SIZE).save(settings)
    w = window_factory()
    w.open_path(sample_pdf, interactive=False)
    assert w.current_tab is not None
    assert w.current_tab.session.zoom == 1.0


def test_fit_page(qtbot: QtBot, window_factory, sample_pdf) -> None:
    w = window_factory()
    w.open_path(sample_pdf, interactive=False)
    w.fit_page()
    tab = w.current_tab
    assert tab is not None
    viewport = tab.page_view.viewport()
    assert 792 * tab.session.zoom <= viewport.height()
    assert 612 * tab.session.zoom <= viewport.width()


def test_settings_dialog_returns_edits(qtbot: QtBot) -> None:
    from openmarkup.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(Preferences(author="joe"), lambda: None)
    qtbot.addWidget(dialog)
    dialog.author.setText("  Ann  ")
    dialog.open_zoom.setCurrentIndex(dialog.open_zoom.findData(OpenZoom.FIT_PAGE.value))
    dialog.autosave.setCurrentIndex(dialog.autosave.findData(10))
    dialog.highlight_fields.setChecked(False)
    assert dialog.preferences() == Preferences(
        author="Ann", open_zoom=OpenZoom.FIT_PAGE, autosave_minutes=10, highlight_fields=False
    )


def test_error_report_does_not_stack(qtbot: QtBot, window_factory) -> None:
    w = window_factory()
    w._error_showing = True
    w.report_error("KeyError: 'x'")  # returns at once instead of opening a second dialog
    assert "KeyError" in w.statusBar().currentMessage()


def test_window_geometry_restored(qtbot: QtBot, window_factory) -> None:
    w = window_factory()
    w.resize(700, 520)  # may be clamped by the window's minimum size or the screen
    saved_width = w.width()
    w.close()
    again = window_factory()  # the test factory resizes; restore again to check
    again._restore_geometry()
    assert again.width() == saved_width


# ----- icon --------------------------------------------------------------------------------


def test_icon_files_have_every_size() -> None:
    data = (RESOURCES / "openmarkup.ico").read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    assert (reserved, kind) == (0, 1)
    sizes = set()
    for i in range(count):
        width, _h, _c, _r, _planes, bpp, length, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + 16 * i
        )
        sizes.add(width or 256)
        assert bpp == 32
        assert data[offset : offset + 8] == b"\x89PNG\r\n\x1a\n"
        assert offset + length <= len(data)
    assert {16, 24, 32, 48, 256} <= sizes
    assert (RESOURCES / "openmarkup.png").read_bytes()[:4] == b"\x89PNG"
