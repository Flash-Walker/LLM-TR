from __future__ import annotations

import ast
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from agentic_replayer.errors import (
    AgentPermissionError,
    LedgerError,
    ReplayError,
    RequestValidationError,
    TraceValidationError,
    UnsupportedActionError,
)
from agentic_replayer.oracle import validated_target_reproduced
from agentic_replayer.runner import OfflineRunner
from agentic_replayer.trace_compiler import compile_trace_bytes, sha256_bytes
from agentic_replayer.trace_schema import ReplayRequest

ROOT = Path(__file__).resolve().parents[1]
TEMP_ROOT = ROOT / ".test-tmp"
TEMP_ROOT.mkdir(exist_ok=True)


def make_node(
    candidate_id: str,
    *,
    resource_id: str | None = None,
    class_name: str | None = "android.widget.Button",
    clickable: bool = True,
    editable: bool = False,
    effects: dict | None = None,
    bounds: str | None = "[0,0][100,100]",
) -> dict:
    return {
        "candidate_id": candidate_id,
        "resource_id": resource_id,
        "content_desc": None,
        "text": candidate_id if not editable else "old",
        "class_name": class_name,
        "bounds": bounds,
        "clickable": clickable,
        "editable": editable,
        "visible": True,
        "enabled": True,
        "effects": effects or {},
    }


def make_event(
    event_id: str,
    action: str | None,
    *,
    payload: dict | None = None,
    resource_id: str | None = None,
    class_name: str | None = "android.widget.Button",
    bounds: str | None = "[0,0][100,100]",
    boundary: str = "action",
    source_line: int = 1,
    source_idx: int = 0,
) -> dict:
    return {
        "schema_version": "ar-event-1",
        "event_id": event_id,
        "source_line_1based": source_line,
        "source_idx_0based": source_idx,
        "monkey_steps_count": source_idx,
        "pbt_id": "pbt-01",
        "boundary": boundary,
        "action": action,
        "payload": payload or {},
        "locator_hints": {
            "resource_id": resource_id,
            "content_desc": None,
            "text": None,
            "class_name": class_name,
            "bounds": bounds,
        },
        "evidence_refs": {"pre_xml": None, "post_xml": None, "screenshot": None},
    }


def marker(event_id: str, boundary: str, source_line: int, source_idx: int) -> dict:
    value = make_event(
        event_id,
        None,
        boundary=boundary,
        resource_id=None,
        class_name=None,
        bounds=None,
        source_line=source_line,
        source_idx=source_idx,
    )
    return value


def default_fixture() -> dict:
    return {
        "schema_version": "ar-synthetic-ui-1",
        "initial_activity": "MainActivity",
        "objects_present": [],
        "nodes": [
            make_node(
                "node-create",
                resource_id="create",
                effects={"add_objects": ["demo-list"], "set_activity": "ListActivity"},
            ),
            make_node(
                "node-title",
                resource_id="title",
                class_name="android.widget.EditText",
                clickable=False,
                editable=True,
            ),
        ],
        "preconditions": {"rename": {"objects_present": ["demo-list"]}},
    }


def decision(event_id: str, target="node-b") -> dict:
    return {
        "event_id": event_id,
        "decision": "unique",
        "target_candidate_id": target,
        "evidence": ["test-selected current candidate"],
        "alternatives_count": 1,
        "confidence": None,
        "unresolved_reason": None,
    }


class ScriptedAgent:
    def __init__(self, output):
        self.output = output
        self.contexts = []

    def locate(self, context):
        self.contexts.append(deepcopy(context))
        if isinstance(self.output, Exception):
            raise self.output
        return deepcopy(self.output)


