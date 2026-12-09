"""One PeeDeeF window per user: later launches hand their files to the running app.

Double-clicking a PDF in Explorer starts a new PeeDeeF process. The first
process takes a lock file and listens on a local socket (a named pipe on
Windows). A later process finds the lock taken, connects to the socket, sends
its file paths, waits for a short reply and exits. The running window opens
the files as tabs and comes to the front.

The lock decides who is primary, not the socket. On Windows several named
pipe servers can share one name, so a failed ``listen`` cannot be relied on to
detect a running copy. ``QLockFile`` also clears a lock left by a crashed
process, because it checks whether the owning process is still alive.

Selecting several PDFs in Explorer and pressing Enter starts one process per
file at almost the same moment. The losers of the lock race keep trying to
connect for a few seconds, which covers the time the winner needs to start
its server.
"""

from __future__ import annotations

import ctypes
import getpass
import hashlib
import json
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QDeadlineTimer, QLockFile, QObject, QThread, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

# Message framing: one JSON object per connection, ended by a newline.
ACK = b"ok\n"
CONNECT_TIMEOUT_MS = 500
IO_TIMEOUT_MS = 3000
# How long a later launch keeps trying to reach a primary that is still starting.
HANDOFF_WAIT_MS = 8000
RETRY_SLEEP_MS = 150
# AllowSetForegroundWindow(ASFW_ANY): let the running window take the foreground.
ASFW_ANY = -1


def server_name(app_name: str, user: str | None = None) -> str:
    """Socket name for one user's running copy.

    The user name is hashed so names with spaces or symbols stay valid pipe
    names, and two users on one PC never reach each other's window.
    """
    who = user if user is not None else getpass.getuser()
    digest = hashlib.sha256(who.encode("utf-8")).hexdigest()[:12]
    return f"{app_name}-{digest}"


def encode_request(paths: list[str], printed: list[str] | None = None) -> bytes:
    """Encode the files to open as one newline-terminated JSON message.

    ``printed`` are files that came from the PeeDeeF printer; they open as new,
    unsaved documents rather than as the file itself.
    """
    message: dict[str, list[str]] = {"open": paths}
    if printed:
        message["printed"] = printed
    return json.dumps(message).encode("utf-8") + b"\n"


def _string_list(message: object, key: str) -> list[str]:
    value = message.get(key) if isinstance(message, dict) else None
    if not isinstance(value, list):
        return []
    return [p for p in value if isinstance(p, str)]


def decode_message(data: bytes) -> tuple[list[str], list[str]]:
    """Return ``(files to open, printed files)``; both empty if malformed."""
    try:
        message = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return [], []
    return _string_list(message, "open"), _string_list(message, "printed")


def decode_request(data: bytes) -> list[str]:
    """Return the file paths to open in a request, or an empty list if malformed."""
    return decode_message(data)[0]


def split_printed(args: list[str]) -> tuple[list[str], list[str]]:
    """Split command-line arguments into ``(files, printed files)``.

    Everything after ``--printed`` is a printed file. Other arguments that
    start with ``--`` are ignored.
    """
    files: list[str] = []
    printed: list[str] = []
    target = files
    for arg in args:
        if arg == "--printed":
            target = printed
        elif arg and not arg.startswith("--"):
            target.append(arg)
    return files, printed


def absolute_paths(args: list[str], cwd: Path | None = None) -> list[str]:
    """Make command-line paths absolute against the launching process's folder.

    The running copy has its own working folder, so a relative path such as
    ``report.pdf`` typed in a terminal must be resolved here, before sending.
    """
    base = cwd if cwd is not None else Path.cwd()
    return [str((base / arg).resolve()) for arg in args if arg]


def allow_foreground() -> None:
    """On Windows, let the running copy bring its window to the front.

    Windows only lets the process that the user just started take the
    foreground. This hands that right on before the files are sent.
    """
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.AllowSetForegroundWindow(ASFW_ANY)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            pass


