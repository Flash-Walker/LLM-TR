"""Uploaded trace-package store for the local LLM-TR API (LT-WO-08B).

Responsibilities
----------------
* receive a multipart ``.zip`` upload and enforce upload / entry / extracted-size
  / compression-ratio limits (zip-bomb guard);
* safely extract a package into ``uploads/<package_id>/extracted/`` (flat or
  single-root-folder layout), rejecting absolute paths, traversal, backslashes,
  drive letters, empty segments, Windows reserved names, symlinks, duplicate or
  conflicting entries;
* validate the required package contents fail-closed:
  ``steps.log``, ``xml/*.xml``, ``app/*.apk``, ``device_profile.json``
  (contract + recomputed ``profile_hash``), ``canonical.json`` (required
  fields), ``vc/violation_checks.py`` (hashed only, never executed);
* run the offline ``agentic_replayer.kea2_adapter.organize_trace`` into the
  package cache (``uploads/<package_id>/organized/``) and record hashes;
* persist ``uploads/<package_id>/package.json`` plus the source zip.

No model, device, network, replay or Oracle call happens here.  Nothing under
``vc/`` or any other uploaded file is executed.
"""

from __future__ import annotations

import hashlib
import json
import lzma
import re
import secrets
import shutil
import stat
import struct
import sys
import zipfile
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Callable, Mapping, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow script-mode import of agentic_replayer
    sys.path.insert(0, str(ROOT))

try:  # script/import-path usage (platform/backend on sys.path)
    import contract_validation
except ImportError:  # pragma: no cover - package-style fallback
    from . import contract_validation

DEFAULT_UPLOADS_ROOT = ROOT / "uploads"
DEFAULT_GRAPH_CONTRACT = ROOT / "contracts" / "graph-1.schema.json"
DEFAULT_DEVICE_PROFILE_CONTRACT = ROOT / "contracts" / "device-profile-1.schema.json"
PACKAGE_SCHEMA = "llm-tr-package-1"
PACKAGE_ID_PATTERN = re.compile(r"^pkg_[0-9a-f]{16}$")
TRACE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
UPLOAD_CHUNK_BYTES = 1024 * 1024
EXTRACT_CHUNK_BYTES = 1024 * 1024
MAX_FILENAME_CHARS = 255


@dataclass(frozen=True)
class PackageLimits:
    """Hard limits for uploaded packages (defaults cover the ~65 MB sample zip)."""

    max_upload_bytes: int = 256 * 1024 * 1024
    max_extracted_bytes: int = 512 * 1024 * 1024
    max_entries: int = 5000
    max_entry_bytes: int = 128 * 1024 * 1024
    max_compression_ratio: float = 200.0
    compression_ratio_min_bytes: int = 1024 * 1024
    max_path_chars: int = 1024
    max_segment_chars: int = 255
    # Effective full extracted path (staging absolute path + entry path). Windows
    # without long-path opt-in fails around MAX_PATH=260; keep a safety margin so
    # long nested entries are rejected as structured 400s instead of OS errors.
    max_full_path_chars: int = 240