class P0Tests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=TEMP_ROOT)
        self.base = Path(self.temporary.name)
        self.run_counter = 0

    def tearDown(self):
        self.temporary.cleanup()

    def prepare(
        self,
        events: list[dict],
        *,
        fixture: dict | None = None,
        agent_policy: str = "disabled",
        request_changes: dict | None = None,
    ):
        self.run_counter += 1
        run_id = f"{self.id().split('.')[-1]}-{self.run_counter}"
        candidate = self.base / f"{run_id}.jsonl"
        raw = "".join(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n" for event in events).encode("utf-8")
        candidate.write_bytes(raw)
        fixture_path = self.base / f"{run_id}-fixture.json"
        fixture_path.write_text(json.dumps(fixture or default_fixture()), encoding="utf-8")
        request_raw = {
            "schema_version": "ar-request-1",
            "run_id": run_id,
            "candidate_trace_path": str(candidate),
            "candidate_trace_sha256": sha256_bytes(raw),
            "source_lineage": {"source_run": "audit-only"},
            "app": {"package": "synthetic.offline", "version_code": "1"},
            "reset_policy": "synthetic-only",
            "agent_policy": agent_policy,
            "oracle_policy": "offline-noop-v1",
            "replayer_version": "p0-test",
            "device_profile": "synthetic-offline",
        }
        if request_changes:
            request_raw.update(request_changes)
        return ReplayRequest.from_dict(request_raw), candidate, fixture_path, raw

    def run_case(self, events, *, fixture=None, agent_policy="disabled", agent=None, request_changes=None):
        request, candidate, fixture_path, raw = self.prepare(
            events,
            fixture=fixture,
            agent_policy=agent_policy,
            request_changes=request_changes,
        )
        outcome = OfflineRunner(self.base / "runs").run(
            request,
            candidate_path=candidate,
            fixture_path=fixture_path,
            agent_locator=agent,
        )
        return outcome, raw

    @staticmethod
    def event_records(outcome):
        return [json.loads(line) for line in (outcome.run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_compiler_preserves_order_payload_and_source_coordinates(self):
        events = [
            marker("start", "pbt_start", 10, 0),
            make_event("create", "click", resource_id="create", source_line=11, source_idx=1),
            make_event(
                "rename",
                "setText",
                payload={"text": "9f~^<#v>"},
                resource_id="title",
                class_name="android.widget.EditText",
                source_line=42,
                source_idx=40,
            ),
            marker("fail", "pbt_fail", 43, 41),
        ]
        raw = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in events).encode("utf-8")
        compiled = compile_trace_bytes(raw)
        self.assertEqual([item.to_dict() for item in compiled], events)
        self.assertEqual(compiled[2].source_line_1based, 42)
        self.assertEqual(compiled[2].source_idx_0based, 40)
        self.assertEqual(compiled[2].monkey_steps_count, 40)

    def test_completed_dry_run_writes_full_evidence_and_never_claims_bug(self):
        events = [
            marker("start", "pbt_start", 1, 0),
            make_event("create", "click", resource_id="create", source_line=2, source_idx=1),
            make_event(
                "rename",
                "setText",
                payload={"text": "New title"},
                resource_id="title",
                class_name="android.widget.EditText",
                source_line=3,
                source_idx=2,
            ),
            marker("fail", "pbt_fail", 4, 3),
        ]
        outcome, raw = self.run_case(events)
        result = outcome.result
        self.assertEqual(result["execution_status"], "COMPLETED")
        self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(result["target_reproduced"])
        self.assertEqual(result["input_event_count"], 4)
        self.assertEqual(result["input_action_count"], 2)
        self.assertEqual(result["actual_action_count"], 2)
        self.assertEqual(result["unauthorized_extra_actions"], 0)
        self.assertEqual([item["event_id"] for item in result["skipped_events"]], ["start", "fail"])
        self.assertEqual((outcome.run_dir / "candidate.jsonl").read_bytes(), raw)
        records = self.event_records(outcome)
        self.assertEqual(len(records), 4)
        self.assertEqual([item["status"] for item in records], ["SKIPPED", "EXECUTED", "EXECUTED", "SKIPPED"])
        for record in records[1:3]:
            self.assertTrue((outcome.run_dir / record["pre_xml"]).is_file())
            self.assertTrue((outcome.run_dir / record["post_xml"]).is_file())
        self.assertIn("New title", (outcome.run_dir / records[2]["post_xml"]).read_text(encoding="utf-8"))
        reset = json.loads((outcome.run_dir / "reset/reset.json").read_text(encoding="utf-8"))
        self.assertFalse(reset["device_reset_performed"])
        manifest = json.loads((outcome.run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["offline_guards"], {"device": False, "network": False, "model": False})
        for name in ("request.json", "manifest.json", "result.json", "stdout.log", "oracle/result.json"):
            self.assertTrue((outcome.run_dir / name).is_file(), name)

    def test_unsupported_action_fails_closed_before_any_observation_or_action(self):
        outcome, _ = self.run_case([make_event("bad", "swipe")])
        self.assertEqual(outcome.result["execution_status"], "INVALID_TRACE")
        self.assertEqual(outcome.result["errors"][0]["code"], "UNSUPPORTED_ACTION")
        self.assertEqual(outcome.result["actual_action_count"], 0)
        self.assertEqual((outcome.run_dir / "events.jsonl").read_text(encoding="utf-8"), "")
        self.assertFalse((outcome.run_dir / "reset/initial.xml").exists())
        with self.assertRaises(UnsupportedActionError):
            compile_trace_bytes((outcome.run_dir / "candidate.jsonl").read_bytes())

    def test_schema_rejects_unknown_fields_and_duplicate_event_ids(self):
        invalid = make_event("one", "click", resource_id="create")
        invalid["oracle_status"] = "TARGET_VIOLATION"
        with self.assertRaises(TraceValidationError):
            compile_trace_bytes((json.dumps(invalid) + "\n").encode())
        duplicate = make_event("one", "click", resource_id="create")
        raw = ((json.dumps(duplicate) + "\n") * 2).encode()
        with self.assertRaises(TraceValidationError) as caught:
            compile_trace_bytes(raw)
        self.assertEqual(caught.exception.code, "DUPLICATE_EVENT_ID")

    def test_setText_payload_is_validated_without_coercion(self):
        event = make_event("rename", "setText", payload={"text": 7})
        with self.assertRaises(TraceValidationError) as caught:
            compile_trace_bytes((json.dumps(event) + "\n").encode())
        self.assertEqual(caught.exception.code, "INVALID_PAYLOAD")

    def test_candidate_hash_mismatch_is_rejected_before_run_creation(self):
        request, candidate, fixture, _ = self.prepare([make_event("create", "click")])
        candidate.write_bytes(candidate.read_bytes() + b"\n")
        with self.assertRaises(RequestValidationError) as caught:
            OfflineRunner(self.base / "runs").run(request, candidate_path=candidate, fixture_path=fixture)
        self.assertEqual(caught.exception.code, "CANDIDATE_HASH_MISMATCH")
        self.assertFalse((self.base / "runs" / request.run_id).exists())

    def test_precondition_missing_does_not_auto_create_and_skips_remainder(self):
        events = [
            make_event(
                "rename",
                "setText",
                payload={"text": "new"},
                resource_id="title",
                class_name="android.widget.EditText",
            ),
            make_event("create", "click", resource_id="create", source_line=2, source_idx=1),
        ]
        outcome, _ = self.run_case(events)
        self.assertEqual(outcome.result["execution_status"], "PRECONDITION_MISSING")
        self.assertEqual(outcome.result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(outcome.result["target_reproduced"])
        self.assertEqual(outcome.result["actual_action_count"], 0)
        self.assertEqual(outcome.result["precondition_missing_events"][0]["reason"]["missing_objects"], ["demo-list"])
        self.assertEqual(outcome.result["skipped_events"], [
            {"event_id": "create", "reason": "STOPPED_AFTER_PRECONDITION_MISSING", "after_event_id": "rename"}
        ])
        post_xml = (outcome.run_dir / self.event_records(outcome)[0]["post_xml"]).read_text(encoding="utf-8")
        self.assertNotIn('name="demo-list"', post_xml)

    def test_bounds_only_hint_never_executes_by_coordinates(self):
        event = make_event("create", "click", resource_id=None, class_name=None, bounds="[1,2][3,4]")
        outcome, _ = self.run_case([event])
        self.assertEqual(outcome.result["execution_status"], "EXECUTION_UNRESOLVED")
        self.assertEqual(outcome.result["actual_action_count"], 0)
        reason = outcome.result["unresolved_events"][0]["reason"]
        self.assertEqual(reason["code"], "LOCATOR_NOT_FOUND")
        self.assertIn("coordinate-only execution forbidden", reason["location"]["evidence"][-1])

    def test_ambiguous_deterministic_location_stops_without_agent(self):
        fixture = default_fixture()
        fixture["nodes"] = [
            make_node("node-a", resource_id="same"),
            make_node("node-b", resource_id="same"),
        ]
        outcome, _ = self.run_case([make_event("click", "click", resource_id="same")], fixture=fixture)
        self.assertEqual(outcome.result["execution_status"], "EXECUTION_UNRESOLVED")
        self.assertEqual(outcome.result["actual_action_count"], 0)
        record = self.event_records(outcome)[0]
        self.assertEqual(record["locator"]["candidate_ids"], ["node-a", "node-b"])
        self.assertIsNone(record["actual_action"])

    def test_agent_may_select_exactly_one_existing_candidate_once(self):
        fixture = default_fixture()
        fixture["nodes"] = [make_node("node-a", resource_id="same"), make_node("node-b", resource_id="same")]
        agent = ScriptedAgent(decision("click", "node-b"))
        outcome, _ = self.run_case(
            [make_event("click", "click", resource_id="same")],
            fixture=fixture,
            agent_policy="locator-only-max-1",
            agent=agent,
        )
        self.assertEqual(outcome.result["execution_status"], "COMPLETED")
        self.assertEqual(outcome.result["actual_action_count"], 1)
        self.assertEqual(len(agent.contexts), 1)
        self.assertEqual(outcome.result["agent_interventions"][0]["attempts"], 1)
        self.assertEqual(self.event_records(outcome)[0]["actual_action"]["target_candidate_id"], "node-b")
        self.assertTrue((outcome.run_dir / "agent/event-000001.json").is_file())

    def test_agent_multiple_targets_are_rejected(self):
        fixture = default_fixture()
        fixture["nodes"] = [make_node("node-a", resource_id="same"), make_node("node-b", resource_id="same")]
        output = decision("click", ["node-a", "node-b"])
        outcome, _ = self.run_case(
            [make_event("click", "click", resource_id="same")],
            fixture=fixture,
            agent_policy="locator-only-max-1",
            agent=ScriptedAgent(output),
        )
        self.assertEqual(outcome.result["execution_status"], "EXECUTION_UNRESOLVED")
        self.assertEqual(outcome.result["actual_action_count"], 0)
        self.assertEqual(outcome.result["unresolved_events"][0]["reason"]["code"], "AGENT_TARGET_NOT_UNIQUE")
        self.assertEqual(self.event_records(outcome)[0]["agent"]["attempts"], 1)

    def test_agent_create_and_payload_changes_are_forbidden_fields(self):
        for field, value in (("action", "create"), ("payload", {"text": "changed"})):
            with self.subTest(field=field):
                fixture = default_fixture()
                fixture["nodes"] = [make_node("node-a", resource_id="same"), make_node("node-b", resource_id="same")]
                output = decision("click", "node-a")
                output[field] = value
                outcome, _ = self.run_case(
                    [make_event("click", "click", resource_id="same")],
                    fixture=fixture,
                    agent_policy="locator-only-max-1",
                    agent=ScriptedAgent(output),
                )
                self.assertEqual(outcome.result["execution_status"], "EXECUTION_UNRESOLVED")
                self.assertEqual(outcome.result["actual_action_count"], 0)
                self.assertEqual(
                    outcome.result["unresolved_events"][0]["reason"]["code"],
                    "AGENT_OUTPUT_FORBIDDEN_FIELD",
                )

    def test_agent_noncandidate_and_confidence_only_decisions_are_rejected(self):
        for output, expected_code in (
            (decision("click", "not-live"), "AGENT_TARGET_NOT_CANDIDATE"),
            ({**decision("click", "node-a"), "evidence": [], "confidence": 0.99}, "AGENT_UNIQUENESS_EVIDENCE_MISSING"),
        ):
            with self.subTest(expected_code=expected_code):
                fixture = default_fixture()
                fixture["nodes"] = [make_node("node-a", resource_id="same"), make_node("node-b", resource_id="same")]
                outcome, _ = self.run_case(
                    [make_event("click", "click", resource_id="same")],
                    fixture=fixture,
                    agent_policy="locator-only-max-1",
                    agent=ScriptedAgent(output),
                )
                self.assertEqual(outcome.result["actual_action_count"], 0)
                self.assertEqual(outcome.result["unresolved_events"][0]["reason"]["code"], expected_code)

    def test_agent_context_has_no_future_trace_lineage_score_or_oracle(self):
        fixture = default_fixture()
        fixture["nodes"] = [make_node("node-a", resource_id="same"), make_node("node-b", resource_id="same")]
        unresolved = {
            "event_id": "first",
            "decision": "unresolved",
            "target_candidate_id": None,
            "evidence": [],
            "alternatives_count": 2,
            "confidence": None,
            "unresolved_reason": "ambiguous",
        }
        agent = ScriptedAgent(unresolved)
        events = [
            make_event("first", "click", resource_id="same"),
            make_event(
                "future",
                "setText",
                payload={"text": "SECRET_FUTURE_ANSWER"},
                resource_id="title",
                class_name="android.widget.EditText",
                source_line=2,
                source_idx=1,
            ),
        ]
        outcome, _ = self.run_case(
            events,
            fixture=fixture,
            agent_policy="locator-only-max-1",
            agent=agent,
            request_changes={"source_lineage": {
                "source_run": "ORIGINAL_TRACE_ANSWER",
                "reduction_score": 0.99,
                "k2r_keep": "K2R_KEEP_RETAINED_SECRET",
                "validation_log": "VALIDATION_LOG_SECRET",
            }},
        )
        serialized = json.dumps(agent.contexts[0], ensure_ascii=False)
        self.assertEqual(agent.contexts[0]["event"]["event_id"], "first")
        self.assertEqual(set(agent.contexts[0]), {"schema_version", "event", "candidates", "permissions"})
        for forbidden in (
            "SECRET_FUTURE_ANSWER",
            "ORIGINAL_TRACE_ANSWER",
            "reduction_score",
            "oracle_status",
            "K2R_KEEP_RETAINED_SECRET",
            "VALIDATION_LOG_SECRET",
        ):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(outcome.result["skipped_events"][0]["event_id"], "future")

    def test_disabled_policy_never_calls_agent(self):
        fixture = default_fixture()
        fixture["nodes"] = [make_node("node-a", resource_id="same"), make_node("node-b", resource_id="same")]
        agent = ScriptedAgent(decision("click", "node-a"))
        outcome, _ = self.run_case(
            [make_event("click", "click", resource_id="same")],
            fixture=fixture,
            agent_policy="disabled",
            agent=agent,
        )
        self.assertEqual(agent.contexts, [])
        self.assertEqual(outcome.result["execution_status"], "EXECUTION_UNRESOLVED")

    def test_agent_adapter_exception_is_infra_error_not_bug_result(self):
        fixture = default_fixture()
        fixture["nodes"] = [make_node("node-a", resource_id="same"), make_node("node-b", resource_id="same")]
        outcome, _ = self.run_case(
            [make_event("click", "click", resource_id="same")],
            fixture=fixture,
            agent_policy="locator-only-max-1",
            agent=ScriptedAgent(RuntimeError("synthetic adapter failure")),
        )
        self.assertEqual(outcome.result["execution_status"], "INFRA_ERROR")
        self.assertEqual(outcome.result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(outcome.result["target_reproduced"])
        self.assertEqual(outcome.result["actual_action_count"], 0)

    def test_result_invariant_rejects_false_for_not_evaluable(self):
        with self.assertRaises(ReplayError):
            validated_target_reproduced(
                "PRECONDITION_MISSING",
                {"oracle_status": "NOT_EVALUABLE", "target_reproduced": False},
            )

    def test_unsafe_run_id_is_rejected(self):
        request, candidate, fixture, _ = self.prepare(
            [make_event("create", "click", resource_id="create")],
            request_changes={"run_id": "../escape"},
        )
        with self.assertRaises(LedgerError) as caught:
            OfflineRunner(self.base / "runs").run(request, candidate_path=candidate, fixture_path=fixture)
        self.assertEqual(caught.exception.code, "UNSAFE_RUN_ID")

    def test_p0_source_has_no_device_network_or_model_adapter_imports(self):
        forbidden = {"adb", "socket", "subprocess", "requests", "openai", "uiautomator2"}
        imported = set()
        for path in (ROOT / "agentic_replayer").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split(".")[0])
        self.assertTrue(forbidden.isdisjoint(imported), imported & forbidden)


if __name__ == "__main__":
    unittest.main()