def send_to_running(
    name: str,
    paths: list[str],
    wait_ms: int = HANDOFF_WAIT_MS,
    printed: list[str] | None = None,
) -> bool:
    """Send ``paths`` (and ``printed``) to the running copy. True once it has confirmed.

    Retries for up to ``wait_ms`` because the running copy may still be
    starting its server.
    """
    deadline = QDeadlineTimer(wait_ms)
    payload = encode_request(paths, printed)
    while True:
        socket = QLocalSocket()
        socket.connectToServer(name)
        if socket.waitForConnected(CONNECT_TIMEOUT_MS):
            socket.write(QByteArray(payload))
            if socket.waitForBytesWritten(IO_TIMEOUT_MS) and _read_ack(socket):
                socket.disconnectFromServer()
                return True
            socket.abort()
        if deadline.hasExpired():
            return False
        QThread.msleep(RETRY_SLEEP_MS)


def _read_ack(socket: QLocalSocket) -> bool:
    received = b""
    while not received.endswith(b"\n"):
        if not socket.waitForReadyRead(IO_TIMEOUT_MS):
            return False
        received += bytes(socket.readAll().data())
    return received == ACK


class InstanceServer(QObject):
    """Listens for later launches and emits the files they ask to open."""

    files_requested = Signal(list)
    # Files from the PeeDeeF printer, opened as new unsaved documents.
    printed_requested = Signal(list)

    def __init__(self, name: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._name = name
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)
        self._buffers: dict[QLocalSocket, bytes] = {}

    def listen(self) -> bool:
        """Start listening. Clears a stale socket file left by a crash (Linux, macOS)."""
        QLocalServer.removeServer(self._name)
        return self._server.listen(self._name)

    def close(self) -> None:
        """Stop listening."""
        self._server.close()

    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            self._buffers[socket] = b""
            socket.readyRead.connect(lambda s=socket: self._on_ready(s))
            socket.disconnected.connect(lambda s=socket: self._drop(s))
            # Data that arrived before readyRead was connected raises no signal.
            if socket.bytesAvailable() > 0:
                self._on_ready(socket)

    def _on_ready(self, socket: QLocalSocket) -> None:
        data = self._buffers.get(socket, b"") + bytes(socket.readAll().data())
        if not data.endswith(b"\n"):
            self._buffers[socket] = data
            return
        self._buffers[socket] = b""
        socket.write(QByteArray(ACK))
        socket.flush()
        files, printed = decode_message(data.strip())
        if files or not printed:
            self.files_requested.emit(files)
        if printed:
            self.printed_requested.emit(printed)

    def _drop(self, socket: QLocalSocket) -> None:
        self._buffers.pop(socket, None)
        socket.deleteLater()


class SingleInstance:
    """Decides whether this process is the primary copy, and hands off if not."""

    def __init__(self, app_name: str, lock_dir: Path, user: str | None = None) -> None:
        lock_dir.mkdir(parents=True, exist_ok=True)
        self.name = server_name(app_name, user)
        self._lock = QLockFile(str(lock_dir / f"{self.name}.lock"))
        # A running copy holds the lock for its whole life, so never treat it as stale.
        self._lock.setStaleLockTime(0)
        self.server: InstanceServer | None = None

    def acquire(self) -> bool:
        """Try to become the primary copy. Return True on success.

        On success a server is listening for later launches.
        """
        if not self._lock.tryLock(0):
            return False
        self.server = InstanceServer(self.name)
        if not self.server.listen():
            # Still primary (we hold the lock), just unreachable for hand-offs.
            self.server = None
        return True

    def hand_off(self, paths: list[str], printed: list[str] | None = None) -> bool:
        """Send files to the primary copy. Return True if it took them."""
        allow_foreground()
        return send_to_running(self.name, paths, printed=printed)

    def release(self) -> None:
        """Stop the server and free the lock."""
        if self.server is not None:
            self.server.close()
            self.server = None
        self._lock.unlock()