class PackageError(RuntimeError):
    """Structured package error mapped to an HTTP response by api.py."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        status_code: int = 400,
        details: Any = None,
        package_id: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.details = details
        self.package_id = package_id


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _write_json_lf(path: Path, value: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    temporary.replace(path)
    return sha256_bytes(text.encode("utf-8"))


def package_id_for_sha256(sha256_hex: str) -> str:
    return "pkg_" + sha256_hex[:16]


def compute_profile_hash(profile: Mapping[str, Any]) -> str:
    """Recompute device-profile-1 profile_hash exactly as the contract describes."""

    payload = {key: value for key, value in profile.items() if key != "profile_hash"}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _raw_central_directory_names(zip_path: Path) -> list[bytes]:
    """Best-effort read of raw central-directory entry names.

    Python's ``zipfile`` normalizes backslashes to '/' while reading, so raw
    names are inspected to reject zip entries that literally contain '\\'.
    Returns an empty list if the archive uses zip64 or is otherwise unreadable
    (the normal zipfile path then performs all other checks).
    """

    try:
        data = zip_path.read_bytes()
    except OSError:
        return []
    eocd = data.rfind(b"PK\x05\x06")
    if eocd < 0 or eocd + 22 > len(data):
        return []
    try:
        (_sig, _disk, _cd_disk, _disk_entries, total_entries, _cd_size, cd_offset, _comment_len) = struct.unpack_from(
            "<4s4H2LH", data, eocd
        )
    except Exception:
        return []
    if total_entries in (0xFFFF,) or cd_offset in (0xFFFFFFFF,):
        return []
    names: list[bytes] = []
    offset = cd_offset
    for _ in range(total_entries):
        if offset + 46 > len(data) or data[offset : offset + 4] != b"PK\x01\x02":
            return []
        try:
            fields = struct.unpack_from("<4s6H3L5H2L", data, offset)
        except Exception:
            return []
        name_len = fields[10]
        extra_len = fields[11]
        comment_len = fields[12]
        name_start = offset + 46
        name_end = name_start + name_len
        if name_end > len(data):
            return []
        names.append(data[name_start:name_end])
        offset = name_end + extra_len + comment_len
    return names


def _safe_upload_filename(filename: Optional[str]) -> str:
    raw = filename or ""
    base = raw.replace("\\", "/").split("/")[-1].strip()
    if not base:
        raise PackageError("uploaded file must have a non-empty filename", code="PACKAGE_FILENAME_MISSING", status_code=400)
    if "\x00" in base or any(ord(character) < 32 for character in base):
        raise PackageError("uploaded filename contains control characters", code="PACKAGE_FILENAME_INVALID", status_code=400)
    if len(base) > MAX_FILENAME_CHARS:
        raise PackageError("uploaded filename is too long", code="PACKAGE_FILENAME_INVALID", status_code=400, details={"max_chars": MAX_FILENAME_CHARS})
    if not base.lower().endswith(".zip"):
        raise PackageError(
            "uploaded file must be a .zip package (multipart field 'file')",
            code="PACKAGE_NOT_ZIP",
            status_code=400,
            details={"filename": base},
        )
    return base


def _validate_zip_entry_name(name: str, limits: PackageLimits, *, is_dir: bool) -> tuple[str, ...]:
    """Validate one zip entry name and return its path segments (directories excluded)."""

    if not isinstance(name, str) or not name:
        raise PackageError("zip entry has an empty name", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name})
    if "\x00" in name or any(ord(character) < 32 for character in name):
        raise PackageError("zip entry contains control characters", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name})
    if "\\" in name:
        raise PackageError("zip entry contains a backslash", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name})
    if name.startswith("/"):
        raise PackageError("zip entry is an absolute path", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name})
    if ":" in name:
        raise PackageError("zip entry contains a drive letter or colon", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name})
    if len(name) > limits.max_path_chars:
        raise PackageError("zip entry path is too long", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name, "max_chars": limits.max_path_chars})
    core = name[:-1] if is_dir else name
    if not core:
        raise PackageError("zip entry has an empty path", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name})
    parts = core.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            raise PackageError("zip entry contains an empty, '.' or '..' segment", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name})
        if len(part) > limits.max_segment_chars:
            raise PackageError("zip entry segment is too long", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name})
        if part.endswith(".") or part.endswith(" "):
            raise PackageError("zip entry segment ends with a dot or space", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name})
        if part.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
            raise PackageError("zip entry uses a Windows reserved device name", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": name})
    return tuple(parts)


class PackageStore:
    """Persistent package upload/extraction/validation store."""

    def __init__(
        self,
        *,
        uploads_root: Optional[str | Path] = None,
        graph_contract_path: Optional[str | Path] = None,
        device_profile_contract_path: Optional[str | Path] = None,
        limits: Optional[PackageLimits] = None,
        organizer: Optional[Callable[..., dict[str, Any]]] = None,
    ) -> None:
        self.uploads_root = Path(uploads_root).resolve() if uploads_root is not None else DEFAULT_UPLOADS_ROOT.resolve()
        self.graph_contract_path = Path(graph_contract_path) if graph_contract_path is not None else DEFAULT_GRAPH_CONTRACT
        self.device_profile_contract_path = (
            Path(device_profile_contract_path) if device_profile_contract_path is not None else DEFAULT_DEVICE_PROFILE_CONTRACT
        )
        self.limits = limits or PackageLimits()
        self._organizer = organizer

    # ------------------------------------------------------------------ #
    # Lookup helpers
    # ------------------------------------------------------------------ #

    def package_dir(self, package_id: str) -> Path:
        if not isinstance(package_id, str) or not PACKAGE_ID_PATTERN.fullmatch(package_id):
            raise PackageError("package not found (invalid package_id)", code="PACKAGE_NOT_FOUND", status_code=404, details={"package_id": package_id})
        return self.uploads_root / package_id

    def list_packages(self) -> list[dict[str, Any]]:
        if not self.uploads_root.is_dir():
            return []
        packages: list[dict[str, Any]] = []
        for child in sorted(self.uploads_root.iterdir(), key=lambda path: path.name):
            if not child.is_dir() or not PACKAGE_ID_PATTERN.fullmatch(child.name):
                continue
            try:
                payload = json.loads((child / "package.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(payload, dict) and payload.get("schema") == PACKAGE_SCHEMA:
                packages.append(payload)
        packages.sort(key=lambda item: (str(item.get("created_at") or ""), str(item.get("package_id") or "")), reverse=True)
        return packages

    def supported_trace_ids(self) -> list[str]:
        seen: list[str] = []
        for package in sorted(self.list_packages(), key=lambda item: str(item.get("package_id") or "")):
            trace_id = package.get("trace_id")
            if isinstance(trace_id, str) and trace_id and trace_id not in seen:
                seen.append(trace_id)
        return seen

    def get_package(self, package_id: str) -> dict[str, Any]:
        package_dir = self.package_dir(package_id)
        if not package_dir.is_dir():
            raise PackageError(f"package {package_id!r} not found", code="PACKAGE_NOT_FOUND", status_code=404, package_id=package_id)
        try:
            payload = json.loads((package_dir / "package.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PackageError(
                f"package {package_id!r} package.json is unreadable: {exc}",
                code="PACKAGE_CORRUPT",
                status_code=500,
                package_id=package_id,
            ) from exc
        if not isinstance(payload, dict) or payload.get("schema") != PACKAGE_SCHEMA or payload.get("package_id") != package_id:
            raise PackageError(f"package {package_id!r} is not a managed package", code="PACKAGE_CORRUPT", status_code=500, package_id=package_id)
        return payload

    def package_paths(self, package_id: str) -> dict[str, Any]:
        """Resolve and verify cached package paths for a run.

        Verifies normalized.jsonl, source_map.jsonl, canonical.json, device_profile.json and
        steps.log against package.json.  Other extracted files (XML, APK, vc) are not rehashed
        here; package.json is treated as the trusted cache index.
        """

        package = self.get_package(package_id)
        package_dir = self.package_dir(package_id)
        extracted_dir = package_dir / "extracted"
        organized_dir = package_dir / "organized"
        if not extracted_dir.is_dir():
            raise PackageError(f"package {package_id!r} extracted directory is missing", code="PACKAGE_CACHE_CORRUPT", status_code=409, package_id=package_id)
        normalized_path = organized_dir / "normalized.jsonl"
        source_map_path = organized_dir / "source_map.jsonl"
        canonical_path = extracted_dir / "canonical.json"
        for path in (normalized_path, source_map_path, canonical_path):
            if not path.is_file():
                raise PackageError(
                    f"package {package_id!r} cache file is missing: {path.name}",
                    code="PACKAGE_CACHE_CORRUPT",
                    status_code=409,
                    package_id=package_id,
                    details={"missing": path.name},
                )
        validation = package.get("validation") or {}
        files = package.get("files") if isinstance(package.get("files"), dict) else {}
        expected_normalized = validation.get("normalized_sha256")
        expected_source_map = validation.get("source_map_sha256")
        actual_normalized = sha256_file(normalized_path)
        actual_source_map = sha256_file(source_map_path)
        if expected_normalized != actual_normalized or expected_source_map != actual_source_map:
            raise PackageError(
                f"package {package_id!r} cached normalized/source_map hashes do not match package.json",
                code="PACKAGE_CACHE_CORRUPT",
                status_code=409,
                package_id=package_id,
                details={
                    "normalized_expected": expected_normalized,
                    "normalized_actual": actual_normalized,
                    "source_map_expected": expected_source_map,
                    "source_map_actual": actual_source_map,
                },
            )
        # Also verify the small extracted inputs used by graph_builder/reducer so cache
        # tampering (canonical/profile/steps) cannot silently change run provenance.
        expected_canonical = validation.get("canonical_sha256") or (files.get("canonical") or {}).get("sha256")
        actual_canonical = sha256_file(canonical_path)
        if not expected_canonical or expected_canonical != actual_canonical:
            raise PackageError(
                f"package {package_id!r} cached canonical.json hash does not match package.json",
                code="PACKAGE_CACHE_CORRUPT",
                status_code=409,
                package_id=package_id,
                details={"canonical_expected": expected_canonical, "canonical_actual": actual_canonical},
            )
        profile_path = extracted_dir / "device_profile.json"
        steps_path = extracted_dir / "steps.log"
        expected_profile = (files.get("device_profile") or {}).get("sha256")
        actual_profile = sha256_file(profile_path) if profile_path.is_file() else None
        if not expected_profile or expected_profile != actual_profile:
            raise PackageError(
                f"package {package_id!r} cached device_profile.json hash does not match package.json",
                code="PACKAGE_CACHE_CORRUPT",
                status_code=409,
                package_id=package_id,
                details={"device_profile_expected": expected_profile, "device_profile_actual": actual_profile},
            )
        expected_steps = (files.get("steps_log") or {}).get("sha256")
        actual_steps = sha256_file(steps_path) if steps_path.is_file() else None
        if not expected_steps or expected_steps != actual_steps:
            raise PackageError(
                f"package {package_id!r} cached steps.log hash does not match package.json",
                code="PACKAGE_CACHE_CORRUPT",
                status_code=409,
                package_id=package_id,
                details={"steps_expected": expected_steps, "steps_actual": actual_steps},
            )
        return {
            "package": package,
            "package_dir": package_dir,
            "extracted_dir": extracted_dir,
            "organized_dir": organized_dir,
            "normalized_path": normalized_path,
            "source_map_path": source_map_path,
            "canonical_path": canonical_path,
            "trace_id": package.get("trace_id"),
            "package_id": package_id,
            "package_sha256": package.get("sha256"),
            "device_profile_hash": validation.get("device_profile_hash"),
            "normalized_sha256": expected_normalized,
            "source_map_sha256": expected_source_map,
        }

    # ------------------------------------------------------------------ #
    # Upload ingestion
    # ------------------------------------------------------------------ #

    def ingest(self, filename: Optional[str], stream: BinaryIO) -> dict[str, Any]:
        """Read, validate, extract and persist a package zip upload.

        The caller serializes concurrent uploads (RunService does this).  On any
        failure the staging directory is removed and no ``uploads/<package_id>/``
        directory is left behind.
        """

        base_name = _safe_upload_filename(filename)
        uploads_preexisted = self.uploads_root.exists()
        if uploads_preexisted and not self.uploads_root.is_dir():
            raise PackageError("uploads root is not a directory", code="PACKAGE_STORAGE_ERROR", status_code=500)
        staging_root = self.uploads_root / ".staging"
        staging = staging_root / ("upload-" + secrets.token_hex(8))
        try:
            staging.mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            self._cleanup_staging(staging, staging_root, uploads_preexisted)
            raise PackageError(f"cannot create upload staging directory: {exc}", code="PACKAGE_STORAGE_ERROR", status_code=500) from exc

        try:
            zip_path = staging / "source.zip"
            zip_sha, zip_bytes = self._stream_upload(stream, zip_path)
            package_id = package_id_for_sha256(zip_sha)
            if zip_bytes == 0:
                raise PackageError("uploaded file is empty", code="PACKAGE_EMPTY", status_code=400)
            destination = self.uploads_root / package_id
            if destination.exists():
                self._raise_existing(destination, package_id, zip_sha)

            extracted_dir = staging / "extracted"
            organized_dir = staging / "organized"
            zip_stats = self._extract_zip(zip_path, extracted_dir)
            validation, files_info, organized_info = self._validate_extracted(
                extracted_dir,
                organized_dir,
                package_id=package_id,
                zip_stats=zip_stats,
                package_dir_name=package_id,
            )
            trace_id = validation["trace_id"]
            package = {
                "schema": PACKAGE_SCHEMA,
                "package_id": package_id,
                "trace_id": trace_id,
                "source_filename": base_name,
                "sha256": zip_sha,
                "bytes": zip_bytes,
                "created_at": utc_now(),
                "layout": zip_stats["layout"],
                "validation": validation,
                "files": files_info,
                "organized": organized_info,
                "source_zip": {"path": "source.zip", "sha256": zip_sha, "bytes": zip_bytes},
                "notes": [
                    "Package contents were validated offline; vc/violation_checks.py was hashed but NOT executed.",
                    "No model, device, network, replay or Oracle call was performed during upload validation.",
                    "package_id is derived from the uploaded zip sha256; identical re-uploads are rejected (409) and never overwrite this package or any run.",
                ],
            }
            _write_json_lf(staging / "package.json", package)
            if destination.exists():
                self._raise_existing(destination, package_id, zip_sha)
            try:
                staging.rename(destination)
            except FileExistsError as exc:
                self._raise_existing(destination, package_id, zip_sha)
                raise PackageError(f"package {package_id!r} already exists", code="PACKAGE_EXISTS", status_code=409, package_id=package_id) from exc
            except OSError as exc:
                raise PackageError(f"cannot finalize uploaded package: {exc}", code="PACKAGE_STORAGE_ERROR", status_code=500, package_id=package_id) from exc
            self._cleanup_staging_root(staging_root)
            return package
        except PackageError:
            self._cleanup_staging(staging, staging_root, uploads_preexisted)
            raise
        except OSError as exc:
            self._cleanup_staging(staging, staging_root, uploads_preexisted)
            raise PackageError(
                f"package storage/extraction error: {exc}",
                code="PACKAGE_STORAGE_ERROR",
                status_code=500,
            ) from exc
        except Exception:
            self._cleanup_staging(staging, staging_root, uploads_preexisted)
            raise

    def _stream_upload(self, stream: BinaryIO, target: Path) -> tuple[str, int]:
        try:
            stream.seek(0)
        except Exception:
            pass
        digest = hashlib.sha256()
        total = 0
        with target.open("wb") as sink:
            while True:
                chunk = stream.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > self.limits.max_upload_bytes:
                    raise PackageError(
                        f"uploaded package exceeds the {self.limits.max_upload_bytes}-byte limit",
                        code="PACKAGE_TOO_LARGE",
                        status_code=413,
                        details={"limit_bytes": self.limits.max_upload_bytes, "received_bytes": total},
                    )
                digest.update(chunk)
                sink.write(chunk)
        return digest.hexdigest(), total

    def _raise_existing(self, destination: Path, package_id: str, incoming_sha: str) -> None:
        existing_sha = None
        try:
            existing = json.loads((destination / "package.json").read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                existing_sha = existing.get("sha256")
        except (OSError, json.JSONDecodeError):
            existing_sha = None
        if existing_sha == incoming_sha:
            raise PackageError(
                f"package {package_id!r} already exists (identical zip sha256); uploads never overwrite existing packages or runs",
                code="PACKAGE_EXISTS",
                status_code=409,
                package_id=package_id,
                details={"package_id": package_id, "sha256": incoming_sha, "existing_url": f"/api/packages/{package_id}"},
            )
        raise PackageError(
            f"package id {package_id!r} already exists with different content; refusing to overwrite",
            code="PACKAGE_ID_COLLISION",
            status_code=409,
            package_id=package_id,
            details={"package_id": package_id, "incoming_sha256": incoming_sha, "existing_sha256": existing_sha},
        )

    def _cleanup_staging(self, staging: Path, staging_root: Path, uploads_preexisted: bool) -> None:
        shutil.rmtree(staging, ignore_errors=True)
        self._cleanup_staging_root(staging_root)
        if not uploads_preexisted:
            try:
                self.uploads_root.rmdir()
            except OSError:
                pass

    @staticmethod
    def _cleanup_staging_root(staging_root: Path) -> None:
        try:
            if staging_root.is_dir() and not any(staging_root.iterdir()):
                staging_root.rmdir()
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    # Zip safety / extraction
    # ------------------------------------------------------------------ #

    def _extract_zip(self, zip_path: Path, extracted_dir: Path) -> dict[str, Any]:
        try:
            archive = zipfile.ZipFile(zip_path)
        except (zipfile.BadZipFile, OSError) as exc:
            raise PackageError(f"uploaded file is not a valid zip archive: {exc}", code="ZIP_INVALID", status_code=400) from exc

        with archive:
            try:
                infos = archive.infolist()
            except Exception as exc:  # pragma: no cover - defensive
                raise PackageError(f"cannot read zip directory: {exc}", code="ZIP_INVALID", status_code=400) from exc
            if not infos:
                raise PackageError("zip archive is empty", code="ZIP_EMPTY", status_code=400)
            for raw_name in _raw_central_directory_names(zip_path):
                if b"\\" in raw_name:
                    raise PackageError(
                        "zip entry contains a raw backslash in its archive name",
                        code="ZIP_UNSAFE_PATH",
                        status_code=400,
                        details={"entry": raw_name.decode("utf-8", "replace")},
                    )
            if len(infos) > self.limits.max_entries:
                raise PackageError(
                    f"zip archive has too many entries ({len(infos)} > {self.limits.max_entries})",
                    code="ZIP_TOO_MANY_ENTRIES",
                    status_code=413,
                    details={"entries": len(infos), "limit": self.limits.max_entries},
                )

            parsed: list[dict[str, Any]] = []
            seen_keys: dict[str, str] = {}
            file_keys: set[str] = set()
            for info in infos:
                name = info.filename
                if getattr(info, "flag_bits", 0) & 0x1:
                    raise PackageError(f"zip entry is encrypted: {name!r}", code="ZIP_ENCRYPTED", status_code=400, details={"entry": name})
                mode = (info.external_attr >> 16) & 0xFFFF
                file_type = stat.S_IFMT(mode)
                if stat.S_ISLNK(mode):
                    raise PackageError(f"zip entry is a symbolic link: {name!r}", code="ZIP_SYMLINK_ENTRY", status_code=400, details={"entry": name})
                if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
                    raise PackageError(
                        f"zip entry is not a regular file or directory: {name!r}",
                        code="ZIP_UNSUPPORTED_ENTRY_TYPE",
                        status_code=400,
                        details={"entry": name},
                    )
                is_dir = name.endswith("/")
                if stat.S_ISDIR(mode) and not is_dir:
                    raise PackageError(f"zip directory entry must end with '/': {name!r}", code="ZIP_INVALID", status_code=400, details={"entry": name})
                parts = _validate_zip_entry_name(name, self.limits, is_dir=is_dir)
                key = "/".join(parts).casefold()
                if key in seen_keys:
                    raise PackageError(
                        f"zip archive contains a duplicate entry: {name!r}",
                        code="ZIP_DUPLICATE_ENTRY",
                        status_code=400,
                        details={"entry": name, "first": seen_keys[key]},
                    )
                seen_keys[key] = name
                if not is_dir:
                    file_keys.add(key)
                parsed.append({"info": info, "name": name, "parts": parts, "is_dir": is_dir, "mode": mode})

            if not file_keys:
                raise PackageError("zip archive contains no files", code="ZIP_EMPTY", status_code=400)

            # Reject file-as-parent conflicts (a file path that is an ancestor directory of another entry).
            all_keys = set(seen_keys)
            for file_key in file_keys:
                prefix = file_key + "/"
                for other in all_keys:
                    if other.startswith(prefix):
                        raise PackageError(
                            f"zip archive has a file/directory path conflict at {file_key!r}",
                            code="ZIP_PATH_CONFLICT",
                            status_code=400,
                            details={"file": file_key, "conflicting_entry": other},
                        )

            # Determine root layout: single root folder (strip it) or flat layout.
            first_segments = {entry["parts"][0] for entry in parsed}
            has_root_file = any(len(entry["parts"]) == 1 and not entry["is_dir"] for entry in parsed)
            single_root: Optional[str] = None
            if len(first_segments) == 1 and not has_root_file:
                candidate_root = next(iter(first_segments))
                if all(len(entry["parts"]) >= 2 or (entry["is_dir"] and entry["parts"] == (candidate_root,)) for entry in parsed):
                    single_root = candidate_root
            layout = f"single_root:{single_root}" if single_root else "flat"

            # Declared-size / compression-ratio checks before writing anything.
            declared_total = 0
            file_entries = [entry for entry in parsed if not entry["is_dir"]]
            for entry in file_entries:
                info = entry["info"]
                size = int(info.file_size)
                compressed = int(info.compress_size)
                if size > self.limits.max_entry_bytes:
                    raise PackageError(
                        f"zip entry is too large: {entry['name']!r} ({size} > {self.limits.max_entry_bytes} bytes)",
                        code="ZIP_ENTRY_TOO_LARGE",
                        status_code=413,
                        details={"entry": entry["name"], "entry_bytes": size, "limit": self.limits.max_entry_bytes},
                    )
                declared_total += size
                if declared_total > self.limits.max_extracted_bytes:
                    raise PackageError(
                        f"zip extracted size exceeds the {self.limits.max_extracted_bytes}-byte limit",
                        code="ZIP_EXTRACTED_TOO_LARGE",
                        status_code=413,
                        details={"declared_bytes": declared_total, "limit_bytes": self.limits.max_extracted_bytes},
                    )
                if size >= self.limits.compression_ratio_min_bytes:
                    if compressed <= 0 or (size / compressed) > self.limits.max_compression_ratio:
                        ratio = None if compressed <= 0 else round(size / compressed, 2)
                        raise PackageError(
                            f"zip entry compression ratio is suspicious: {entry['name']!r} (ratio={ratio})",
                            code="ZIP_SUSPICIOUS_COMPRESSION",
                            status_code=413,
                            details={"entry": entry["name"], "entry_bytes": size, "compressed_bytes": compressed, "ratio": ratio, "limit": self.limits.max_compression_ratio},
                        )

            try:
                extracted_dir.mkdir(parents=True, exist_ok=False)
            except OSError as exc:
                raise PackageError(
                    f"cannot create extraction directory: {exc}",
                    code="PACKAGE_STORAGE_ERROR",
                    status_code=500,
                ) from exc
            extracted_root = extracted_dir.resolve()
            actual_total = 0
            for entry in parsed:
                parts = entry["parts"][1:] if single_root else entry["parts"]
                if not parts:
                    continue  # the single root directory entry itself
                target = extracted_dir.joinpath(*parts)
                full_path_chars = len(str(target))
                if full_path_chars > self.limits.max_full_path_chars:
                    raise PackageError(
                        f"zip entry extracted path exceeds the {self.limits.max_full_path_chars}-character Windows-safe full-path limit: {entry['name']!r}",
                        code="ZIP_UNSAFE_PATH",
                        status_code=400,
                        details={"entry": entry["name"], "full_path_chars": full_path_chars, "limit": self.limits.max_full_path_chars},
                    )
                try:
                    parent_resolved = target.parent.resolve()
                    parent_resolved.relative_to(extracted_root)
                except ValueError as exc:
                    raise PackageError(f"zip entry escapes the extraction root: {entry['name']!r}", code="ZIP_UNSAFE_PATH", status_code=400, details={"entry": entry["name"]}) from exc
                if entry["is_dir"]:
                    try:
                        target.mkdir(parents=True, exist_ok=True)
                    except OSError as exc:
                        raise PackageError(
                            f"cannot create extracted directory for {entry['name']!r}: {exc}",
                            code="ZIP_EXTRACTION_FAILED",
                            status_code=400,
                            details={"entry": entry["name"]},
                        ) from exc
                    continue
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    sink = target.open("wb")
                except OSError as exc:
                    raise PackageError(
                        f"cannot create extracted file for {entry['name']!r}: {exc}",
                        code="ZIP_EXTRACTION_FAILED",
                        status_code=400,
                        details={"entry": entry["name"]},
                    ) from exc
                actual = 0
                try:
                    with archive.open(entry["info"]) as source, sink:
                        while True:
                            chunk = source.read(EXTRACT_CHUNK_BYTES)
                            if not chunk:
                                break
                            actual += len(chunk)
                            actual_total += len(chunk)
                            if actual > self.limits.max_entry_bytes or actual_total > self.limits.max_extracted_bytes:
                                raise PackageError(
                                    "zip extracted data exceeds configured size limits while reading",
                                    code="ZIP_EXTRACTED_TOO_LARGE",
                                    status_code=413,
                                    details={"limit_bytes": self.limits.max_extracted_bytes, "limit_entry_bytes": self.limits.max_entry_bytes},
                                )
                            try:
                                sink.write(chunk)
                            except OSError as exc:
                                raise PackageError(
                                    f"cannot write extracted data for {entry['name']!r}: {exc}",
                                    code="ZIP_EXTRACTION_FAILED",
                                    status_code=400,
                                    details={"entry": entry["name"]},
                                ) from exc
                except PackageError:
                    raise
                except RuntimeError as exc:
                    raise PackageError(f"zip entry could not be read (encrypted?): {entry['name']!r}: {exc}", code="ZIP_ENCRYPTED", status_code=400, details={"entry": entry["name"]}) from exc
                except NotImplementedError as exc:
                    raise PackageError(f"zip entry uses an unsupported compression method: {entry['name']!r}", code="ZIP_UNSUPPORTED_COMPRESSION", status_code=400, details={"entry": entry["name"]}) from exc
                except (zipfile.BadZipFile, EOFError, OSError, zlib.error, lzma.LZMAError) as exc:
                    # Corrupt deflate/lzma streams raise zlib.error / LZMAError, not BadZipFile;
                    # map them (and CRC/read errors) to the same structured integrity error.
                    raise PackageError(f"zip entry could not be read: {entry['name']!r}: {exc}", code="ZIP_INTEGRITY_ERROR", status_code=400, details={"entry": entry["name"]}) from exc
                if actual != int(entry["info"].file_size):
                    raise PackageError(
                        f"zip entry size mismatch after extraction: {entry['name']!r}",
                        code="ZIP_INTEGRITY_ERROR",
                        status_code=400,
                        details={"entry": entry["name"], "declared": int(entry["info"].file_size), "actual": actual},
                    )

            return {
                "entries": len(infos),
                "files": len(file_entries),
                "directories": len(parsed) - len(file_entries),
                "extracted_files": len(file_entries),
                "extracted_bytes": actual_total,
                "layout": layout,
                "single_root": single_root,
            }

    # ------------------------------------------------------------------ #
    # Required-content validation + organization cache
    # ------------------------------------------------------------------ #

    def _validate_extracted(
        self,
        extracted_dir: Path,
        organized_dir: Path,
        *,
        package_id: str,
        zip_stats: Mapping[str, Any],
        package_dir_name: str,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        del package_id, package_dir_name  # paths are recorded as package-relative names

        steps_path = extracted_dir / "steps.log"
        xml_dir = extracted_dir / "xml"
        app_dir = extracted_dir / "app"
        profile_path = extracted_dir / "device_profile.json"
        canonical_path = extracted_dir / "canonical.json"
        vc_path = extracted_dir / "vc" / "violation_checks.py"

        xml_files = sorted(path for path in xml_dir.rglob("*") if path.is_file() and path.suffix.lower() == ".xml") if xml_dir.is_dir() else []
        apk_files = sorted(path for path in app_dir.rglob("*") if path.is_file() and path.suffix.lower() == ".apk") if app_dir.is_dir() else []

        missing: list[dict[str, str]] = []
        if not steps_path.is_file():
            missing.append({"item": "steps.log", "code": "MISSING_STEPS_LOG"})
        if not xml_files:
            missing.append({"item": "xml/*.xml", "code": "MISSING_XML"})
        if not apk_files:
            missing.append({"item": "app/*.apk", "code": "MISSING_APK"})
        if not profile_path.is_file():
            missing.append({"item": "device_profile.json", "code": "MISSING_DEVICE_PROFILE"})
        if not canonical_path.is_file():
            missing.append({"item": "canonical.json", "code": "MISSING_CANONICAL"})
        if not vc_path.is_file():
            missing.append({"item": "vc/violation_checks.py", "code": "MISSING_VC_VIOLATION_CHECKS"})
        if missing:
            items = ", ".join(entry["item"] for entry in missing)
            raise PackageError(
                f"missing required package item(s): {items}",
                code=missing[0]["code"],
                status_code=422,
                details={"missing": missing},
            )

        steps_bytes = steps_path.read_bytes()
        if not steps_bytes:
            raise PackageError("steps.log is empty", code="EMPTY_STEPS_LOG", status_code=422)
        steps_sha = sha256_bytes(steps_bytes)

        # ---- device_profile.json: schema + recomputed profile_hash -------- #
        profile_raw = profile_path.read_bytes()
        profile_sha = sha256_bytes(profile_raw)
        try:
            profile = json.loads(profile_raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PackageError(f"device_profile.json is not valid UTF-8 JSON: {exc}", code="DEVICE_PROFILE_INVALID_JSON", status_code=422) from exc
        if not isinstance(profile, dict):
            raise PackageError("device_profile.json must be a JSON object", code="DEVICE_PROFILE_SCHEMA_INVALID", status_code=422)
        try:
            contract = json.loads(self.device_profile_contract_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PackageError(f"cannot load device-profile contract: {exc}", code="DEVICE_PROFILE_CONTRACT_ERROR", status_code=500) from exc
        try:
            schema_errors = contract_validation.validate_instance(profile, contract)
        except contract_validation.SchemaError as exc:
            raise PackageError(f"device-profile contract is invalid: {exc}", code="DEVICE_PROFILE_CONTRACT_ERROR", status_code=500) from exc
        if schema_errors:
            raise PackageError(
                f"device_profile.json violates device-profile-1 ({len(schema_errors)} error(s))",
                code="DEVICE_PROFILE_SCHEMA_INVALID",
                status_code=422,
                details={"errors": [{"path": error.path, "message": error.message, "keyword": error.keyword} for error in schema_errors[:20]]},
            )
        computed_hash = compute_profile_hash(profile)
        declared_hash = profile.get("profile_hash")
        if not isinstance(declared_hash, str) or declared_hash != computed_hash:
            raise PackageError(
                "device_profile.json profile_hash does not match the recomputed canonical profile hash",
                code="DEVICE_PROFILE_HASH_MISMATCH",
                status_code=422,
                details={"declared": declared_hash, "recomputed": computed_hash},
            )

        # ---- canonical.json: required fields ------------------------------ #
        canonical_raw = canonical_path.read_bytes()
        canonical_sha = sha256_bytes(canonical_raw)
        try:
            canonical = json.loads(canonical_raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PackageError(f"canonical.json is not valid UTF-8 JSON: {exc}", code="CANONICAL_INVALID_JSON", status_code=422) from exc
        if not isinstance(canonical, dict):
            raise PackageError("canonical.json must be a JSON object", code="CANONICAL_INVALID_JSON", status_code=422)
        canonical_missing: list[str] = []
        trace_id = canonical.get("trace_id")
        if not isinstance(trace_id, str) or not trace_id.strip():
            canonical_missing.append("trace_id")
        if not isinstance(canonical.get("package"), dict) or not canonical.get("package"):
            canonical_missing.append("package")
        if not isinstance(canonical.get("oracle_boundary"), dict) or not canonical.get("oracle_boundary"):
            canonical_missing.append("oracle_boundary")
        qualification_rule = canonical.get("qualification_rule")
        qualification_source = "top_level"
        if not (isinstance(qualification_rule, str) and qualification_rule.strip()):
            preconditions = canonical.get("preconditions_and_reset")
            if isinstance(preconditions, dict) and isinstance(preconditions.get("qualification_rule"), str) and preconditions["qualification_rule"].strip():
                qualification_rule = preconditions["qualification_rule"]
                qualification_source = "preconditions_and_reset.qualification_rule"
            else:
                canonical_missing.append("qualification_rule")
        if canonical_missing:
            raise PackageError(
                "canonical.json is missing required field(s): " + ", ".join(canonical_missing),
                code="CANONICAL_FIELD_MISSING",
                status_code=422,
                details={"missing": canonical_missing},
            )
        if not TRACE_ID_PATTERN.fullmatch(trace_id):
            raise PackageError(
                "canonical.json trace_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$",
                code="CANONICAL_TRACE_ID_INVALID",
                status_code=422,
                details={"trace_id": trace_id},
            )

        # ---- vc/violation_checks.py: hash only, never execute ------------- #
        vc_bytes = vc_path.read_bytes()
        if not vc_bytes:
            raise PackageError("vc/violation_checks.py is empty", code="EMPTY_VC_VIOLATION_CHECKS", status_code=422)
        vc_sha = sha256_bytes(vc_bytes)

        # ---- organize_trace into the package cache ------------------------ #
        organizer = self._organizer
        if organizer is None:
            try:
                from agentic_replayer.kea2_adapter import organize_trace as organizer
            except Exception as exc:  # pragma: no cover - import environment failure
                raise PackageError(
                    f"cannot import agentic_replayer.kea2_adapter.organize_trace: {exc}",
                    code="TRACE_ORGANIZER_UNAVAILABLE",
                    status_code=500,
                ) from exc
        try:
            report = organizer(extracted_dir, trace_id, organized_dir)
        except Exception as exc:  # Kea2AdapterError / TraceValidationError / OSError
            raise PackageError(
                f"trace organization failed: {exc}",
                code="TRACE_ORGANIZATION_FAILED",
                status_code=422,
                details={"error_type": type(exc).__name__, "message": str(exc)},
            ) from exc
        if not isinstance(report, dict):
            raise PackageError("trace organizer returned an invalid report", code="TRACE_ORGANIZATION_FAILED", status_code=422)

        normalized_path = organized_dir / "normalized.jsonl"
        source_map_path = organized_dir / "source_map.jsonl"
        organization_report_path = organized_dir / "organization_report.json"
        source_steps_path = organized_dir / "source.steps.log"
        for path in (normalized_path, source_map_path, organization_report_path):
            if not path.is_file():
                raise PackageError(
                    f"trace organization did not produce {path.name}",
                    code="TRACE_ORGANIZATION_FAILED",
                    status_code=422,
                    details={"missing": path.name},
                )
        normalized_sha = sha256_file(normalized_path)
        source_map_sha = sha256_file(source_map_path)
        report_sha = sha256_file(organization_report_path)
        source_steps_sha = sha256_file(source_steps_path) if source_steps_path.is_file() else steps_sha
        if normalized_sha != report.get("normalized_sha256") or source_map_sha != report.get("source_map_sha256"):
            raise PackageError(
                "organized normalized/source_map hashes do not match the organizer report",
                code="TRACE_ORGANIZATION_INCONSISTENT",
                status_code=500,
                details={
                    "normalized_expected": report.get("normalized_sha256"),
                    "normalized_actual": normalized_sha,
                    "source_map_expected": report.get("source_map_sha256"),
                    "source_map_actual": source_map_sha,
                },
            )

        # ---- stats -------------------------------------------------------- #
        extracted_files = 0
        extracted_dirs = 0
        extracted_bytes = 0
        xml_bytes = 0
        for path in extracted_dir.rglob("*"):
            if path.is_dir():
                extracted_dirs += 1
            elif path.is_file():
                extracted_files += 1
                size = path.stat().st_size
                extracted_bytes += size
        for path in xml_files:
            xml_bytes += path.stat().st_size
        apks: list[dict[str, Any]] = []
        apk_bytes = 0
        for path in apk_files:
            size = path.stat().st_size
            apk_bytes += size
            apks.append({"path": path.relative_to(extracted_dir).as_posix(), "bytes": size, "sha256": sha256_file(path)})

        report_xml = report.get("xml_captures") or {}
        p0_compile = report.get("p0_compile") if isinstance(report.get("p0_compile"), dict) else None
        checks = [
            {"id": "zip_safety", "status": "PASS", "detail": "paths, symlinks, duplicates, entry count and compression ratio checked"},
            {"id": "zip_limits", "status": "PASS", "detail": "upload/extracted/entry size limits enforced"},
            {"id": "required_files", "status": "PASS", "detail": "steps.log, xml/*.xml, app/*.apk, device_profile.json, canonical.json, vc/violation_checks.py present"},
            {"id": "device_profile", "status": "PASS", "detail": "device-profile-1 schema valid; profile_hash recomputed and matched"},
            {"id": "canonical", "status": "PASS", "detail": f"trace_id/package/oracle_boundary/qualification_rule present (qualification_rule from {qualification_source})"},
            {"id": "vc_violation_checks", "status": "PASS", "detail": "present and non-empty; sha256 recorded; NOT executed"},
            {"id": "trace_organization", "status": "PASS", "detail": f"organize_trace produced {report.get('events')} events; normalized/source_map hashes recorded"},
        ]
        validation = {
            "valid": True,
            "status": "PASS",
            "checks": checks,
            "errors": [],
            "trace_id": trace_id,
            "device_profile_hash": computed_hash,
            "canonical_sha256": canonical_sha,
            "canonical_required_fields": ["trace_id", "package", "oracle_boundary", "qualification_rule"],
            "qualification_rule_source": qualification_source,
            "qualification_rule": qualification_rule,
            "vc_violation_checks_sha256": vc_sha,
            "vc_violation_checks_executed": False,
            "normalized_sha256": normalized_sha,
            "source_map_sha256": source_map_sha,
            "organization_report_sha256": report_sha,
            "events": report.get("events"),
            "event_types": report.get("event_types"),
            "gui_actions": report.get("gui_actions"),
            "xml_captures": {
                "monkey_event_level_mappings": report_xml.get("monkey_event_level_mappings"),
                "pbt_rounds": report_xml.get("pbt_rounds"),
                "script_boundary_contexts": report_xml.get("script_boundary_contexts"),
                "script_event_level_xml": report_xml.get("script_event_level_xml"),
                "unresolved_count": len(report_xml.get("unresolved") or []),
                "unresolved": report_xml.get("unresolved") or [],
            },
            "p0_compile": p0_compile,
            "lossless_checks_passed": bool(report.get("lossless_checks_passed")),
            "zip": zip_stats,
        }
        files_info = {
            "zip": {
                "entries": zip_stats.get("entries"),
                "files": zip_stats.get("files"),
                "directories": zip_stats.get("directories"),
                "layout": zip_stats.get("layout"),
                "extracted_bytes": zip_stats.get("extracted_bytes"),
            },
            "extracted": {"file_count": extracted_files, "dir_count": extracted_dirs, "bytes": extracted_bytes},
            "steps_log": {"path": "steps.log", "bytes": len(steps_bytes), "sha256": steps_sha},
            "xml": {"count": len(xml_files), "bytes": xml_bytes},
            "app": {"apk_count": len(apk_files), "apk_bytes": apk_bytes, "apks": apks},
            "device_profile": {"path": "device_profile.json", "bytes": len(profile_raw), "sha256": profile_sha, "profile_hash": computed_hash},
            "canonical": {"path": "canonical.json", "bytes": len(canonical_raw), "sha256": canonical_sha},
            "vc_violation_checks": {"path": "vc/violation_checks.py", "bytes": len(vc_bytes), "sha256": vc_sha, "executed": False},
            "layout": zip_stats.get("layout"),
        }
        organized_info = {
            "dir": "organized",
            "normalized": {"path": "organized/normalized.jsonl", "bytes": normalized_path.stat().st_size, "sha256": normalized_sha},
            "source_map": {"path": "organized/source_map.jsonl", "bytes": source_map_path.stat().st_size, "sha256": source_map_sha},
            "organization_report": {"path": "organized/organization_report.json", "bytes": organization_report_path.stat().st_size, "sha256": report_sha},
            "source_steps_log": {
                "path": "organized/source.steps.log",
                "bytes": source_steps_path.stat().st_size if source_steps_path.is_file() else None,
                "sha256": source_steps_sha,
            },
        }
        return validation, files_info, organized_info
