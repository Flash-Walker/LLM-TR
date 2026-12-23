"""Process-level exclusive lock for a shared backend ``runs_root`` (LT-WO-15C).

The lock is an operating-system advisory file lock (``msvcrt.locking`` on
Windows, ``fcntl.flock`` on POSIX), **not** a PID-text check.  The kernel
releases it automatically when the owning process exits or crashes, so a
leftover lock file never blocks a legitimate restart.  Stale PID metadata in
the file is informational only and is overwritten by the next writer that
acquires the OS lock.

Design constraints (LT-WO-15C):

* the lock file is a hidden sibling of ``runs_root`` (``.<runs_root.name>.llm-tr-backend.lock``);
  it is never placed inside a run directory and no existing run file is touched;
* a writable backend acquires the lock **before** staging cleanup, replay
  recovery, worker start and serving;
* a second writable backend aimed at the same ``runs_root`` fails immediately
  with ``RUNS_ROOT_LOCKED`` and never runs cleanup/recovery or modifies runs;
* read-only observers do not acquire this lock and do not create the lock file;
* the lock file may remain on disk after release; only a live OS lock blocks a
  new writer (a stale file is harmless and is replaced with fresh metadata).

No environment variables, network, subprocess or device access are used here.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

LOCK_SCHEMA = "llm-tr-runs-root-lock-1"
LOCK_FILE_SUFFIX = ".llm-tr-backend.lock"
LOCK_POLL_SECONDS = 0.0  # non-blocking: second writer fails immediately

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _write_all(fd: int, payload: bytes) -> None:
    """Write all bytes to an OS file descriptor (os.write may be partial)."""

    view = memoryview(payload)
    guard = 0
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write while publishing lock metadata")
        view = view[written:]
        guard += 1
        if guard > 1000:
            raise OSError("excessive partial writes while publishing lock metadata")


def lock_path_for_runs_root(runs_root: str | Path) -> Path:
    """Return the sibling lock-file path for a resolved runs root.

    The lock file sits next to the runs directory (``<parent>/.<name>.llm-tr-backend.lock``),
    never inside it and never inside a run directory.  A path collision with a
    run directory is structurally impossible because hidden sibling files are
    not run directories; if ``runs_root`` has no usable name (filesystem root),
    a deterministic fallback name is used in the parent.
    """

    resolved = Path(runs_root).resolve()
    name = resolved.name.strip()
    lock_name = f".{name}{LOCK_FILE_SUFFIX}" if name else f".runs-root{LOCK_FILE_SUFFIX}"
    return resolved.parent / lock_name


def lock_path_is_safe(runs_root: str | Path, lock_path: Optional[str | Path] = None) -> bool:
    """True when the lock file is a sibling of runs_root and not inside it or any run dir."""

    resolved = Path(runs_root).resolve()
    candidate = Path(lock_path).resolve() if lock_path is not None else lock_path_for_runs_root(resolved)
    if candidate == resolved:
        return False
    if resolved in candidate.parents:
        return False
    return candidate.parent == resolved.parent


class RunsRootLockError(RuntimeError):
    """Base error for lock failures (code/status/details match backend error shape)."""

    def __init__(self, message: str, *, code: str = "RUNS_ROOT_LOCK_FAILED", details: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = 503
        self.details = details or {}
        self.run_id = None
        self.package_id = None


class RunsRootLockedError(RunsRootLockError):
    """Raised when another live writable backend already owns the runs root."""

    def __init__(self, message: str, *, details: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message, code="RUNS_ROOT_LOCKED", details=details)


def read_lock_metadata(lock_path: str | Path) -> Optional[dict[str, Any]]:
    """Best-effort read of the informational metadata in a lock file (never writes).

    The lock byte at offset 0 is held by a live writer; metadata is stored
    starting at offset 1 so a second process can read the holder description
    without touching the locked byte (a plain whole-file read can be refused by
    Windows byte-range locking).  Failure to read metadata is never treated as
    "no lock": the OS lock attempt remains the authority.
    """

    path = Path(lock_path)
    for _ in range(5):
        raw = b""
        # Preferred path: skip byte 0 (the OS-locked sentinel); Windows byte-range
        # locks can refuse reads that touch the locked byte even from a second
        # handle, while bytes >= 1 remain readable.
        try:
            with path.open("rb") as stream:
                stream.seek(1)
                raw = stream.read()
        except OSError:
            raw = b""
        if raw:
            try:
                payload = json.loads(raw.decode("utf-8").strip())
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload = None
            if isinstance(payload, dict):
                return payload
        # Fallback for a stale/legacy file with no live lock: whole-file read.
        try:
            whole = path.read_bytes()
        except OSError:
            whole = b""
        if not whole:
            time.sleep(0.01)
            continue
        body = whole[1:] if whole[:1] == b"\x00" else whole
        try:
            payload = json.loads(body.decode("utf-8").strip())
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {"raw_preview": whole[:200].decode("utf-8", errors="replace")}
        return payload if isinstance(payload, dict) else {"raw": payload}
    return None


class RunsRootLock:
    """OS-level exclusive lock for one resolved ``runs_root``.

    Use ``acquire()`` (or the context-manager form); call ``release()`` on
    graceful shutdown.  If the process dies, the OS releases the lock; the
    lock file itself may remain and is harmless.
    """

    def __init__(
        self,
        runs_root: str | Path,
        *,
        service: str = "llm-tr-backend",
        version: str = "0.4.0",
        purpose: str = "writable",
    ) -> None:
        self.runs_root = Path(runs_root).resolve()
        self.lock_path = lock_path_for_runs_root(self.runs_root)
        self.service = service
        self.version = version
        self.purpose = purpose
        self._fd: Optional[int] = None
        self.acquired_at: Optional[str] = None
        self.metadata: Optional[dict[str, Any]] = None

    # -- low-level OS lock helpers ---------------------------------------- #

    @staticmethod
    def _has_one_byte(fd: int) -> bool:
        try:
            return os.fstat(fd).st_size > 0
        except OSError:
            return False

    @staticmethod
    def _try_lock_fd(fd: int) -> bool:
        try:
            if os.name == "nt":
                import msvcrt  # local import: POSIX builds do not have it

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return True
            import fcntl  # local import: Windows builds do not have it

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    @staticmethod
    def _unlock_fd(fd: int) -> None:
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass

    # -- acquire / release ------------------------------------------------- #

    def acquire(self) -> "RunsRootLock":
        if self._fd is not None:
            return self
        if not lock_path_is_safe(self.runs_root, self.lock_path):
            raise RunsRootLockError(
                f"refusing unsafe lock path for runs_root {self.runs_root}: {self.lock_path}",
                code="RUNS_ROOT_LOCK_PATH_UNSAFE",
                details={"runs_root": str(self.runs_root), "lock_path": str(self.lock_path)},
            )
        try:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            # O_BINARY keeps LF metadata byte-exact on Windows (otherwise os.write
            # text-mode translation would expand \n to \r\n and truncate metadata).
            open_flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
            fd = os.open(str(self.lock_path), open_flags, 0o644)
        except OSError as exc:
            raise RunsRootLockError(
                f"cannot open runs_root lock file {self.lock_path}: {exc}",
                code="RUNS_ROOT_LOCK_FAILED",
                details={"runs_root": str(self.runs_root), "lock_path": str(self.lock_path), "error": str(exc)},
            ) from exc
        try:
            # msvcrt.locking requires at least one byte at the lock offset.  A
            # second writer normally finds the file already initialised; only
            # an empty freshly-created file gets a NUL byte (the lock file is
            # not a run file and is never inside a run directory).
            if not self._has_one_byte(fd):
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, b"\x00")
                os.fsync(fd)
            locked = self._try_lock_fd(fd)
        except OSError as exc:
            try:
                os.close(fd)
            except OSError:
                pass
            raise RunsRootLockError(
                f"cannot lock runs_root {self.runs_root}: {exc}",
                code="RUNS_ROOT_LOCK_FAILED",
                details={"runs_root": str(self.runs_root), "lock_path": str(self.lock_path), "error": str(exc)},
            ) from exc
        if not locked:
            holder = read_lock_metadata(self.lock_path)
            try:
                os.close(fd)
            except OSError:
                pass
            details = {
                "runs_root": str(self.runs_root),
                "lock_path": str(self.lock_path),
                "holder": holder,
                "mode": "writable",
                "hint": (
                    "another writable backend already owns this runs_root; use --read-only for an observer, "
                    "or --runs-root to point at an isolated copy; never start two writers on the same runs_root"
                ),
            }
            holder_pid = holder.get("pid") if isinstance(holder, dict) else None
            holder_note = f" (holder pid={holder_pid})" if holder_pid else ""
            raise RunsRootLockedError(
                f"runs_root {self.runs_root} is locked by another live writable backend{holder_note}; refusing to start "
                f"(fail-closed: no staging cleanup, no replay recovery, no run files modified)",
                details=details,
            )
        # Lock held: now it is safe to publish informational metadata.
        self._fd = fd
        self.acquired_at = utc_now()
        metadata = {
            "schema": LOCK_SCHEMA,
            "runs_root": str(self.runs_root),
            "lock_path": str(self.lock_path),
            "pid": os.getpid(),
            "service": self.service,
            "version": self.version,
            "purpose": self.purpose,
            "acquired_at": self.acquired_at,
            "lock_mechanism": "msvcrt.locking(LK_NBLCK,1)" if os.name == "nt" else "flock(LOCK_EX|LOCK_NB)",
            "note": "OS file lock is authoritative; pid/timestamps are informational and a stale file never blocks a restart",
        }
        self.metadata = metadata
        try:
            text = json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
            payload = text.encode("utf-8")
            # Byte 0 is the locked sentinel; metadata starts at byte 1 so other
            # processes can read the holder description without touching the
            # locked byte range.  Normalise a stale legacy file whose byte 0 was
            # not a NUL sentinel before publishing the new metadata.
            os.lseek(fd, 0, os.SEEK_SET)
            _write_all(fd, b"\x00")
            os.lseek(fd, 1, os.SEEK_SET)
            _write_all(fd, payload)
            os.ftruncate(fd, 1 + len(payload))
            os.fsync(fd)
        except OSError:
            # The OS lock is already held; metadata is best-effort only.
            self.metadata = {**metadata, "metadata_write_error": True}
        return self

    def release(self) -> None:
        fd = self._fd
        self._fd = None
        if fd is None:
            return
        try:
            self._unlock_fd(fd)
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    def is_held(self) -> bool:
        return self._fd is not None

    def info(self) -> dict[str, Any]:
        """Truthful lock state for health/describe output."""

        base: dict[str, Any] = {
            "schema": "llm-tr-runs-root-lock-info-1",
            "mode": "exclusive-writer",
            "held": self.is_held(),
            "lock_path": str(self.lock_path),
            "runs_root": str(self.runs_root),
            "mechanism": "msvcrt.locking(LK_NBLCK,1)" if os.name == "nt" else "flock(LOCK_EX|LOCK_NB)",
            "stale_lock_policy": "OS lock auto-released on process exit/crash; leftover lock file/PID metadata never blocks a restart",
        }
        if self.metadata is not None:
            base.update({"pid": self.metadata.get("pid"), "acquired_at": self.metadata.get("acquired_at"), "holder": self.metadata})
        return base

    # -- context manager --------------------------------------------------- #

    def __enter__(self) -> "RunsRootLock":
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


def read_only_lock_info(runs_root: str | Path) -> dict[str, Any]:
    """Health info for a read-only observer (no lock is acquired or created)."""

    resolved = Path(runs_root).resolve()
    return {
        "schema": "llm-tr-runs-root-lock-info-1",
        "mode": "read-only-observer",
        "held": False,
        "lock_path": str(lock_path_for_runs_root(resolved)),
        "runs_root": str(resolved),
        "mechanism": "none (read-only observers do not acquire the writer lock)",
        "stale_lock_policy": "not applicable: read-only observer never creates or owns the lock file",
    }
