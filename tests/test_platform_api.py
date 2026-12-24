"""Tests for the LT-WO-08 local FastAPI backend and run service.

Run under the Python 3.9 interpreter that has FastAPI/uvicorn/httpx:

    py -3.9 -m unittest tests.test_platform_api -v

On interpreters without FastAPI (for example the bundled Python 3.12 used for
the rest of the offline suite) the pure ``RunService`` tests still run and the
HTTP tests are skipped with an explicit reason.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import re
import shutil
import stat
import sys
import tempfile
import time
import unittest
import warnings
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import package_store  # noqa: E402
import run_service  # noqa: E402
from package_store import PackageLimits, compute_profile_hash  # noqa: E402
from reducer import MockTargetRoundAdapter, StubAdapter  # noqa: E402
from run_service import (  # noqa: E402
    REQUIRED_RUN_FILES,
    RUN_ID_PATTERN,
    CreateRunInput,
    RunService,
    RunServiceError,
)

try:
    from fastapi.testclient import TestClient

    import api as api_module

    FASTAPI_AVAILABLE = True
    FASTAPI_IMPORT_ERROR = None
except Exception as exc:  # pragma: no cover - depends on interpreter
    TestClient = None  # type: ignore[assignment]
    api_module = None  # type: ignore[assignment]
    FASTAPI_AVAILABLE = False
    FASTAPI_IMPORT_ERROR = exc


TRACE_ID = "wiki_rename102_v2"
KNOWN_GRAPH_SHA256 = "4121c5f2518b34fab71a60761ecea0231f89a0c8e901ae7fd01c9ed3e520db3d"
REQUIRED_STATES = ["UPLOADED", "NORMALIZED", "REDUCED", "VALIDATED"]
RESERVED_STATES = ["QUEUED", "REPLAYING", "VERDICT"]


def eid(line: int) -> str:
    return f"{TRACE_ID}-line-{line:06d}"


class _RaisingAdapter(StubAdapter):
    """Test-only mock adapter that raises during generation (pipeline-error audit test)."""

    def __init__(self) -> None:
        super().__init__("unused")
        self.name = "raising-test-stub"
        self.model = "raising-test-stub-v1"

    def generate(self, prompt: str, *, context: Any) -> str:
        raise RuntimeError("injected adapter failure for pipeline-error audit test")


def _snapshot_web_dist(destination: Path, *, attempts: int = 60, delay: float = 0.25) -> bool:
    """Copy the current web/dist to a temp snapshot.

    The frontend teammate may rebuild web/dist concurrently; tests must exercise the
    static mount against a stable snapshot of the real build instead of racing a
    rebuild.  Copy only when index.html and every asset referenced by it are present.
    """

    source = ROOT / "web" / "dist"
    for _ in range(attempts):
        if (source / "index.html").is_file():
            if destination.exists():
                shutil.rmtree(destination, ignore_errors=True)
            try:
                shutil.copytree(source, destination)
            except (FileNotFoundError, shutil.Error):
                shutil.rmtree(destination, ignore_errors=True)
            else:
                index_path = destination / "index.html"
                if index_path.is_file():
                    text = index_path.read_text(encoding="utf-8")
                    references = re.findall(r'(?:src|href)="(/assets/[^"]+)"', text)
                    if references and all((destination / ref.lstrip("/")).is_file() for ref in references):
                        return True
        time.sleep(delay)
    return False


def _http_detail(response: Any) -> dict:
    payload = response.json()
    return payload.get("detail", payload) if isinstance(payload, dict) else payload


# --------------------------------------------------------------------------- #
# Synthetic uploaded-package fixtures (all offline, small, never executed)
# --------------------------------------------------------------------------- #

SYNTH_TRACE_ID = "pkg_synth_v1"
REAL_PACKAGE_STEPS_SHA256 = "7bc19cafc4656f84b32206fe6c2c93640b18a6fe5a96aa2384428984e3476e2a"


def _synthetic_events() -> list[dict[str, Any]]:
    def raw_event(event_type: str, time_value: str, step: int, info: dict[str, Any], screenshot: str) -> dict[str, Any]:
        return {
            "Type": event_type,
            "MonkeyStepsCount": step,
            "Time": time_value,
            "Info": json.dumps(info, ensure_ascii=False),
            "Screenshot": screenshot,
        }

    return [
        raw_event(
            "Monkey",
            "2026-10-08 00:00:00.500",
            1,
            {
                "act": "CLICK",
                "text": "",
                "widget": json.dumps(
                    {
                        "bounds": "[0,0][10,10]",
                        "class": "android.widget.Button",
                        "content-desc": "",
                        "resource-id": "create",
                        "text": "Create",
                    }
                ),
            },
            "one.png",
        ),
        raw_event("ScriptInfo", "2026-10-08 00:00:01.100", 1, {"propName": "Demo.test", "startStepsCount": 1, "state": "start"}, "start.png"),
        raw_event("Script", "2026-10-08 00:00:02.000", 1, {"jsonrpc": "2.0", "id": 1, "method": "click", "params": [1, 2]}, "click.png"),
        raw_event(
            "Script",
            "2026-10-08 00:00:03.000",
            1,
            {"jsonrpc": "2.0", "id": 1, "method": "setText", "params": [{"resourceId": "title"}, "f}&(<%xW"]},
            "text.png",
        ),
        raw_event("ScriptInfo", "2026-10-08 00:00:04.500", 1, {"propName": "Demo.test", "startStepsCount": 1, "state": "fail"}, "fail.png"),
        raw_event("Monkey", "2026-10-08 00:00:05.500", 2, {"act": "BACK", "text": "", "widget": ""}, "two.png"),
    ]


def _synthetic_profile() -> dict[str, Any]:
    profile: dict[str, Any] = {
        "schema_version": "device-profile-1",
        "device_type": "avd",
        "avd_name": "Pixel_9",
        "image_id": "system-images;android-36;google_apis_playstore;x86_64",
        "manufacturer": "Google",
        "model": "sdk_gphone64_x86_64",
        "build_fingerprint": "google/sdk_gphone64_x86_64/emu64xa:16/BE2A.250530.026.D1/13818094:user/release-keys",
        "android_release": "16",
        "sdk_int": 36,
        "abi": "x86_64",
        "width": 1080,
        "height": 2424,
        "density": 420,
        "locale": "en-US",
        "font_scale": 1.0,
        "snapshot_name": None,
        "timezone": "GMT",
        "rotation": 0,
        "emulator_flags": ["-no-window"],
        "device_serial": "emulator-5554",
        "captured_at": "2026-12-17T00:00:00Z",
        "notes": "synthetic offline package fixture",
    }
    profile["profile_hash"] = compute_profile_hash(profile)
    return profile


def _synthetic_canonical(trace_id: str = SYNTH_TRACE_ID, *, steps_sha256: str | None = None) -> dict[str, Any]:
    canonical: dict[str, Any] = {
        "schema": "ar-canonical-trace-registration-1",
        "trace_id": trace_id,
        "package": {"directory": "uploaded-package"},
        "target": {
            "app_package": "org.wikipedia.alpha",
            "app_version_name": "2.7.50550-alpha-2025-11-17",
            "app_version_code": "50550",
            "property": "Synthetic.test",
            "violation": "Synthetic violation fixture for offline package tests.",
            "recorded_failing_inputs": [":xXL<2+-", "f}&(<%xW"],
            "third_round_source_line_1based": 4,
            "third_round_fail_boundary_line_1based": 5,
            "third_round_monkey_steps_count": 1,
        },
        "oracle_boundary": {"independent_oracle_status": "NOT_IMPLEMENTED", "reason": "synthetic fixture"},
        "qualification_rule": "Synthetic test qualification rule (offline fixture).",
    }
    if steps_sha256:
        canonical["package"]["steps_sha256"] = steps_sha256
    return canonical


def _synthetic_package_files(trace_id: str = SYNTH_TRACE_ID) -> dict[str, bytes]:
    """Return a complete, valid synthetic trace package (flat layout)."""

    events = _synthetic_events()
    steps_bytes = "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events).encode("utf-8")
    files: dict[str, bytes] = {"steps.log": steps_bytes}
    for event in events:
        files[f"screenshots/{event['Screenshot']}"] = b"offline synthetic screenshot placeholder"
    captures = [
        ("0-080000000-00001.xml", "initial"),
        ("1-080001000-00002.xml", "before-pbt"),
        ("1-080005000-00003.xml", "after-pbt"),
        ("2-080006000-00004.xml", "monkey-two"),
    ]
    for name, content in captures:
        files[f"xml/{name}"] = f"<hierarchy><node text='{content}'/></hierarchy>".encode("utf-8")
    for step in (0, 1, 2):
        matching = [item for item in captures if item[0].startswith(f"{step}-")]
        content = matching[-1][1]
        files[f"xml/{step}.xml"] = f"<hierarchy><node text='{content}'/></hierarchy>".encode("utf-8")
    profile = _synthetic_profile()
    files["device_profile.json"] = (json.dumps(profile, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    canonical = _synthetic_canonical(trace_id, steps_sha256=hashlib.sha256(steps_bytes).hexdigest())
    files["canonical.json"] = (json.dumps(canonical, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    files["app/org.wikipedia.alpha-2.7.50550-alpha-2025-11-17.apk"] = b"PK\x03\x04synthetic-apk-fixture-never-installed"
    # Deliberately raises if anyone executes it; upload validation must only hash it.
    files["vc/violation_checks.py"] = b"raise SystemExit('vc/violation_checks.py must never be executed during upload')\n"
    return files


def _zip_from_files(
    files: dict[str, bytes],
    *,
    root_folder: str | None = None,
    extra: list[tuple[Any, bytes]] | None = None,
    compress: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(buffer, "w", compress) as archive:
            if root_folder:
                archive.writestr(root_folder.rstrip("/") + "/", b"")
            for relative, data in files.items():
                name = f"{root_folder.rstrip('/')}/{relative}" if root_folder else relative
                archive.writestr(name, data)
            for item, data in extra or []:
                if isinstance(item, zipfile.ZipInfo):
                    archive.writestr(item, data)
                else:
                    # Construct via ZipInfo and set the raw name afterwards so literal
                    # backslashes / leading slashes survive into the archive header.
                    info = zipfile.ZipInfo("placeholder-extra")
                    info.filename = item
                    info.compress_type = compress
                    archive.writestr(info, data)
    return buffer.getvalue()


def _symlink_entry(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name)
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    return info


def _corrupt_deflate_entry(zip_bytes: bytes, target_name: str) -> bytes:
    """Flip the first compressed byte of one deflated entry, preserving the central directory.

    This makes zlib fail while decompressing (before CRC verification), exercising the
    corrupt-deflate-stream error path.
    """

    data = bytearray(zip_bytes)
    wanted = target_name.encode("utf-8")
    offset = data.find(b"PK\x03\x04")
    while offset != -1:
        name_len = int.from_bytes(data[offset + 26 : offset + 28], "little")
        extra_len = int.from_bytes(data[offset + 28 : offset + 30], "little")
        name = bytes(data[offset + 30 : offset + 30 + name_len])
        if name == wanted:
            data_start = offset + 30 + name_len + extra_len
            data[data_start] ^= 0xFF
            return bytes(data)
        offset = data.find(b"PK\x03\x04", offset + 4)
    raise AssertionError(f"zip entry not found for corruption: {target_name}")


class RunServiceUnitTests(unittest.TestCase):
    """Pure run-service tests (no FastAPI required; run on 3.9 and 3.12)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        # LT-WO-15C: close services (releasing the runs_root OS lock file) before
        # the temp directory is removed; cleanup callbacks run LIFO.
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.runs_root = self.tmp / "runs"
        self.uploads_root = self.tmp / "uploads"
        # Test-only dependency injection: the platform no longer exposes/defaults to
        # mock, but these legacy pipeline tests inject the deterministic stub adapter
        # directly into RunService and omit reduction_adapter to exercise old fixtures.
        self.service = RunService(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        self.addCleanup(self.service.close)

    def tearDown(self) -> None:
        pass

    def test_create_run_writes_required_files_and_state_machine(self) -> None:
        detail = self.service.create_run(CreateRunInput(run_id="svc-ok-001", note="unit test"))
        self.assertEqual(detail["run_id"], "svc-ok-001")
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertEqual(detail["status"], "ok")
        self.assertEqual([item["state"] for item in detail["state_history"]], REQUIRED_STATES)
        self.assertFalse(detail["reserved_states_entered"])
        self.assertEqual(detail["reserved_states"], RESERVED_STATES)
        self.assertTrue(detail["offline_only"])
        self.assertTrue(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertFalse(detail["device_started"])
        self.assertFalse(detail["replay_started"])
        self.assertEqual(detail["source"], "server_sample")
        self.assertIsNone(detail["package_id"])
        self.assertIsNone(detail["device_profile_hash"])
        self.assertEqual(detail["normalized_sha256"], "21bf1d6d5677ac414a436b7392014d14162c9dea3e40fa70fec01d274a1f8390")
        self.assertEqual(detail["source_map_sha256"], "6964e2261ea37ccb44a102bd9e48f87880223981871bb6a339c98a94440a25a1")

        run_dir = self.runs_root / "svc-ok-001"
        self.assertEqual(set(path.name for path in run_dir.iterdir()), set(REQUIRED_RUN_FILES))
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], run_service.RUN_MANIFEST_SCHEMA)
        self.assertEqual(manifest["state"], "VALIDATED")
        self.assertEqual([item["state"] for item in manifest["state_history"]], REQUIRED_STATES)
        self.assertFalse(manifest["reserved_states_entered"])
        self.assertEqual(manifest["source"], "server_sample")
        self.assertIsNone(manifest["package_id"])
        self.assertIsNone(manifest["device_profile_hash"])
        self.assertEqual(manifest["normalized_sha256"], "21bf1d6d5677ac414a436b7392014d14162c9dea3e40fa70fec01d274a1f8390")
        self.assertEqual(manifest["source_map_sha256"], "6964e2261ea37ccb44a102bd9e48f87880223981871bb6a339c98a94440a25a1")
        self.assertEqual(manifest["replay"]["status"], "NOT_STARTED")
        self.assertEqual(manifest["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(manifest["replay"]["target_reproduced"])
        self.assertIsNone(manifest["replay"]["execution_status"])
        self.assertTrue(manifest["candidate"]["mock"])
        self.assertEqual(manifest["candidate"]["adapter"]["name"], "mock-target-round")
        self.assertEqual(manifest["candidate"]["keep_count"], 6)
        self.assertEqual(manifest["candidate"]["keep_event_ids"], [eid(line) for line in range(33, 39)])
        self.assertTrue(manifest["validation"]["valid"])
        self.assertEqual(manifest["validation"]["error_codes"], [])
        self.assertEqual(manifest["graph"]["sha256"], KNOWN_GRAPH_SHA256)
        self.assertTrue(manifest["graph"]["schema_valid"])
        self.assertEqual(manifest["graph"]["business_assertions_total"], 13)
        self.assertEqual(manifest["graph"]["business_assertions_passed"], 13)
        self.assertEqual(manifest["graph"]["summary"]["node_count"], 12)
        self.assertEqual(manifest["graph"]["summary"]["edge_count"], 17)
        self.assertEqual(manifest["graph"]["summary"]["self_loop_count"], 3)

        # Reserved states are documented but never entered.
        for item in manifest["state_history"]:
            self.assertNotIn(item["state"], RESERVED_STATES)

        result = self.service.get_result("svc-ok-001")
        self.assertEqual(result["schema"], run_service.OFFLINE_RESULT_SCHEMA)
        self.assertFalse(result["is_replay_result"])
        self.assertEqual(result["result_kind"], "offline-reduction-only")
        self.assertTrue(result["result_ready"])
        self.assertEqual(result["replay"]["status"], "NOT_STARTED")
        self.assertIsNone(result["replay"]["target_reproduced"])
        self.assertEqual(result["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertTrue(result["validation"]["valid"])
        self.assertTrue(result["candidate_keep"]["mock_run"])
        self.assertEqual(result["candidate_keep"]["keep"], [eid(line) for line in range(33, 39)])

    def test_persistence_list_and_new_service_instance(self) -> None:
        self.service.create_run(CreateRunInput(run_id="svc-persist-001"))
        # Fresh service instance reading the same runs root (simulates process/browser refresh).
        # LT-WO-15C: a second writer is only allowed after the first releases its OS lock
        # (real restart/process exit); explicit handoff keeps this persistence test valid.
        self.service.release_runs_root_lock()
        fresh = RunService(runs_root=self.runs_root, uploads_root=self.uploads_root)
        self.addCleanup(fresh.close)
        runs = fresh.list_runs()
        self.assertEqual([item["run_id"] for item in runs], ["svc-persist-001"])
        self.assertEqual(runs[0]["state"], "VALIDATED")
        self.assertEqual(runs[0]["status"], "ok")
        self.assertEqual(runs[0]["graph"]["node_count"], 12)
        self.assertEqual(runs[0]["graph"]["edge_count"], 17)
        self.assertEqual(runs[0]["candidate"]["keep_count"], 6)
        self.assertTrue(runs[0]["validation"]["valid"])
        detail = fresh.get_run("svc-persist-001")
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertIn("graph.json", {item["path"] for item in detail["artifacts"]})
        self.assertEqual(len(detail["artifacts"]), len(REQUIRED_RUN_FILES))

    def test_duplicate_run_id_is_rejected_without_overwrite(self) -> None:
        self.service.create_run(CreateRunInput(run_id="svc-dup-001"))
        run_dir = self.runs_root / "svc-dup-001"
        graph_before = (run_dir / "graph.json").read_bytes()
        manifest_before = (run_dir / "manifest.json").read_bytes()
        with self.assertRaises(RunServiceError) as caught:
            self.service.create_run(CreateRunInput(run_id="svc-dup-001"))
        self.assertEqual(caught.exception.code, "RUN_ID_EXISTS")
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual((run_dir / "graph.json").read_bytes(), graph_before)
        self.assertEqual((run_dir / "manifest.json").read_bytes(), manifest_before)

    def test_validation_failure_stays_at_reduced_and_never_fakes_validated(self) -> None:
        # Test-only mock stub returns an out-of-order keep list so the deterministic
        # validator fails; the run must stop at REDUCED and never claim VALIDATED.
        raw = json.dumps({"keep": [eid(36), eid(33), eid(38)], "rationale": "stub out-of-order fixture"})
        self.service.release_runs_root_lock()
        service = RunService(runs_root=self.runs_root, uploads_root=self.uploads_root, reduction_adapter=StubAdapter(raw))
        self.addCleanup(service.close)
        detail = service.create_run(CreateRunInput(run_id="svc-invalid-order-001"))
        self.assertEqual(detail["state"], "REDUCED")
        self.assertEqual(detail["status"], "validation_failed")
        self.assertEqual([item["state"] for item in detail["state_history"]], ["UPLOADED", "NORMALIZED", "REDUCED"])
        self.assertFalse(detail["reserved_states_entered"])
        self.assertFalse(detail["validation"]["valid"])
        self.assertIn("KEEP_OUT_OF_ORDER", detail["validation"]["error_codes"])
        result = service.get_result("svc-invalid-order-001")
        self.assertFalse(result["result_ready"])
        self.assertFalse(result["validation"]["valid"])
        manifest = json.loads((self.runs_root / "svc-invalid-order-001" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["state"], "REDUCED")
        self.assertEqual(manifest["status"], "validation_failed")
        self.assertEqual(manifest["errors"][0]["stage"], "validation")
        self.assertNotIn("VALIDATED", [item["state"] for item in manifest["state_history"]])
        for item in manifest["state_history"]:
            self.assertNotIn(item["state"], RESERVED_STATES)

    def test_input_validation_and_artifact_path_safety(self) -> None:
        for bad_run_id in ("../escape", "bad id", "a/b", "NUL", "NUL.txt", "CON.txt", "COM1.log", "foo."):
            with self.subTest(run_id=bad_run_id):
                with self.assertRaises(RunServiceError) as caught:
                    self.service.create_run(CreateRunInput(run_id=bad_run_id))
                self.assertEqual(caught.exception.code, "INVALID_RUN_ID")
                self.assertEqual(caught.exception.status_code, 422)
        self.assertFalse(self.runs_root.exists() and any(self.runs_root.iterdir()), "rejected run_ids must not create run directories")
        with self.assertRaises(RunServiceError) as caught:
            self.service.create_run(CreateRunInput(run_id="svc-trace-001", trace_id="other_trace"))
        self.assertEqual(caught.exception.code, "TRACE_NOT_SUPPORTED")
        self.assertEqual(caught.exception.status_code, 400)
        with self.assertRaises(RunServiceError) as caught:
            self.service.create_run(CreateRunInput(run_id="svc-anchor-001", anchors=["does-not-exist"]))
        self.assertEqual(caught.exception.code, "ANCHOR_UNKNOWN")
        self.assertEqual(caught.exception.status_code, 422)

        self.service.create_run(CreateRunInput(run_id="svc-safe-001"))
        runs_root = self.runs_root
        decoy = runs_root / "outside_secret.txt"
        decoy.write_text("TOP-SECRET-OUTSIDE", encoding="utf-8")

        good = self.service.resolve_artifact_path("svc-safe-001", "graph.json")
        self.assertEqual(good.name, "graph.json")
        good_manifest = self.service.resolve_artifact_path("svc-safe-001", "manifest.json")
        self.assertEqual(good_manifest.name, "manifest.json")

        bad_paths = [
            "../outside_secret.txt",
            "..\\outside_secret.txt",
            "sub/../../outside_secret.txt",
            "/etc/passwd",
            "C:\\Windows\\win.ini",
            "C:/Windows/win.ini",
            "",
            ".",
            "..",
            "a//b.json",
            "graph.json/..",
            "nul\x00.json",
        ]
        for bad in bad_paths:
            with self.subTest(path=bad):
                with self.assertRaises(RunServiceError) as caught:
                    self.service.resolve_artifact_path("svc-safe-001", bad)
                self.assertIn(caught.exception.code, {"INVALID_ARTIFACT_PATH", "ARTIFACT_NOT_FOUND"})
                self.assertIn(caught.exception.status_code, {400, 404})

        with self.assertRaises(RunServiceError) as caught:
            self.service.resolve_artifact_path("svc-safe-001", "missing-file.json")
        self.assertEqual(caught.exception.code, "ARTIFACT_NOT_FOUND")
        self.assertEqual(caught.exception.status_code, 404)
        with self.assertRaises(RunServiceError) as caught:
            self.service.resolve_artifact_path("no-such-run", "graph.json")
        self.assertEqual(caught.exception.code, "RUN_NOT_FOUND")
        self.assertEqual(caught.exception.status_code, 404)

    def test_auto_generated_run_id_and_supported_traces(self) -> None:
        detail = self.service.create_run(CreateRunInput())
        run_id = detail["run_id"]
        self.assertRegex(run_id, RUN_ID_PATTERN)
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertTrue((self.runs_root / run_id / "graph.json").is_file())
        self.assertEqual(self.service.supported_traces(), [TRACE_ID])
        self.assertEqual(self.service.create_run(CreateRunInput(run_id="svc-default-001", trace_id=TRACE_ID))["state"], "VALIDATED")

    def test_manifest_flag_and_source_helpers_legacy_defaults(self) -> None:
        flags = RunService._manifest_flags({})
        self.assertEqual(
            flags,
            {
                "offline_only": True,
                "mock": True,
                "real_model_called": False,
                "device_started": False,
                "replay_started": False,
                "reserved_states_entered": False,
            },
        )
        source = RunService._manifest_source({})
        self.assertEqual(source["source"], "server_sample")
        self.assertIsNone(source["package_id"])
        self.assertIsNone(source["package_sha256"])
        self.assertIsNone(source["device_profile_hash"])
        self.assertIsNone(source["normalized_sha256"])
        self.assertIsNone(source["source_map_sha256"])
        self.assertEqual(RunService._manifest_reserved_states({}), RESERVED_STATES)

        flags = RunService._manifest_flags(
            {
                "offline_only": False,
                "mock": False,
                "real_model_called": True,
                "device_started": True,
                "replay_started": True,
                "reserved_states_entered": True,
            }
        )
        self.assertEqual(
            flags,
            {
                "offline_only": False,
                "mock": False,
                "real_model_called": True,
                "device_started": True,
                "replay_started": True,
                "reserved_states_entered": True,
            },
        )
        source = RunService._manifest_source(
            {
                "source": "uploaded_package",
                "package_id": "pkg_0123456789abcdef",
                "package_sha256": "a" * 64,
                "device_profile_hash": "b" * 64,
                "normalized_sha256": "c" * 64,
                "source_map_sha256": "d" * 64,
            }
        )
        self.assertEqual(source["source"], "uploaded_package")
        self.assertEqual(source["package_id"], "pkg_0123456789abcdef")
        self.assertEqual(source["package_sha256"], "a" * 64)
        self.assertEqual(source["device_profile_hash"], "b" * 64)

    def test_profile_hash_algorithm_matches_contract(self) -> None:
        profile = _synthetic_profile()
        self.assertEqual(profile["profile_hash"], compute_profile_hash(profile))
        self.assertRegex(profile["profile_hash"], r"^[0-9a-f]{64}$")
        # profile_hash itself is excluded from the hashed payload.
        altered = dict(profile)
        altered["profile_hash"] = "f" * 64
        self.assertEqual(compute_profile_hash(altered), profile["profile_hash"])
        altered["notes"] = "changed notes must change the hash"
        self.assertNotEqual(compute_profile_hash(altered), profile["profile_hash"])

    def test_backend_api_modules_have_no_network_or_model_client_imports(self) -> None:
        forbidden_imports = {"requests", "httpx", "urllib3", "socket", "aiohttp", "openai", "anthropic", "dotenv", "subprocess", "google"}
        forbidden_modules = {"urllib.request"}
        forbidden_substrings = ("os.environ", "getenv", "load_dotenv", "API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
        for filename in ("platform/backend/run_service.py", "platform/backend/package_store.py", "platform/backend/api.py"):
            source = (ROOT / filename).read_text(encoding="utf-8")
            tree = ast.parse(source, filename=filename)
            modules: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules.add(node.module)
            top_levels = {module.split(".")[0] for module in modules}
            self.assertFalse(top_levels & forbidden_imports, f"{filename} imports forbidden modules: {sorted(top_levels & forbidden_imports)}")
            self.assertFalse(modules & forbidden_modules, f"{filename} imports forbidden modules: {sorted(modules & forbidden_modules)}")
            for needle in forbidden_substrings:
                self.assertNotIn(needle, source, f"{filename} contains forbidden token {needle!r}")


@unittest.skipUnless(FASTAPI_AVAILABLE, f"FastAPI/httpx not installed in this interpreter (use py -3.9): {FASTAPI_IMPORT_ERROR}")
class ApiHttpTests(unittest.TestCase):
    """HTTP-level tests through FastAPI TestClient (run under Python 3.9)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.runs_root = cls.tmp / "runs"
        cls.web_snapshot = cls.tmp / "web_dist_snapshot"
        cls.uploads_root = cls.tmp / "uploads"
        if not _snapshot_web_dist(cls.web_snapshot):
            raise RuntimeError("could not snapshot web/dist (missing index.html or referenced assets after retries)")
        # The HTTP fixture app mounts a stable snapshot of the real web/dist so a
        # concurrent frontend rebuild cannot race these backend tests.  Default
        # configuration (web_dist omitted) still mounts the real web/dist (asserted
        # below); the module-level api_module.app is a lazy default writer proxy.
        cls.app = api_module.create_app(
            runs_root=cls.runs_root,
            uploads_root=cls.uploads_root,
            web_dist=cls.web_snapshot,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        cls.client = TestClient(cls.app)
        cls.health = cls.client.get("/api/health")
        cls.ok_response = cls.client.post("/api/runs", json={"run_id": "api-ok-001", "note": "api smoke fixture"})
        cls.ok_detail = cls.ok_response.json() if cls.ok_response.status_code == 201 else {}

    @classmethod
    def tearDownClass(cls) -> None:
        # LT-WO-15C: release the class writer lock before removing the temp tree.
        cls.app.state.service.close()
        cls._tmp.cleanup()

    def _fresh_client(self, **kwargs: Any) -> Any:
        # LT-WO-15C: simulate a real app restart on the same runs_root by releasing
        # the current writer lock first; when the test ends, close the temporary
        # app and restore the class writer lock so subsequent tests keep one writer.
        for service in getattr(self, "_lt15c_temp_services", []):
            service.close()
        self.app.state.service.release_runs_root_lock()
        kwargs.setdefault("web_dist", self.web_snapshot)
        kwargs.setdefault("uploads_root", self.uploads_root)
        if "service" not in kwargs and "reduction_adapter" not in kwargs:
            kwargs["reduction_adapter"] = MockTargetRoundAdapter()
        app = api_module.create_app(runs_root=self.runs_root, **kwargs)
        services = getattr(self, "_lt15c_temp_services", [])
        services.append(app.state.service)
        self._lt15c_temp_services = services
        if not getattr(self, "_lt15c_restore_registered", False):
            self.addCleanup(self._restore_class_lock)
            self._lt15c_restore_registered = True
        return TestClient(app)

    def _restore_class_lock(self) -> None:
        for service in reversed(getattr(self, "_lt15c_temp_services", [])):
            service.close()
        self._lt15c_temp_services = []
        try:
            self.app.state.service.acquire_runs_root_lock()
        except RunServiceError as exc:  # pragma: no cover - fixture invariant
            self.fail(f"could not restore class runs_root writer lock: {exc}")

    def _extra_writer(self, service: RunService) -> None:
        """Register an extra writer on the class runs_root and restore the class lock after the test."""

        self.app.state.service.release_runs_root_lock()
        self.addCleanup(self._restore_after_extra_writer, service)

    def _restore_after_extra_writer(self, service: RunService) -> None:
        try:
            service.close()
        finally:
            try:
                self.app.state.service.acquire_runs_root_lock()
            except RunServiceError as exc:  # pragma: no cover - fixture invariant
                self.fail(f"could not restore class runs_root writer lock: {exc}")

    # ---- health / metadata ---------------------------------------------- #

    def test_health_reports_versions_binding_and_offline_flags(self) -> None:
        self.assertEqual(self.health.status_code, 200)
        body = self.health.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["service"], "llm-tr-backend")
        self.assertEqual(body["api_schema"], "llm-tr-api-1")
        self.assertEqual(body["bind"]["host"], "127.0.0.1")
        self.assertEqual(body["bind"]["port"], 8000)
        self.assertTrue(body["bind"]["host_locked"])
        self.assertEqual(body["python"], sys.version.split()[0])
        for key in ("fastapi", "pydantic", "starlette", "uvicorn"):
            self.assertIn(key, body)
            self.assertNotEqual(body[key], "unknown")
        self.assertTrue(body["offline_only"])
        self.assertTrue(body["mock_only"])
        self.assertFalse(body["real_model_called"])
        self.assertFalse(body["device_adapter"])
        self.assertEqual(body["supported_traces"], [TRACE_ID])
        self.assertEqual(body["offline_progress_states"], REQUIRED_STATES)
        self.assertEqual(body["reserved_states"], RESERVED_STATES)
        self.assertEqual(body["adapter"], "mock")
        self.assertTrue(body["web_dist_mounted"])
        self.assertIn("GET /api/health", body["endpoints"])

    def test_binding_policy_cannot_be_overridden_to_any_interface(self) -> None:
        self.assertEqual(api_module.BIND_HOST, "127.0.0.1")
        self.assertEqual(api_module.BIND_PORT, 8000)
        parser = api_module._build_arg_parser()
        args = parser.parse_args([])
        self.assertEqual(args.port, 8000)
        self.assertFalse(hasattr(args, "host"))
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit):
                parser.parse_args(["--host", "0.0.0.0"])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(api_module.run_server(port=0), 2)
            self.assertEqual(api_module.run_server(port=70000), 2)

    # ---- create / query / result / artifacts ----------------------------- #

    def test_create_run_returns_validated_offline_run_and_artifacts(self) -> None:
        self.assertEqual(self.ok_response.status_code, 201, self.ok_response.text)
        detail = self.ok_detail
        self.assertEqual(detail["run_id"], "api-ok-001")
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertEqual(detail["status"], "ok")
        self.assertEqual(self.ok_response.headers.get("location"), "/api/runs/api-ok-001")
        self.assertEqual(self.ok_response.headers.get("x-run-state"), "VALIDATED")
        self.assertEqual([item["state"] for item in detail["state_history"]], REQUIRED_STATES)
        self.assertFalse(detail["reserved_states_entered"])
        self.assertEqual(detail["reserved_states"], RESERVED_STATES)
        self.assertTrue(detail["offline_only"])
        self.assertTrue(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertFalse(detail["device_started"])
        self.assertFalse(detail["replay_started"])
        self.assertEqual(detail["replay"]["status"], "NOT_STARTED")
        self.assertEqual(detail["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(detail["replay"]["target_reproduced"])
        self.assertEqual(detail["graph"]["sha256"], KNOWN_GRAPH_SHA256)
        self.assertEqual(detail["candidate"]["keep_count"], 6)
        self.assertEqual(detail["candidate"]["keep_event_ids"], [eid(line) for line in range(33, 39)])
        self.assertTrue(detail["validation"]["valid"])
        self.assertEqual(detail["source"], "server_sample")
        self.assertIsNone(detail["package_id"])
        self.assertIsNone(detail["device_profile_hash"])
        self.assertEqual(detail["normalized_sha256"], "21bf1d6d5677ac414a436b7392014d14162c9dea3e40fa70fec01d274a1f8390")
        self.assertEqual(detail["source_map_sha256"], "6964e2261ea37ccb44a102bd9e48f87880223981871bb6a339c98a94440a25a1")
        self.assertEqual(detail["source_package"], r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2")
        request_json = json.loads((self.runs_root / "api-ok-001" / "request.json").read_text(encoding="utf-8"))
        self.assertEqual(request_json["source"], "server_sample")
        self.assertIsNone(request_json["package_id"])
        self.assertEqual(request_json["normalized_sha256"], detail["normalized_sha256"])
        self.assertEqual(request_json["server_resolved"]["source"], "server_sample")

        run_dir = self.runs_root / "api-ok-001"
        self.assertEqual(set(path.name for path in run_dir.iterdir()), set(REQUIRED_RUN_FILES))
        self.assertEqual({item["path"] for item in detail["artifacts"]}, set(REQUIRED_RUN_FILES))
        for name in REQUIRED_RUN_FILES:
            item = next(entry for entry in detail["artifacts"] if entry["path"] == name)
            actual = hashlib.sha256((run_dir / name).read_bytes()).hexdigest()
            self.assertEqual(item["sha256"], actual, name)
            self.assertEqual(item["url"], f"/api/runs/api-ok-001/artifacts/{name}")

    def test_get_run_list_and_result(self) -> None:
        detail = self.client.get("/api/runs/api-ok-001")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["state"], "VALIDATED")
        self.assertEqual(detail.json()["run_id"], "api-ok-001")

        listing = self.client.get("/api/runs")
        self.assertEqual(listing.status_code, 200)
        body = listing.json()
        self.assertEqual(body["schema"], "llm-tr-run-list-1")
        self.assertGreaterEqual(body["count"], 1)
        ids = [item["run_id"] for item in body["runs"]]
        self.assertIn("api-ok-001", ids)
        entry = next(item for item in body["runs"] if item["run_id"] == "api-ok-001")
        self.assertEqual(entry["state"], "VALIDATED")
        self.assertEqual(entry["graph"]["node_count"], 12)
        self.assertEqual(entry["graph"]["edge_count"], 17)
        self.assertEqual(entry["candidate"]["keep_count"], 6)
        self.assertTrue(entry["validation"]["valid"])
        self.assertEqual(entry["links"]["self"], "/api/runs/api-ok-001")

        result = self.client.get("/api/runs/api-ok-001/result")
        self.assertEqual(result.status_code, 200)
        payload = result.json()
        self.assertEqual(payload["schema"], "llm-tr-offline-run-result-1")
        self.assertFalse(payload["is_replay_result"])
        self.assertEqual(payload["result_kind"], "offline-reduction-only")
        self.assertTrue(payload["result_ready"])
        self.assertEqual(payload["state"], "VALIDATED")
        self.assertTrue(payload["offline_only"])
        self.assertTrue(payload["mock"])
        self.assertFalse(payload["real_model_called"])
        self.assertFalse(payload["device_started"])
        self.assertFalse(payload["replay_started"])
        self.assertFalse(payload["reserved_states_entered"])
        self.assertEqual(payload["reserved_states"], RESERVED_STATES)
        self.assertEqual(payload["replay"]["status"], "NOT_STARTED")
        self.assertIsNone(payload["replay"]["execution_status"])
        self.assertEqual(payload["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(payload["replay"]["target_reproduced"])
        self.assertTrue(payload["validation"]["valid"])
        self.assertEqual(payload["validation"]["errors"], [])
        self.assertTrue(payload["candidate_keep"]["mock_run"])
        self.assertEqual(payload["candidate_keep"]["keep"], [eid(line) for line in range(33, 39)])
        self.assertEqual(payload["graph"]["summary"]["node_count"], 12)
        self.assertEqual(payload["graph"]["summary"]["edge_count"], 17)
        self.assertEqual(payload["graph"]["summary"]["self_loop_count"], 3)
        self.assertEqual(payload["graph"]["summary"]["coverage"]["all_events"], {"event_level": 56, "boundary_only": 14, "missing": 0})
        self.assertEqual(payload["graph"]["summary"]["coverage"]["action_events"], {"event_level": 50, "boundary_only": 14, "missing": 0})
        self.assertIn("NOT a replay-result-1", " ".join(payload["notes"]))

    def test_artifact_endpoint_serves_run_files(self) -> None:
        graph_response = self.client.get("/api/runs/api-ok-001/artifacts/graph.json")
        self.assertEqual(graph_response.status_code, 200)
        self.assertIn("application/json", graph_response.headers.get("content-type", ""))
        graph = graph_response.json()
        self.assertEqual(len(graph["nodes"]), 12)
        self.assertEqual(len(graph["edges"]), 17)
        self.assertEqual(len(graph["self_loops"]), 3)
        self.assertEqual(graph_response.headers.get("cache-control"), "no-store")
        self.assertEqual(graph_response.headers.get("x-content-type-options"), "nosniff")

        validation = self.client.get("/api/runs/api-ok-001/artifacts/validation.json")
        self.assertEqual(validation.status_code, 200)
        self.assertTrue(validation.json()["valid"])

        manifest = self.client.get("/api/runs/api-ok-001/artifacts/manifest.json")
        self.assertEqual(manifest.status_code, 200)
        self.assertEqual(manifest.json()["state"], "VALIDATED")

        prompt = self.client.get("/api/runs/api-ok-001/artifacts/reducer_prompt.txt")
        self.assertEqual(prompt.status_code, 200)
        self.assertIn("2.7.50550-alpha-2025-11-17", prompt.text)
        self.assertNotIn("2.12.0", prompt.text)

        missing = self.client.get("/api/runs/api-ok-001/artifacts/does-not-exist.json")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(_http_detail(missing)["code"], "ARTIFACT_NOT_FOUND")

    def test_artifact_path_traversal_is_rejected(self) -> None:
        decoy = self.runs_root.parent / "api_decoy.txt"
        decoy.write_text("TOP-SECRET-OUTSIDE-RUN", encoding="utf-8")
        attempts = [
            "../api_decoy.txt",
            "..%2Fapi_decoy.txt",
            "%2e%2e%2fapi_decoy.txt",
            "%2e%2e%5capi_decoy.txt",
            "..%5c..%5capi_decoy.txt",
            "sub/..%2F..%2Fapi_decoy.txt",
            "/etc/passwd",
            "C:%5CWindows%5Cwin.ini",
            "C:/Windows/win.ini",
            "%2Fapi_decoy.txt",
            "..%2Fapi-ok-001%2Fmanifest.json",
        ]
        for attempt in attempts:
            with self.subTest(attempt=attempt):
                response = self.client.get(f"/api/runs/api-ok-001/artifacts/{attempt}")
                self.assertNotEqual(response.status_code, 200, f"traversal unexpectedly served: {attempt}")
                self.assertIn(response.status_code, {400, 403, 404})
                self.assertNotIn("TOP-SECRET-OUTSIDE-RUN", response.text)
                self.assertNotIn("root:", response.text)
        # Unknown run id / invalid run id is always 404, never a path read.
        for run_id in ("..", "no-such-run", "api-ok-001%2F..%2Fapi-ok-001"):
            with self.subTest(run_id=run_id):
                response = self.client.get(f"/api/runs/{run_id}/artifacts/manifest.json")
                self.assertIn(response.status_code, {400, 404})
                self.assertNotIn("TOP-SECRET-OUTSIDE-RUN", response.text)
        # Valid artifact inside the run still works.
        self.assertEqual(self.client.get("/api/runs/api-ok-001/artifacts/manifest.json").status_code, 200)

    def test_duplicate_run_id_conflict(self) -> None:
        before = (self.runs_root / "api-ok-001" / "graph.json").read_bytes()
        response = self.client.post("/api/runs", json={"run_id": "api-ok-001"})
        self.assertEqual(response.status_code, 409)
        detail = _http_detail(response)
        self.assertEqual(detail["code"], "RUN_ID_EXISTS")
        self.assertEqual(detail["run_id"], "api-ok-001")
        self.assertEqual((self.runs_root / "api-ok-001" / "graph.json").read_bytes(), before)

    def test_auto_run_id_and_explicit_trace(self) -> None:
        response = self.client.post("/api/runs", json={})
        self.assertEqual(response.status_code, 201, response.text)
        detail = response.json()
        self.assertRegex(detail["run_id"], RUN_ID_PATTERN)
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertEqual(detail["trace_id"], TRACE_ID)
        self.assertTrue((self.runs_root / detail["run_id"] / "validation.json").is_file())
        explicit = self.client.post("/api/runs", json={"run_id": "api-trace-001", "trace_id": TRACE_ID})
        self.assertEqual(explicit.status_code, 201)
        self.assertEqual(explicit.json()["trace_id"], TRACE_ID)

    def test_validation_failure_stays_reduced(self) -> None:
        # Test-only mock stub returns an out-of-order keep list; the production default
        # adapter remains MockTargetRoundAdapter. The run must stay at REDUCED.
        raw = json.dumps({"keep": [eid(36), eid(33), eid(38)], "rationale": "stub out-of-order fixture"})
        self.app.state.service.release_runs_root_lock()
        failing_service = RunService(runs_root=self.runs_root, uploads_root=self.uploads_root, reduction_adapter=StubAdapter(raw))
        self.addCleanup(self._restore_after_extra_writer, failing_service)
        failing_client = TestClient(api_module.create_app(service=failing_service, web_dist=self.web_snapshot))
        response = failing_client.post("/api/runs", json={"run_id": "api-invalid-001"})
        self.assertEqual(response.status_code, 201, response.text)
        detail = response.json()
        self.assertEqual(detail["state"], "REDUCED")
        self.assertEqual(detail["status"], "validation_failed")
        self.assertEqual(response.headers.get("x-run-state"), "REDUCED")
        self.assertEqual([item["state"] for item in detail["state_history"]], ["UPLOADED", "NORMALIZED", "REDUCED"])
        self.assertFalse(detail["validation"]["valid"])
        self.assertIn("KEEP_OUT_OF_ORDER", detail["validation"]["error_codes"])
        self.assertFalse(detail["reserved_states_entered"])
        # Read back through a fresh default app (disk persistence; no injected adapter needed).
        result = self.client.get("/api/runs/api-invalid-001/result")
        self.assertEqual(result.status_code, 200)
        payload = result.json()
        self.assertFalse(payload["result_ready"])
        self.assertFalse(payload["validation"]["valid"])
        self.assertEqual(payload["replay"]["status"], "NOT_STARTED")
        self.assertNotIn("VALIDATED", [item["state"] for item in payload["state_history"]])
        self.assertEqual(payload["state"], "REDUCED")
        # Manifest and validation.json agree; required files still exist.
        self.assertEqual(set(path.name for path in (self.runs_root / "api-invalid-001").iterdir()), set(REQUIRED_RUN_FILES))
        manifest = json.loads((self.runs_root / "api-invalid-001" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["state"], "REDUCED")
        self.assertEqual(manifest["status"], "validation_failed")
        self.assertNotIn("VALIDATED", [item["state"] for item in manifest["state_history"]])

    def test_pipeline_error_records_error_and_returns_500(self) -> None:
        error_root = self.tmp / "error_runs"
        error_uploads = self.tmp / "error_uploads"
        failing_service = RunService(runs_root=error_root, uploads_root=error_uploads, reduction_adapter=_RaisingAdapter())
        self.addCleanup(failing_service.close)
        failing_client = TestClient(api_module.create_app(service=failing_service, web_dist=self.web_snapshot))
        response = failing_client.post("/api/runs", json={"run_id": "api-error-001"})
        self.assertEqual(response.status_code, 500, response.text)
        detail = _http_detail(response)
        self.assertEqual(detail["code"], "RUN_PIPELINE_ERROR")
        self.assertEqual(detail["run_id"], "api-error-001")
        self.assertEqual(detail["details"]["stage"], "REDUCED")

        # Persisted audit state: stage stays NORMALIZED; failure is recorded; no candidate/validation/VALIDATED.
        # LT-WO-15C: restart on the same root requires releasing the first writer's lock.
        failing_service.release_runs_root_lock()
        fresh_app = api_module.create_app(runs_root=error_root, uploads_root=error_uploads, web_dist=self.web_snapshot)
        self.addCleanup(fresh_app.state.service.close)
        fresh = TestClient(fresh_app)
        run_response = fresh.get("/api/runs/api-error-001")
        self.assertEqual(run_response.status_code, 200)
        run = run_response.json()
        self.assertEqual(run["state"], "NORMALIZED")
        self.assertEqual(run["status"], "error")
        self.assertEqual([item["state"] for item in run["state_history"]], ["UPLOADED", "NORMALIZED"])
        self.assertFalse(run["reserved_states_entered"])
        self.assertIsNone(run["candidate"])
        self.assertIsNone(run["validation"])
        self.assertTrue(run["errors"])
        self.assertEqual(run["errors"][0]["stage"], "REDUCED")
        self.assertTrue(run["errors"][0]["code"])
        self.assertNotIn("VALIDATED", [item["state"] for item in run["state_history"]])
        result = fresh.get("/api/runs/api-error-001/result")
        self.assertEqual(result.status_code, 200)
        payload = result.json()
        self.assertFalse(payload["result_ready"])
        self.assertEqual(payload["state"], "NORMALIZED")
        self.assertIsNone(payload["candidate_keep"])
        self.assertIsNone(payload["validation"])
        self.assertEqual(payload["replay"]["status"], "NOT_STARTED")
        self.assertFalse(payload["reserved_states_entered"])
        manifest = json.loads((error_root / "api-error-001" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["state"], "NORMALIZED")
        self.assertEqual(manifest["status"], "error")
        self.assertTrue((error_root / "api-error-001" / "graph.json").is_file())
        self.assertTrue((error_root / "api-error-001" / "graph_build_report.json").is_file())
        self.assertFalse((error_root / "api-error-001" / "candidate_keep.json").exists())
        self.assertFalse((error_root / "api-error-001" / "validation.json").exists())
        # The failed run is still listed (honest error record, not hidden, not counted as VALIDATED).
        listed = fresh.get("/api/runs").json()
        entry = next(item for item in listed["runs"] if item["run_id"] == "api-error-001")
        self.assertEqual(entry["state"], "NORMALIZED")
        self.assertEqual(entry["status"], "error")
        self.assertIsNone(entry["validation"])
        self.assertEqual(entry["replay"]["status"], "NOT_STARTED")

    def test_bad_requests_are_rejected_without_creating_runs(self) -> None:
        existing_before = {path.name for path in self.runs_root.iterdir()} if self.runs_root.is_dir() else set()
        cases = [
            ({"run_id": "../escape"}, 422, "INVALID_RUN_ID"),
            ({"run_id": "bad id"}, 422, "INVALID_RUN_ID"),
            ({"run_id": "a/b"}, 422, "INVALID_RUN_ID"),
            ({"run_id": "bad-trace-001", "trace_id": "other_trace"}, 400, "TRACE_NOT_SUPPORTED"),
            ({"run_id": "bad-anchor-001", "anchors": ["no-such-event"]}, 422, "ANCHOR_UNKNOWN"),
            ({"run_id": "bad-anchor-002", "anchors": "not-a-list"}, 422, None),
            ({"run_id": "extra-field-001", "unexpected": True}, 422, None),
            ({"run_id": "note-too-long-001", "note": "x" * 2001}, 422, None),
        ]
        for payload, expected_status, expected_code in cases:
            with self.subTest(payload=payload):
                response = self.client.post("/api/runs", json=payload)
                self.assertEqual(response.status_code, expected_status, response.text)
                if expected_code is not None:
                    self.assertEqual(_http_detail(response)["code"], expected_code)
        existing_after = {path.name for path in self.runs_root.iterdir()} if self.runs_root.is_dir() else set()
        self.assertEqual(existing_after, existing_before)

        for path in ("/api/runs/does-not-exist", "/api/runs/does-not-exist/result"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 404)
            self.assertEqual(_http_detail(response)["code"], "RUN_NOT_FOUND")
        unknown_api = self.client.get("/api/no-such-endpoint")
        self.assertEqual(unknown_api.status_code, 404)
        self.assertEqual(unknown_api.json()["detail"]["code"], "API_NOT_FOUND")

    def test_run_flags_are_read_from_manifest_with_legacy_defaults(self) -> None:
        created = self.client.post("/api/runs", json={"run_id": "api-flags-001"})
        self.assertEqual(created.status_code, 201, created.text)
        manifest_path = self.runs_root / "api-flags-001" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        def write_manifest() -> None:
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        # 1) Non-default flag values written to the manifest must surface through list/detail/result.
        mutated = {
            "offline_only": False,
            "mock": False,
            "real_model_called": True,
            "device_started": True,
            "replay_started": True,
            "reserved_states_entered": True,
        }
        manifest.update(mutated)
        write_manifest()
        for endpoint in ("/api/runs", "/api/runs/api-flags-001", "/api/runs/api-flags-001/result"):
            response = self.client.get(endpoint)
            self.assertEqual(response.status_code, 200, endpoint)
            payload = response.json()
            if endpoint == "/api/runs":
                payload = next(item for item in payload["runs"] if item["run_id"] == "api-flags-001")
            for key, value in mutated.items():
                self.assertEqual(payload[key], value, f"{key} at {endpoint} must be read from manifest")

        # 2) Legacy manifest without flag/source fields -> offline defaults, source=server_sample.
        legacy_removed = [
            "offline_only",
            "mock",
            "real_model_called",
            "device_started",
            "replay_started",
            "reserved_states_entered",
            "reserved_states",
            "source",
            "package_id",
            "package_sha256",
            "device_profile_hash",
            "normalized_sha256",
            "source_map_sha256",
            "source_package",
        ]
        for key in legacy_removed:
            manifest.pop(key, None)
        write_manifest()
        defaults = {
            "offline_only": True,
            "mock": True,
            "real_model_called": False,
            "device_started": False,
            "replay_started": False,
            "reserved_states_entered": False,
        }
        for endpoint in ("/api/runs", "/api/runs/api-flags-001", "/api/runs/api-flags-001/result"):
            response = self.client.get(endpoint)
            self.assertEqual(response.status_code, 200, endpoint)
            payload = response.json()
            if endpoint == "/api/runs":
                payload = next(item for item in payload["runs"] if item["run_id"] == "api-flags-001")
            for key, value in defaults.items():
                self.assertEqual(payload[key], value, f"{key} legacy default at {endpoint}")
            self.assertEqual(payload["reserved_states"], RESERVED_STATES)
            self.assertEqual(payload["source"], "server_sample")
            self.assertIsNone(payload["package_id"])
        result = self.client.get("/api/runs/api-flags-001/result").json()
        self.assertFalse(result["is_replay_result"])
        self.assertEqual(result["result_kind"], "offline-reduction-only")

    def test_runs_persist_across_app_restart(self) -> None:
        fresh_client = self._fresh_client()
        listing = fresh_client.get("/api/runs")
        self.assertEqual(listing.status_code, 200)
        ids = [item["run_id"] for item in listing.json()["runs"]]
        self.assertIn("api-ok-001", ids)
        detail = fresh_client.get("/api/runs/api-ok-001")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["state"], "VALIDATED")
        self.assertEqual([item["state"] for item in detail.json()["state_history"]], REQUIRED_STATES)
        result = fresh_client.get("/api/runs/api-ok-001/result")
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json()["validation"]["valid"])
        artifact = fresh_client.get("/api/runs/api-ok-001/artifacts/graph.json")
        self.assertEqual(artifact.status_code, 200)
        self.assertEqual(len(artifact.json()["nodes"]), 12)
        self.assertEqual(fresh_client.get("/api/health").status_code, 200)

    # ---- static UI ------------------------------------------------------- #

    def test_static_web_dist_is_mounted_read_only_and_does_not_shadow_api(self) -> None:
        from starlette.staticfiles import StaticFiles

        # Default configuration (web_dist omitted) mounts the real web/dist.  The
        # module-level ``api_module.app`` is a lazy default writer proxy (LT-WO-15C)
        # so route introspection uses a temp runs_root and never locks repository runs/.
        default_config_app = api_module.create_app(runs_root=self.tmp / "default_app_runs", uploads_root=self.uploads_root)
        self.addCleanup(default_config_app.state.service.close)
        mounts = [route for route in default_config_app.routes if getattr(route, "name", None) == "web"]
        self.assertEqual(len(mounts), 1, "default app should mount web/dist at /")
        self.assertEqual(mounts[0].path, "")
        self.assertIsInstance(mounts[0].app, StaticFiles)
        self.assertEqual(Path(mounts[0].app.directory).resolve(), (ROOT / "web" / "dist").resolve())
        self.assertTrue((ROOT / "web" / "dist" / "index.html").is_file(), "web/dist/index.html must exist for static hosting")

        # Serve a stable snapshot of the real build (immune to concurrent frontend rebuilds).
        snapshot = self.web_snapshot
        index_path = snapshot / "index.html"
        before = hashlib.sha256(index_path.read_bytes()).hexdigest()
        before_mtime = index_path.stat().st_mtime_ns
        dist_files_before = sorted(path.relative_to(snapshot).as_posix() for path in snapshot.rglob("*") if path.is_file())

        root = self.client.get("/")
        self.assertEqual(root.status_code, 200)
        self.assertIn("text/html", root.headers.get("content-type", ""))
        self.assertIn("LLM-TR", root.text)
        self.assertIn("/assets/", root.text)

        match = re.search(r'(?:src|href)="(/assets/[^"]+)"', root.text)
        self.assertIsNotNone(match, "index.html should reference at least one /assets/ file")
        asset = self.client.get(match.group(1))
        self.assertEqual(asset.status_code, 200)
        self.assertGreater(len(asset.content), 0)

        favicon = self.client.get("/static/favicon.svg")
        self.assertEqual(favicon.status_code, 200)

        # API routes must win over the static catch-all mount.
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertEqual(self.client.get("/api/runs").status_code, 200)
        self.assertEqual(self.client.get("/api/unknown-route").status_code, 404)
        self.assertEqual(self.client.get("/api/unknown-route").json()["detail"]["code"], "API_NOT_FOUND")

        # Static mount is read-only: snapshot files are untouched by requests.
        after = hashlib.sha256(index_path.read_bytes()).hexdigest()
        self.assertEqual(after, before)
        self.assertEqual(index_path.stat().st_mtime_ns, before_mtime)
        dist_files_after = sorted(path.relative_to(snapshot).as_posix() for path in snapshot.rglob("*") if path.is_file())
        self.assertEqual(dist_files_after, dist_files_before)

    def test_custom_and_missing_web_dist(self) -> None:
        custom_dist = self.tmp / "custom_dist"
        custom_dist.mkdir()
        (custom_dist / "index.html").write_text("<!doctype html><title>custom-ui</title><h1>custom UI</h1>", encoding="utf-8")
        client = self._fresh_client(web_dist=custom_dist)
        response = client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("custom UI", response.text)
        self.assertEqual(client.get("/api/health").status_code, 200)

        missing_client = self._fresh_client(web_dist=self.tmp / "no_such_dist")
        missing = missing_client.get("/")
        self.assertEqual(missing.status_code, 503)
        self.assertEqual(missing.json()["detail"]["code"], "WEB_DIST_MISSING")
        self.assertEqual(missing_client.get("/api/health").status_code, 200)

    def test_openapi_and_docs_are_available(self) -> None:
        openapi = self.client.get("/api/openapi.json")
        self.assertEqual(openapi.status_code, 200)
        paths = openapi.json()["paths"]
        for expected in (
            "/api/health",
            "/api/packages",
            "/api/packages/{package_id}",
            "/api/runs",
            "/api/runs/{run_id}",
            "/api/runs/{run_id}/result",
            "/api/runs/{run_id}/replay",
            "/api/runs/{run_id}/replay-result",
            "/api/runs/{run_id}/artifacts/{artifact_path}",
        ):
            self.assertIn(expected, paths)
        docs = self.client.get("/api/docs")
        self.assertEqual(docs.status_code, 200)
        self.assertIn("swagger", docs.text.lower())


@unittest.skipUnless(FASTAPI_AVAILABLE, f"FastAPI/httpx not installed in this interpreter (use py -3.9): {FASTAPI_IMPORT_ERROR}")
class PackageUploadTests(unittest.TestCase):
    """LT-WO-08B upload contract + package_id runs (HTTP; run under Python 3.9)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.runs_root = cls.tmp / "runs"
        cls.uploads_root = cls.tmp / "uploads"
        cls.web_snapshot = cls.tmp / "web_dist_snapshot"
        if not _snapshot_web_dist(cls.web_snapshot):
            raise RuntimeError("could not snapshot web/dist (missing index.html or referenced assets after retries)")
        cls.package_files = _synthetic_package_files()
        cls.valid_zip = _zip_from_files(cls.package_files)
        cls.valid_zip_sha = hashlib.sha256(cls.valid_zip).hexdigest()
        cls.app = api_module.create_app(
            runs_root=cls.runs_root,
            uploads_root=cls.uploads_root,
            web_dist=cls.web_snapshot,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        cls.client = TestClient(cls.app)
        cls.upload_response = cls.client.post("/api/packages", files={"file": ("synthetic_package.zip", cls.valid_zip, "application/zip")})
        cls.upload_body = cls.upload_response.json() if cls.upload_response.status_code == 201 else {}
        cls.package_id = str(cls.upload_body.get("package_id", ""))

    @classmethod
    def tearDownClass(cls) -> None:
        # LT-WO-15C: release the class writer lock before removing the temp tree.
        cls.app.state.service.close()
        cls._tmp.cleanup()

    def _fresh_client(self, **kwargs: Any) -> Any:
        # LT-WO-15C: hand off the class runs_root writer lock to a temporary app
        # (simulated restart) and restore it after the test.
        for service in getattr(self, "_lt15c_temp_services", []):
            service.close()
        self.app.state.service.release_runs_root_lock()
        kwargs.setdefault("web_dist", self.web_snapshot)
        kwargs.setdefault("uploads_root", self.uploads_root)
        if "service" not in kwargs and "reduction_adapter" not in kwargs:
            kwargs["reduction_adapter"] = MockTargetRoundAdapter()
        app = api_module.create_app(runs_root=self.runs_root, **kwargs)
        services = getattr(self, "_lt15c_temp_services", [])
        services.append(app.state.service)
        self._lt15c_temp_services = services
        if not getattr(self, "_lt15c_restore_registered", False):
            self.addCleanup(self._restore_class_lock)
            self._lt15c_restore_registered = True
        return TestClient(app)

    def _restore_class_lock(self) -> None:
        for service in reversed(getattr(self, "_lt15c_temp_services", [])):
            service.close()
        self._lt15c_temp_services = []
        try:
            self.app.state.service.acquire_runs_root_lock()
        except RunServiceError as exc:  # pragma: no cover - fixture invariant
            self.fail(f"could not restore class runs_root writer lock: {exc}")

    def _restore_after_extra_writer(self, service: RunService) -> None:
        try:
            service.close()
        finally:
            try:
                self.app.state.service.acquire_runs_root_lock()
            except RunServiceError as exc:  # pragma: no cover - fixture invariant
                self.fail(f"could not restore class runs_root writer lock: {exc}")

    def _client_with_limits(self, name: str, **limit_kwargs: Any) -> tuple[Any, Path]:
        root = self.tmp / name
        app = api_module.create_app(
            runs_root=root / "runs",
            uploads_root=root / "uploads",
            web_dist=self.web_snapshot,
            package_limits=PackageLimits(**limit_kwargs),
        )
        self.addCleanup(app.state.service.close)
        return TestClient(app), root / "uploads"

    def _upload(self, files: dict[str, bytes], filename: str = "package.zip", *, client: Any = None) -> Any:
        data = _zip_from_files(files)
        return (client or self.client).post("/api/packages", files={"file": (filename, data, "application/zip")})

    def _upload_dirs(self, root: Path | None = None) -> set[str]:
        target = root or self.uploads_root
        if not target.exists():
            return set()
        return {path.name for path in target.iterdir() if path.is_dir() and path.name != ".staging"}

    def _assert_no_side_effects(self, before: set[str], root: Path | None = None) -> None:
        target = root or self.uploads_root
        self.assertEqual(self._upload_dirs(target), before)
        staging = target / ".staging"
        self.assertFalse(staging.exists() and any(staging.iterdir()), "staging directory must be cleaned after a failed upload")

    # ---- valid upload ---------------------------------------------------- #

    def test_upload_valid_synthetic_package_and_get_package(self) -> None:
        self.assertEqual(self.upload_response.status_code, 201, self.upload_response.text)
        package_id = self.package_id
        self.assertEqual(package_id, "pkg_" + self.valid_zip_sha[:16])
        self.assertRegex(package_id, r"^pkg_[0-9a-f]{16}$")
        self.assertEqual(self.upload_response.headers.get("location"), f"/api/packages/{package_id}")
        self.assertEqual(self.upload_response.headers.get("x-package-id"), package_id)

        body = self.upload_body
        self.assertEqual(body["package_id"], package_id)
        self.assertEqual(body["trace_id"], SYNTH_TRACE_ID)
        self.assertEqual(body["sha256"], self.valid_zip_sha)
        self.assertEqual(body["bytes"], len(self.valid_zip))
        self.assertEqual(body["source_filename"], "synthetic_package.zip")
        self.assertIn("created_at", body)
        self.assertEqual(body["links"]["self"], f"/api/packages/{package_id}")
        validation = body["validation"]
        self.assertTrue(validation["valid"])
        self.assertEqual(validation["status"], "PASS")
        self.assertEqual(validation["errors"], [])
        self.assertEqual(
            [check["id"] for check in validation["checks"]],
            ["zip_safety", "zip_limits", "required_files", "device_profile", "canonical", "vc_violation_checks", "trace_organization"],
        )
        self.assertTrue(all(check["status"] == "PASS" for check in validation["checks"]))
        self.assertEqual(validation["trace_id"], SYNTH_TRACE_ID)
        self.assertEqual(validation["device_profile_hash"], _synthetic_profile()["profile_hash"])
        self.assertEqual(validation["canonical_required_fields"], ["trace_id", "package", "oracle_boundary", "qualification_rule"])
        self.assertEqual(validation["qualification_rule_source"], "top_level")
        self.assertEqual(validation["vc_violation_checks_sha256"], hashlib.sha256(self.package_files["vc/violation_checks.py"]).hexdigest())
        self.assertFalse(validation["vc_violation_checks_executed"])
        self.assertFalse(body["package"]["validation"]["vc_violation_checks_executed"])
        self.assertEqual(validation["events"], 6)
        self.assertEqual(validation["event_types"], {"Monkey": 2, "Script": 2, "ScriptInfo": 2})
        self.assertTrue(validation["lossless_checks_passed"])
        self.assertIn("normalized_sha256", validation)
        self.assertIn("source_map_sha256", validation)

        package_dir = self.uploads_root / package_id
        self.assertEqual((package_dir / "source.zip").read_bytes(), self.valid_zip)
        extracted = package_dir / "extracted"
        self.assertTrue((extracted / "steps.log").is_file())
        self.assertEqual(len(list((extracted / "xml").glob("*.xml"))), 7)
        self.assertEqual(len(list((extracted / "app").glob("*.apk"))), 1)
        self.assertTrue((extracted / "device_profile.json").is_file())
        self.assertTrue((extracted / "canonical.json").is_file())
        self.assertTrue((extracted / "vc" / "violation_checks.py").is_file())
        self.assertEqual({path.name for path in (extracted / "screenshots").iterdir()}, {"one.png", "start.png", "click.png", "text.png", "fail.png", "two.png"})
        organized = package_dir / "organized"
        for name in ("normalized.jsonl", "source_map.jsonl", "organization_report.json", "source.steps.log"):
            self.assertTrue((organized / name).is_file(), name)
        self.assertEqual(hashlib.sha256((organized / "normalized.jsonl").read_bytes()).hexdigest(), validation["normalized_sha256"])
        self.assertEqual(hashlib.sha256((organized / "source_map.jsonl").read_bytes()).hexdigest(), validation["source_map_sha256"])

        package_json = json.loads((package_dir / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package_json["schema"], "llm-tr-package-1")
        self.assertEqual(package_json["package_id"], package_id)
        self.assertEqual(package_json["sha256"], self.valid_zip_sha)
        self.assertEqual(package_json["bytes"], len(self.valid_zip))
        self.assertIn("created_at", package_json)
        self.assertEqual(package_json["layout"], "flat")
        self.assertEqual(package_json["files"]["extracted"]["file_count"], 18)
        self.assertEqual(package_json["files"]["xml"]["count"], 7)
        self.assertEqual(package_json["files"]["app"]["apk_count"], 1)
        self.assertEqual(package_json["files"]["steps_log"]["sha256"], hashlib.sha256(self.package_files["steps.log"]).hexdigest())
        self.assertEqual(package_json["files"]["vc_violation_checks"]["sha256"], validation["vc_violation_checks_sha256"])
        self.assertFalse(package_json["files"]["vc_violation_checks"]["executed"])
        self.assertEqual(package_json["organized"]["normalized"]["sha256"], validation["normalized_sha256"])

        # GET /api/packages/{id} returns package.json; survives a fresh app instance.
        get_response = self.client.get(f"/api/packages/{package_id}")
        self.assertEqual(get_response.status_code, 200)
        self.assertEqual(get_response.json(), package_json)
        fresh = self._fresh_client()
        self.assertEqual(fresh.get(f"/api/packages/{package_id}").json(), package_json)
        self.assertEqual(fresh.get("/api/packages/pkg_0000000000000000").status_code, 404)
        self.assertEqual(fresh.get("/api/packages/not-a-package").status_code, 404)
        self.assertIn(SYNTH_TRACE_ID, fresh.get("/api/health").json()["supported_traces"])

    def test_upload_single_root_layout_and_nested_qualification_rule(self) -> None:
        files = _synthetic_package_files(trace_id="pkg_synth_root_v1")
        rooted_zip = _zip_from_files(files, root_folder="wrapper_root")
        response = self.client.post("/api/packages", files={"file": ("rooted.zip", rooted_zip, "application/zip")})
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["trace_id"], "pkg_synth_root_v1")
        self.assertEqual(body["package"]["layout"], "single_root:wrapper_root")
        package_dir = self.uploads_root / body["package_id"]
        self.assertTrue((package_dir / "extracted" / "steps.log").is_file())
        self.assertFalse((package_dir / "extracted" / "wrapper_root").exists())

        files2 = _synthetic_package_files(trace_id="pkg_synth_nested_v1")
        canonical = json.loads(files2["canonical.json"].decode("utf-8"))
        rule = canonical.pop("qualification_rule")
        canonical["preconditions_and_reset"] = {"qualification_rule": rule}
        files2["canonical.json"] = (json.dumps(canonical, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        response2 = self._upload(files2, filename="nested-rule.zip")
        self.assertEqual(response2.status_code, 201, response2.text)
        self.assertEqual(response2.json()["package"]["validation"]["qualification_rule_source"], "preconditions_and_reset.qualification_rule")
        self.assertEqual(response2.json()["package"]["validation"]["qualification_rule"], rule)

    # ---- missing / invalid required content ------------------------------ #

    def test_upload_missing_required_items_fail_closed_without_side_effects(self) -> None:
        cases = [
            ("steps.log", "MISSING_STEPS_LOG"),
            ("xml/*.xml", "MISSING_XML"),
            ("app/*.apk", "MISSING_APK"),
            ("device_profile.json", "MISSING_DEVICE_PROFILE"),
            ("canonical.json", "MISSING_CANONICAL"),
            ("vc/violation_checks.py", "MISSING_VC_VIOLATION_CHECKS"),
        ]
        before = self._upload_dirs()
        for item, expected_code in cases:
            files = _synthetic_package_files(trace_id=f"pkg_missing_{expected_code.lower()}")
            if item == "xml/*.xml":
                files = {key: value for key, value in files.items() if not key.startswith("xml/")}
            elif item == "app/*.apk":
                files = {key: value for key, value in files.items() if not key.startswith("app/")}
            else:
                files.pop(item)
            with self.subTest(item=item):
                response = self._upload(files, filename=f"missing-{expected_code.lower()}.zip")
                self.assertEqual(response.status_code, 422, response.text)
                detail = _http_detail(response)
                self.assertEqual(detail["code"], expected_code)
                self.assertIn(item, [entry["item"] for entry in detail["details"]["missing"]])
        self._assert_no_side_effects(before)

    def test_upload_bad_profile_canonical_vc_and_steps_are_rejected(self) -> None:
        before = self._upload_dirs()

        # Bad profile_hash (schema valid, hash stale).
        files = _synthetic_package_files(trace_id="pkg_bad_hash_v1")
        profile = json.loads(files["device_profile.json"].decode("utf-8"))
        profile["profile_hash"] = "0" * 64
        files["device_profile.json"] = (json.dumps(profile, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        response = self._upload(files, filename="bad-profile-hash.zip")
        self.assertEqual(response.status_code, 422, response.text)
        detail = _http_detail(response)
        self.assertEqual(detail["code"], "DEVICE_PROFILE_HASH_MISMATCH")
        self.assertEqual(detail["details"]["declared"], "0" * 64)
        self.assertEqual(detail["details"]["recomputed"], _synthetic_profile()["profile_hash"])

        # Schema-invalid profile (missing required width), with a self-consistent hash.
        files = _synthetic_package_files(trace_id="pkg_bad_schema_v1")
        profile = json.loads(files["device_profile.json"].decode("utf-8"))
        profile.pop("width")
        profile["profile_hash"] = compute_profile_hash(profile)
        files["device_profile.json"] = (json.dumps(profile, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        response = self._upload(files, filename="bad-profile-schema.zip")
        self.assertEqual(response.status_code, 422, response.text)
        detail = _http_detail(response)
        self.assertEqual(detail["code"], "DEVICE_PROFILE_SCHEMA_INVALID")
        self.assertTrue(detail["details"]["errors"])

        # Canonical missing a required field.
        files = _synthetic_package_files(trace_id="pkg_bad_canon_v1")
        canonical = json.loads(files["canonical.json"].decode("utf-8"))
        canonical.pop("oracle_boundary")
        files["canonical.json"] = (json.dumps(canonical, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        response = self._upload(files, filename="bad-canonical-field.zip")
        self.assertEqual(response.status_code, 422, response.text)
        detail = _http_detail(response)
        self.assertEqual(detail["code"], "CANONICAL_FIELD_MISSING")
        self.assertIn("oracle_boundary", detail["details"]["missing"])

        # Canonical invalid JSON.
        files = _synthetic_package_files(trace_id="pkg_bad_canon_json_v1")
        files["canonical.json"] = b"{not json"
        response = self._upload(files, filename="bad-canonical-json.zip")
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(_http_detail(response)["code"], "CANONICAL_INVALID_JSON")

        # Canonical unsafe trace_id.
        files = _synthetic_package_files(trace_id="pkg_bad_trace_v1")
        canonical = json.loads(files["canonical.json"].decode("utf-8"))
        canonical["trace_id"] = "bad trace!"
        files["canonical.json"] = (json.dumps(canonical, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        response = self._upload(files, filename="bad-canonical-trace.zip")
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(_http_detail(response)["code"], "CANONICAL_TRACE_ID_INVALID")

        # Empty vc/violation_checks.py.
        files = _synthetic_package_files(trace_id="pkg_empty_vc_v1")
        files["vc/violation_checks.py"] = b""
        response = self._upload(files, filename="empty-vc.zip")
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(_http_detail(response)["code"], "EMPTY_VC_VIOLATION_CHECKS")

        # Empty steps.log.
        files = _synthetic_package_files(trace_id="pkg_empty_steps_v1")
        files["steps.log"] = b""
        response = self._upload(files, filename="empty-steps.zip")
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(_http_detail(response)["code"], "EMPTY_STEPS_LOG")

        # xml dir exists but has no .xml file.
        files = _synthetic_package_files(trace_id="pkg_xml_missing_v1")
        files = {key: value for key, value in files.items() if not key.startswith("xml/")}
        files["xml/README.txt"] = b"no xml files here"
        response = self._upload(files, filename="xml-without-xml.zip")
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(_http_detail(response)["code"], "MISSING_XML")

        self._assert_no_side_effects(before)

    # ---- zip safety / limits --------------------------------------------- #

    def test_upload_zip_slip_symlink_duplicate_and_conflict_are_rejected(self) -> None:
        before = self._upload_dirs()
        base = _synthetic_package_files(trace_id="pkg_zip_safety_v1")
        unsafe_entries = [
            ("../evil.txt", "ZIP_UNSAFE_PATH"),
            ("xml/../../evil.txt", "ZIP_UNSAFE_PATH"),
            ("/abs.txt", "ZIP_UNSAFE_PATH"),
            ("C:/evil.txt", "ZIP_UNSAFE_PATH"),
            ("C:\\evil.txt", "ZIP_UNSAFE_PATH"),
            ("sub\\evil.txt", "ZIP_UNSAFE_PATH"),
            ("a//b.txt", "ZIP_UNSAFE_PATH"),
            ("NUL.txt", "ZIP_UNSAFE_PATH"),
            ("CON", "ZIP_UNSAFE_PATH"),
            ("foo./bar.txt", "ZIP_UNSAFE_PATH"),
            ("a/b/../c.txt", "ZIP_UNSAFE_PATH"),
        ]
        for entry, expected_code in unsafe_entries:
            with self.subTest(entry=entry):
                data = _zip_from_files(base, extra=[(entry, b"unsafe")])
                response = self.client.post("/api/packages", files={"file": ("unsafe-path.zip", data, "application/zip")})
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(_http_detail(response)["code"], expected_code)

        # Symlink entry (Unix mode S_IFLNK in external_attr).
        data = _zip_from_files(base, extra=[(_symlink_entry("xml/link.xml"), b"/etc/passwd")])
        response = self.client.post("/api/packages", files={"file": ("symlink.zip", data, "application/zip")})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(_http_detail(response)["code"], "ZIP_SYMLINK_ENTRY")

        # Duplicate entry name.
        data = _zip_from_files(base, extra=[("steps.log", b"duplicate steps")])
        response = self.client.post("/api/packages", files={"file": ("duplicate.zip", data, "application/zip")})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(_http_detail(response)["code"], "ZIP_DUPLICATE_ENTRY")

        # File used as a parent directory by another entry.
        data = _zip_from_files(base, extra=[("steps.log/child.txt", b"conflict")])
        response = self.client.post("/api/packages", files={"file": ("path-conflict.zip", data, "application/zip")})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(_http_detail(response)["code"], "ZIP_PATH_CONFLICT")

        self._assert_no_side_effects(before)

    def test_upload_limits_zip_bomb_and_malformed_are_rejected(self) -> None:
        base = _synthetic_package_files(trace_id="pkg_limits_v1")
        valid_zip = _zip_from_files(base)

        # Upload byte limit.
        client, uploads = self._client_with_limits("limits_upload", max_upload_bytes=256)
        response = client.post("/api/packages", files={"file": ("too-big.zip", valid_zip, "application/zip")})
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(_http_detail(response)["code"], "PACKAGE_TOO_LARGE")
        self._assert_no_side_effects(set(), uploads)

        # Extracted-size limit.
        client, uploads = self._client_with_limits("limits_extracted", max_extracted_bytes=1024)
        response = client.post("/api/packages", files={"file": ("too-big-extracted.zip", valid_zip, "application/zip")})
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(_http_detail(response)["code"], "ZIP_EXTRACTED_TOO_LARGE")
        self._assert_no_side_effects(set(), uploads)

        # Entry-count limit.
        client, uploads = self._client_with_limits("limits_entries", max_entries=5)
        response = client.post("/api/packages", files={"file": ("too-many-entries.zip", valid_zip, "application/zip")})
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(_http_detail(response)["code"], "ZIP_TOO_MANY_ENTRIES")
        self._assert_no_side_effects(set(), uploads)

        # Single-entry size limit.
        client, uploads = self._client_with_limits("limits_entry", max_entry_bytes=200)
        response = client.post("/api/packages", files={"file": ("entry-too-large.zip", valid_zip, "application/zip")})
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(_http_detail(response)["code"], "ZIP_ENTRY_TOO_LARGE")
        self._assert_no_side_effects(set(), uploads)

        # Zip-bomb style compression ratio (2 MB of zeros compresses to a few KB, default limits).
        before = self._upload_dirs()
        bomb_files = dict(base)
        bomb_files["app/bomb.bin"] = b"A" * (2 * 1024 * 1024)
        bomb_zip = _zip_from_files(bomb_files)
        self.assertLess(len(bomb_zip), 100_000)
        response = self.client.post("/api/packages", files={"file": ("bomb.zip", bomb_zip, "application/zip")})
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(_http_detail(response)["code"], "ZIP_SUSPICIOUS_COMPRESSION")
        self._assert_no_side_effects(before)

        # Malformed / empty / non-zip uploads.
        response = self.client.post("/api/packages", files={"file": ("not-a-zip.zip", b"this is not a zip", "application/zip")})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(_http_detail(response)["code"], "ZIP_INVALID")

        response = self.client.post("/api/packages", files={"file": ("wrong-extension.txt", valid_zip, "application/zip")})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(_http_detail(response)["code"], "PACKAGE_NOT_ZIP")

        response = self.client.post("/api/packages", files={"file": ("empty.zip", b"", "application/zip")})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(_http_detail(response)["code"], "PACKAGE_EMPTY")

        response = self.client.post("/api/packages", files={"file": ("zero-entries.zip", _zip_from_files({}), "application/zip")})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(_http_detail(response)["code"], "ZIP_EMPTY")

        response = self.client.post("/api/packages", data={"not_file": "x"})
        self.assertEqual(response.status_code, 422)
        self._assert_no_side_effects(before)

    def test_upload_corrupt_deflate_stream_returns_structured_400(self) -> None:
        before = self._upload_dirs()
        base = _synthetic_package_files(trace_id="pkg_corrupt_deflate_v1")
        zip_bytes = _zip_from_files(base, extra=[("app/z.bin", b"compressible-payload-" * 400)])
        corrupted = _corrupt_deflate_entry(zip_bytes, "app/z.bin")
        response = self.client.post("/api/packages", files={"file": ("corrupt-deflate.zip", corrupted, "application/zip")})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertNotIn("Internal Server Error", response.text)
        detail = _http_detail(response)
        self.assertEqual(detail["code"], "ZIP_INTEGRITY_ERROR")
        self.assertEqual(detail["details"]["entry"], "app/z.bin")
        self._assert_no_side_effects(before)

    def test_upload_long_paths_are_rejected_cleanly_and_moderate_nesting_works(self) -> None:
        before = self._upload_dirs()
        base = _synthetic_package_files(trace_id="pkg_long_path_v1")
        long_nested = "nested_" + "d" * 80 + "/" + "f" * 100 + ".txt"
        long_root = "a" * 251 + ".txt"
        for entry in (long_nested, long_root):
            with self.subTest(entry=entry[:40]):
                data = _zip_from_files(base, extra=[(entry, b"x")])
                response = self.client.post("/api/packages", files={"file": ("long-path.zip", data, "application/zip")})
                self.assertEqual(response.status_code, 400, response.text)
                detail = _http_detail(response)
                self.assertEqual(detail["code"], "ZIP_UNSAFE_PATH")
                self.assertIn("full_path_chars", detail["details"])
                self.assertGreater(detail["details"]["full_path_chars"], detail["details"]["limit"])
                self.assertNotIn("Internal Server Error", response.text)
        self._assert_no_side_effects(before)

        # Moderate nesting stays within the Windows-safe full-path budget and uploads fine.
        ok_files = _synthetic_package_files(trace_id="pkg_nested_ok_v1")
        ok_nested = "nested_ok/" + "x" * 60 + "/file.txt"
        data = _zip_from_files(ok_files, extra=[(ok_nested, b"ok")])
        response = self.client.post("/api/packages", files={"file": ("nested-ok.zip", data, "application/zip")})
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertTrue(body["validation"]["valid"])
        extracted_nested = self.uploads_root / body["package_id"] / "extracted" / "nested_ok" / ("x" * 60) / "file.txt"
        self.assertTrue(extracted_nested.is_file())

    # ---- duplicate / overwrite protection -------------------------------- #

    def test_duplicate_package_upload_is_rejected_without_overwrite(self) -> None:
        self.assertEqual(self.upload_response.status_code, 201, self.upload_response.text)
        package_id = self.package_id
        package_dir = self.uploads_root / package_id
        package_before = (package_dir / "package.json").read_bytes()
        steps_before = (package_dir / "extracted" / "steps.log").read_bytes()
        before = self._upload_dirs()

        response = self.client.post("/api/packages", files={"file": ("synthetic_package.zip", self.valid_zip, "application/zip")})
        self.assertEqual(response.status_code, 409, response.text)
        detail = _http_detail(response)
        self.assertEqual(detail["code"], "PACKAGE_EXISTS")
        self.assertEqual(detail["package_id"], package_id)
        self.assertEqual(detail["details"]["sha256"], self.valid_zip_sha)
        self.assertEqual(detail["details"]["existing_url"], f"/api/packages/{package_id}")

        renamed = self.client.post("/api/packages", files={"file": ("renamed-copy.zip", self.valid_zip, "application/zip")})
        self.assertEqual(renamed.status_code, 409, renamed.text)
        self.assertEqual(_http_detail(renamed)["code"], "PACKAGE_EXISTS")

        self.assertEqual((package_dir / "package.json").read_bytes(), package_before)
        self.assertEqual((package_dir / "extracted" / "steps.log").read_bytes(), steps_before)
        self.assertEqual(self._upload_dirs(), before)

    # ---- package_id runs -------------------------------------------------- #

    def test_package_id_run_validated_artifacts_and_provenance(self) -> None:
        self.assertEqual(self.upload_response.status_code, 201, self.upload_response.text)
        package_id = self.package_id
        package_dir = self.uploads_root / package_id
        extracted = (package_dir / "extracted").resolve()
        organized = package_dir / "organized"
        validation = self.upload_body["validation"]
        expected_profile_hash = _synthetic_profile()["profile_hash"]

        response = self.client.post(
            "/api/runs",
            json={"run_id": "pkg-run-001", "package_id": package_id, "note": "uploaded synthetic package run"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers.get("location"), "/api/runs/pkg-run-001")
        self.assertEqual(response.headers.get("x-run-state"), "VALIDATED")
        detail = response.json()
        self.assertEqual(detail["run_id"], "pkg-run-001")
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertEqual(detail["status"], "ok")
        self.assertEqual([item["state"] for item in detail["state_history"]], REQUIRED_STATES)
        self.assertFalse(detail["reserved_states_entered"])
        self.assertEqual(detail["source"], "uploaded_package")
        self.assertEqual(detail["package_id"], package_id)
        self.assertEqual(detail["package_sha256"], self.valid_zip_sha)
        self.assertEqual(detail["device_profile_hash"], expected_profile_hash)
        self.assertEqual(detail["normalized_sha256"], validation["normalized_sha256"])
        self.assertEqual(detail["source_map_sha256"], validation["source_map_sha256"])
        self.assertEqual(detail["source_package"], str(extracted))
        self.assertTrue(detail["offline_only"])
        self.assertTrue(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertFalse(detail["device_started"])
        self.assertFalse(detail["replay_started"])
        self.assertEqual(detail["replay"]["status"], "NOT_STARTED")
        self.assertEqual(detail["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(detail["replay"]["target_reproduced"])
        self.assertNotEqual(detail["source_package"], "uploaded-package")
        self.assertNotEqual(detail["source_package"], r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2")
        self.assertEqual(detail["candidate"]["keep_count"], 4)
        self.assertEqual(detail["candidate"]["keep_event_ids"], [f"{SYNTH_TRACE_ID}-line-{line:06d}" for line in range(2, 6)])

        run_dir = self.runs_root / "pkg-run-001"
        self.assertEqual({path.name for path in run_dir.iterdir() if path.is_file()}, set(REQUIRED_RUN_FILES))
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["source"], "uploaded_package")
        self.assertEqual(manifest["package_id"], package_id)
        self.assertEqual(manifest["package_sha256"], self.valid_zip_sha)
        self.assertEqual(manifest["device_profile_hash"], expected_profile_hash)
        self.assertEqual(manifest["normalized_sha256"], validation["normalized_sha256"])
        self.assertEqual(manifest["source_map_sha256"], validation["source_map_sha256"])
        self.assertEqual(manifest["source_package"], str(extracted))
        self.assertEqual(manifest["package"]["source_package"], str(extracted))
        self.assertEqual(manifest["package"]["organized_dir"], str(organized.resolve()))
        self.assertEqual(manifest["inputs"]["source_package"]["path"], str(extracted))
        self.assertTrue(manifest["inputs"]["source_package"]["steps_log_sha256_matches"])
        self.assertEqual(manifest["inputs"]["normalized_trace"]["sha256"], validation["normalized_sha256"])
        self.assertEqual(manifest["inputs"]["source_map"]["sha256"], validation["source_map_sha256"])
        self.assertEqual(manifest["inputs"]["canonical"]["sha256"], validation["canonical_sha256"])
        self.assertEqual(manifest["state"], "VALIDATED")
        self.assertEqual(manifest["status"], "ok")
        self.assertFalse(manifest["reserved_states_entered"])
        self.assertFalse(manifest["real_model_called"])
        self.assertFalse(manifest["device_started"])
        self.assertFalse(manifest["replay_started"])

        request_json = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
        self.assertEqual(request_json["source"], "uploaded_package")
        self.assertEqual(request_json["package_id"], package_id)
        self.assertEqual(request_json["package_sha256"], self.valid_zip_sha)
        self.assertEqual(request_json["device_profile_hash"], expected_profile_hash)
        self.assertEqual(request_json["normalized_sha256"], validation["normalized_sha256"])
        self.assertEqual(request_json["source_map_sha256"], validation["source_map_sha256"])
        self.assertEqual(request_json["server_resolved"]["source_package"], str(extracted))
        self.assertEqual(request_json["server_resolved"]["normalized_trace"], str((organized / "normalized.jsonl").resolve()))
        self.assertEqual(request_json["note"], "uploaded synthetic package run")

        graph = json.loads((run_dir / "graph.json").read_text(encoding="utf-8"))
        graph_bytes = (run_dir / "graph.json").read_bytes()
        graph_sha = hashlib.sha256(graph_bytes).hexdigest()
        self.assertEqual(graph["trace_id"], SYNTH_TRACE_ID)
        self.assertEqual(graph_sha, manifest["graph"]["sha256"])
        self.assertTrue(manifest["graph"]["schema_valid"])
        self.assertEqual(manifest["graph"]["business_assertions_passed"], manifest["graph"]["business_assertions_total"])
        self.assertEqual(manifest["graph"]["summary"]["event_count"], 6)
        self.assertEqual(manifest["graph"]["summary"]["action_event_count"], 4)
        self.assertEqual(manifest["graph"]["summary"]["coverage"]["all_events"]["missing"], 0)
        self.assertEqual(sum(manifest["graph"]["summary"]["coverage"]["all_events"].values()), 6)
        self.assertEqual(manifest["graph"]["summary"]["by_event_type"]["Monkey"]["total"], 2)
        self.assertEqual(manifest["graph"]["summary"]["by_event_type"]["Script"]["total"], 2)
        self.assertEqual(manifest["graph"]["summary"]["by_event_type"]["ScriptInfo"]["total"], 2)
        report = json.loads((run_dir / "graph_build_report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["artifacts"]["graph_sha256"], graph_sha)
        self.assertEqual(report["inputs"]["source_package"]["path"], str(extracted))
        self.assertTrue(report["inputs"]["source_package"]["steps_log_sha256_matches"])
        self.assertEqual(report["inputs"]["normalized_trace"]["sha256"], validation["normalized_sha256"])

        candidate = json.loads((run_dir / "candidate_keep.json").read_text(encoding="utf-8"))
        self.assertTrue(candidate["mock_run"])
        self.assertEqual(candidate["keep"], [f"{SYNTH_TRACE_ID}-line-{line:06d}" for line in range(2, 6)])
        self.assertEqual(candidate["adapter"]["name"], "mock-target-round")
        validation_json = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
        self.assertTrue(validation_json["valid"])
        self.assertEqual(validation_json["errors"], [])
        self.assertEqual([check["id"] for check in validation_json["checks"]], ["parse", "context", "non_empty", "out_of_bounds", "duplicates", "order", "anchors", "action_guard", "pbt_boundary_guard"])
        self.assertTrue(all(check["status"] == "PASS" for check in validation_json["checks"]))
        self.assertEqual(validation_json["anchors"]["source"], "canonical_target_round")

        result = self.client.get("/api/runs/pkg-run-001/result").json()
        self.assertEqual(result["source"], "uploaded_package")
        self.assertEqual(result["package_id"], package_id)
        self.assertEqual(result["package_sha256"], self.valid_zip_sha)
        self.assertEqual(result["device_profile_hash"], expected_profile_hash)
        self.assertEqual(result["normalized_sha256"], validation["normalized_sha256"])
        self.assertEqual(result["source_map_sha256"], validation["source_map_sha256"])
        self.assertFalse(result["real_model_called"])
        self.assertFalse(result["device_started"])
        self.assertFalse(result["replay_started"])
        self.assertFalse(result["reserved_states_entered"])
        self.assertFalse(result["is_replay_result"])
        self.assertEqual(result["result_kind"], "offline-reduction-only")
        self.assertTrue(result["result_ready"])
        self.assertEqual(result["replay"]["status"], "NOT_STARTED")
        self.assertIsNone(result["replay"]["target_reproduced"])
        self.assertTrue(result["validation"]["valid"])
        self.assertEqual(result["candidate_keep"]["keep"], candidate["keep"])

        listing = self.client.get("/api/runs").json()
        entry = next(item for item in listing["runs"] if item["run_id"] == "pkg-run-001")
        self.assertEqual(entry["state"], "VALIDATED")
        self.assertEqual(entry["source"], "uploaded_package")
        self.assertEqual(entry["package_id"], package_id)
        self.assertEqual(entry["package_sha256"], self.valid_zip_sha)
        self.assertEqual(entry["device_profile_hash"], expected_profile_hash)
        self.assertEqual(entry["normalized_sha256"], validation["normalized_sha256"])
        self.assertEqual(entry["source_map_sha256"], validation["source_map_sha256"])
        self.assertFalse(entry["reserved_states_entered"])
        self.assertEqual(entry["graph"]["node_count"], manifest["graph"]["summary"]["node_count"])
        self.assertEqual(entry["graph"]["edge_count"], manifest["graph"]["summary"]["edge_count"])
        self.assertEqual(entry["candidate"]["keep_count"], 4)
        self.assertTrue(entry["validation"]["valid"])

        # Package cache must not be overwritten by the run.
        self.assertEqual((package_dir / "source.zip").read_bytes(), self.valid_zip)
        self.assertEqual(json.loads((package_dir / "package.json").read_text(encoding="utf-8"))["sha256"], self.valid_zip_sha)

        # Explicit trace_id matching the package works; mismatches/unknown/invalid package ids are rejected cleanly.
        matching = self.client.post("/api/runs", json={"run_id": "pkg-run-002", "package_id": package_id, "trace_id": SYNTH_TRACE_ID})
        self.assertEqual(matching.status_code, 201, matching.text)
        self.assertEqual(matching.json()["state"], "VALIDATED")
        self.assertEqual(matching.json()["source"], "uploaded_package")

        runs_before = {path.name for path in self.runs_root.iterdir()}
        bad_trace = self.client.post("/api/runs", json={"run_id": "pkg-run-bad-trace", "package_id": package_id, "trace_id": "other_trace"})
        self.assertEqual(bad_trace.status_code, 400, bad_trace.text)
        self.assertEqual(_http_detail(bad_trace)["code"], "TRACE_ID_MISMATCH")
        unknown = self.client.post("/api/runs", json={"run_id": "pkg-run-missing", "package_id": "pkg_0000000000000000"})
        self.assertEqual(unknown.status_code, 404, unknown.text)
        self.assertEqual(_http_detail(unknown)["code"], "PACKAGE_NOT_FOUND")
        invalid = self.client.post("/api/runs", json={"run_id": "pkg-run-bad-id", "package_id": "not-a-package"})
        self.assertEqual(invalid.status_code, 422, invalid.text)
        self.assertEqual(_http_detail(invalid)["code"], "INVALID_PACKAGE_ID")
        duplicate_run = self.client.post("/api/runs", json={"run_id": "pkg-run-001", "package_id": package_id})
        self.assertEqual(duplicate_run.status_code, 409, duplicate_run.text)
        self.assertEqual(_http_detail(duplicate_run)["code"], "RUN_ID_EXISTS")
        self.assertEqual({path.name for path in self.runs_root.iterdir()}, runs_before)

        # The original server-sample JSON path keeps working alongside uploaded packages.
        sample = self.client.post("/api/runs", json={"run_id": "pkg-run-sample-001"})
        self.assertEqual(sample.status_code, 201, sample.text)
        sample_detail = sample.json()
        self.assertEqual(sample_detail["source"], "server_sample")
        self.assertIsNone(sample_detail["package_id"])
        self.assertIsNone(sample_detail["device_profile_hash"])
        self.assertEqual(sample_detail["state"], "VALIDATED")
        self.assertEqual(sample_detail["graph"]["sha256"], KNOWN_GRAPH_SHA256)

    def test_package_run_rejects_corrupt_cache_without_creating_run(self) -> None:
        files = _synthetic_package_files(trace_id="pkg_cache_corrupt_v1")
        uploaded = self._upload(files, filename="cache-corrupt.zip")
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        package_id = uploaded.json()["package_id"]
        normalized = self.uploads_root / package_id / "organized" / "normalized.jsonl"
        normalized.write_bytes(normalized.read_bytes() + b"\n")
        runs_before = {path.name for path in self.runs_root.iterdir()} if self.runs_root.exists() else set()
        created = self.client.post("/api/runs", json={"run_id": "pkg-run-corrupt-cache", "package_id": package_id})
        self.assertEqual(created.status_code, 409, created.text)
        detail = _http_detail(created)
        self.assertEqual(detail["code"], "PACKAGE_CACHE_CORRUPT")
        self.assertEqual(detail["package_id"], package_id)
        self.assertIn("normalized_expected", detail["details"])
        self.assertNotEqual(detail["details"]["normalized_expected"], detail["details"]["normalized_actual"])
        after = {path.name for path in self.runs_root.iterdir()} if self.runs_root.exists() else set()
        self.assertEqual(after, runs_before)

        # canonical.json tamper must also be detected (previously only normalized/source_map were verified).
        files2 = _synthetic_package_files(trace_id="pkg_cache_corrupt_canon_v1")
        uploaded2 = self._upload(files2, filename="cache-corrupt-canon.zip")
        self.assertEqual(uploaded2.status_code, 201, uploaded2.text)
        package_id2 = uploaded2.json()["package_id"]
        canonical_path = self.uploads_root / package_id2 / "extracted" / "canonical.json"
        tampered = json.loads(canonical_path.read_text(encoding="utf-8"))
        tampered["qualification_rule"] = "tampered after upload"
        canonical_path.write_text(json.dumps(tampered, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        created2 = self.client.post("/api/runs", json={"run_id": "pkg-run-corrupt-canon", "package_id": package_id2})
        self.assertEqual(created2.status_code, 409, created2.text)
        detail2 = _http_detail(created2)
        self.assertEqual(detail2["code"], "PACKAGE_CACHE_CORRUPT")
        self.assertIn("canonical_expected", detail2["details"])
        self.assertNotEqual(detail2["details"]["canonical_expected"], detail2["details"]["canonical_actual"])

        # device_profile.json tamper is detected as well.
        files3 = _synthetic_package_files(trace_id="pkg_cache_corrupt_profile_v1")
        uploaded3 = self._upload(files3, filename="cache-corrupt-profile.zip")
        self.assertEqual(uploaded3.status_code, 201, uploaded3.text)
        package_id3 = uploaded3.json()["package_id"]
        profile_path = self.uploads_root / package_id3 / "extracted" / "device_profile.json"
        profile_path.write_bytes(profile_path.read_bytes() + b"\n")
        created3 = self.client.post("/api/runs", json={"run_id": "pkg-run-corrupt-profile", "package_id": package_id3})
        self.assertEqual(created3.status_code, 409, created3.text)
        detail3 = _http_detail(created3)
        self.assertEqual(detail3["code"], "PACKAGE_CACHE_CORRUPT")
        self.assertIn("device_profile_expected", detail3["details"])
        self.assertNotEqual(detail3["details"]["device_profile_expected"], detail3["details"]["device_profile_actual"])
        self.assertEqual({path.name for path in self.runs_root.iterdir()}, runs_before)

    def test_package_run_validation_failure_and_unknown_anchors(self) -> None:
        self.assertEqual(self.upload_response.status_code, 201, self.upload_response.text)
        package_id = self.package_id
        # Test-only stub returns an out-of-order keep list; the uploaded-package run must stay at REDUCED.
        raw = json.dumps(
            {
                "keep": [
                    f"{SYNTH_TRACE_ID}-line-000005",
                    f"{SYNTH_TRACE_ID}-line-000004",
                    f"{SYNTH_TRACE_ID}-line-000002",
                ],
                "rationale": "stub out-of-order fixture",
            }
        )
        self.app.state.service.release_runs_root_lock()
        service = RunService(runs_root=self.runs_root, uploads_root=self.uploads_root, reduction_adapter=StubAdapter(raw))
        self.addCleanup(self._restore_after_extra_writer, service)
        failing_client = TestClient(api_module.create_app(service=service, web_dist=self.web_snapshot))
        response = failing_client.post("/api/runs", json={"run_id": "pkg-run-invalid-001", "package_id": package_id})
        self.assertEqual(response.status_code, 201, response.text)
        detail = response.json()
        self.assertEqual(detail["state"], "REDUCED")
        self.assertEqual(detail["status"], "validation_failed")
        self.assertEqual([item["state"] for item in detail["state_history"]], ["UPLOADED", "NORMALIZED", "REDUCED"])
        self.assertFalse(detail["validation"]["valid"])
        self.assertIn("KEEP_OUT_OF_ORDER", detail["validation"]["error_codes"])
        self.assertFalse(detail["reserved_states_entered"])
        self.assertEqual(detail["source"], "uploaded_package")
        self.assertEqual(detail["package_id"], package_id)
        result = self.client.get("/api/runs/pkg-run-invalid-001/result").json()
        self.assertFalse(result["result_ready"])
        self.assertFalse(result["validation"]["valid"])
        self.assertFalse(result["replay_started"])
        self.assertFalse(result["is_replay_result"])
        self.assertEqual(result["source"], "uploaded_package")

        # Unknown anchors for an uploaded package are rejected before any run directory is created.
        runs_before = {path.name for path in self.runs_root.iterdir()}
        unknown = self.client.post(
            "/api/runs",
            json={"run_id": "pkg-run-bad-anchor", "package_id": package_id, "anchors": ["no-such-event"]},
        )
        self.assertEqual(unknown.status_code, 422, unknown.text)
        self.assertEqual(_http_detail(unknown)["code"], "ANCHOR_UNKNOWN")
        self.assertEqual({path.name for path in self.runs_root.iterdir()}, runs_before)


if __name__ == "__main__":
    unittest.main()
