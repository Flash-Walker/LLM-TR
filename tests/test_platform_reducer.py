"""Tests for the LT-WO-06A offline reducer skeleton and keep-list validator."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import graph_builder  # noqa: E402
import offline_dry_run  # noqa: E402
import reducer  # noqa: E402

SMOKE_DIR = ROOT / "runs" / "graph_smoke_v1"
SMOKE_GRAPH = SMOKE_DIR / "graph.json"
SMOKE_REPORT = SMOKE_DIR / "graph_build_report.json"
TRACE_ID = "wiki_rename102_v2"


def eid(line: int) -> str:
    return f"{TRACE_ID}-line-{line:06d}"


def load_real() -> dict:
    graph, graph_sha, _ = reducer.load_graph_file(SMOKE_GRAPH)
    events = reducer.read_jsonl(reducer.DEFAULT_NORMALIZED)
    canonical = json.loads(reducer.DEFAULT_CANONICAL.read_text(encoding="utf-8"))
    rows = reducer.build_event_rows(graph, events)
    anchors, anchor_source = reducer.resolve_anchors(rows, canonical)
    contract = json.loads(reducer.DEFAULT_CONTRACT.read_text(encoding="utf-8"))
    return {
        "graph": graph,
        "graph_sha": graph_sha,
        "events": events,
        "canonical": canonical,
        "rows": rows,
        "anchors": anchors,
        "anchor_source": anchor_source,
        "contract": contract,
    }


REAL = load_real()


def make_candidate(
    keep: list[str] | None,
    *,
    trace_id: str = TRACE_ID,
    graph_sha: str | None = None,
    parse_ok: bool = True,
    parse_error: dict | None = None,
    adapter: dict | None = None,
    prompt_version: str = reducer.PROMPT_VERSION,
) -> dict:
    return {
        "schema": reducer.CANDIDATE_SCHEMA,
        "trace_id": trace_id,
        "graph_sha256": REAL["graph_sha"] if graph_sha is None else graph_sha,
        "prompt_version": prompt_version,
        "prompt_sha256": "0" * 64,
        "adapter": adapter or {"name": "stub-test", "kind": "mock", "provider": "offline-test", "model": "stub-test-v1", "mock": True},
        "mock_run": True,
        "parse": {"ok": parse_ok, "format": "raw_json_object", "error": parse_error},
        "keep": keep,
        "rationale": "test candidate",
    }


def validate(keep: list[str] | None, **overrides) -> dict:
    candidate = make_candidate(keep, **overrides)
    return reducer.validate_candidate(
        candidate,
        graph=REAL["graph"],
        graph_sha256=REAL["graph_sha"],
        rows=REAL["rows"],
        anchors=REAL["anchors"],
        anchor_source=REAL["anchor_source"],
    )


def error_codes(validation: dict) -> list[str]:
    return [error["code"] for error in validation["errors"]]


def checks_by_id(validation: dict) -> dict[str, str]:
    return {check["id"]: check["status"] for check in validation["checks"]}


class AnchorAndPromptTests(unittest.TestCase):
    def test_default_anchors_derived_from_canonical_third_round(self) -> None:
        anchors = REAL["anchors"]
        self.assertEqual(REAL["anchor_source"], "canonical_target_round")
        self.assertEqual([anchor.source_line_1based for anchor in anchors], [33, 36, 38])
        self.assertEqual([anchor.event_id for anchor in anchors], [eid(33), eid(36), eid(38)])
        self.assertEqual([anchor.role for anchor in anchors], ["round_start", "key_input", "fail_boundary"])
        self.assertEqual(anchors[0].event_type, "ScriptInfo")
        self.assertEqual(anchors[0].pbt_id, "pbt-03")
        self.assertEqual(anchors[1].action, "setText")
        self.assertEqual(anchors[1].coverage, "boundary_only")
        self.assertEqual(anchors[2].event_type, "ScriptInfo")
        self.assertEqual(anchors[2].coverage, "event_level")

    def test_explicit_anchors_override_and_unknown_anchor_fails(self) -> None:
        anchors, source = reducer.resolve_anchors(REAL["rows"], REAL["canonical"], explicit=[eid(1), eid(70), eid(1)])
        self.assertEqual(source, "explicit")
        self.assertEqual([anchor.event_id for anchor in anchors], [eid(1), eid(70)])
        self.assertEqual({anchor.role for anchor in anchors}, {"explicit"})
        with self.assertRaises(reducer.ReducerError) as caught:
            reducer.resolve_anchors(REAL["rows"], REAL["canonical"], explicit=["does-not-exist"])
        self.assertEqual(caught.exception.code, "ANCHOR_UNKNOWN")

    def test_fallback_anchor_is_trace_start(self) -> None:
        anchors, source = reducer.resolve_anchors(REAL["rows"], None)
        self.assertEqual(source, "default_trace_start")
        self.assertEqual(len(anchors), 1)
        self.assertEqual(anchors[0].event_id, eid(1))
        self.assertEqual(anchors[0].role, "trace_start")
        # Canonical with no target-round fields also falls back.
        anchors2, source2 = reducer.resolve_anchors(REAL["rows"], {"target": {"property": "x"}})
        self.assertEqual(source2, "default_trace_start")
        self.assertEqual(anchors2[0].event_id, eid(1))

    def test_anchor_derivation_fails_closed_on_bad_canonical_lines(self) -> None:
        with self.assertRaises(reducer.ReducerError) as caught:
            reducer.resolve_anchors(REAL["rows"], {"target": {"third_round_source_line_1based": 999, "third_round_fail_boundary_line_1based": 38}})
        self.assertEqual(caught.exception.code, "ANCHOR_DERIVATION_FAILED")

    def test_prompt_content_and_corrected_app_baseline(self) -> None:
        prompt = reducer.render_prompt(REAL["graph"], REAL["rows"], REAL["anchors"], REAL["canonical"])
        self.assertIn(TRACE_ID, prompt)
        self.assertIn("org.wikipedia.alpha 2.7.50550-alpha-2025-11-17 (versionCode 50550)", prompt)
        target_section = prompt.split("## Target", 1)[1].split("## Graph context", 1)[0]
        self.assertNotIn("2.12.0", prompt)
        self.assertNotIn("2.12.0", target_section)
        self.assertNotIn("149", target_section)  # bounds like [549,1496] may legitimately contain "149" elsewhere
        self.assertNotIn("vc149", prompt)
        # The canonical file still carries the known-wrong metadata; the prompt must not propagate it.
        self.assertEqual(REAL["canonical"]["target"]["app_version_name"], "2.12.0")
        self.assertEqual(REAL["canonical"]["target"]["app_version_code"], "149")
        self.assertIn("Wikipedia_RenameListTest.test_rename_list", prompt)
        self.assertIn(":xXL<2+-", prompt)
        self.assertIn("f}&(<%xW", prompt)
        self.assertIn("event_level=56, boundary_only=14, missing=0", prompt)
        self.assertIn("event_level=50, boundary_only=14, missing=0", prompt)
        self.assertIn("Monkey: total=50, event_level=50, boundary_only=0, missing=0", prompt)
        self.assertIn("Script: total=14, event_level=0, boundary_only=14, missing=0", prompt)
        self.assertIn("ScriptInfo: total=6, event_level=6, boundary_only=0, missing=0", prompt)
        self.assertIn("coverage=boundary_only have NO event-level XML and state=null", prompt)
        self.assertIn("NOT an Oracle", prompt)
        self.assertIn("line=33 | type=ScriptInfo | boundary=pbt_start", prompt)
        self.assertIn("role=round_start", prompt)
        self.assertIn("role=key_input", prompt)
        self.assertIn("role=fail_boundary", prompt)
        self.assertIn("Do not include markdown, code fences, comments", prompt)
        self.assertIn("Return ONLY one JSON object", prompt)
        for line in range(1, 71):
            self.assertIn(eid(line), prompt, f"missing event {line} in prompt")
        # 70 event table rows and 3 anchor rows, no unresolved placeholders.
        table_part = prompt.split("## Trace events", 1)[1].split("## Output rules", 1)[0]
        self.assertEqual(sum(1 for row in table_part.splitlines() if row.startswith("[")), 70)
        self.assertNotIn("{{", prompt)
        # Deterministic rendering.
        self.assertEqual(prompt, reducer.render_prompt(REAL["graph"], REAL["rows"], REAL["anchors"], REAL["canonical"]))
        # Boundary-only Script rows show state=none; PBT markers show their state.
        self.assertIn(f"{eid(20)} | line=20 | type=Script | boundary=action | action=click | pbt=pbt-01 | coverage=boundary_only | state=none", prompt)
        self.assertIn(f"{eid(19)} | line=19 | type=ScriptInfo | boundary=pbt_start | action=- | pbt=pbt-01 | coverage=event_level | state=S11", prompt)


class ParserTests(unittest.TestCase):
    def test_plain_object(self) -> None:
        parsed = reducer.parse_model_output('{"keep": ["b", "a"], "rationale": "because"}')
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.keep, ["b", "a"])
        self.assertEqual(parsed.rationale, "because")
        self.assertEqual(parsed.format, "raw_json_object")
        self.assertIsNone(parsed.error)

    def test_fenced_json_with_preamble(self) -> None:
        raw = 'Here is the result:\n```json\n{"keep": ["a"], "rationale": "r"}\n```\nDone.'
        parsed = reducer.parse_model_output(raw)
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.keep, ["a"])
        self.assertEqual(parsed.format, "fenced_json_object")

    def test_top_level_array_and_extra_keys(self) -> None:
        parsed = reducer.parse_model_output('["a", "b"]')
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.keep, ["a", "b"])
        self.assertIsNone(parsed.rationale)
        self.assertEqual(parsed.format, "raw_json_array")
        parsed2 = reducer.parse_model_output('{"keep": ["a"], "rationale": "r", "confidence": 0.9}')
        self.assertTrue(parsed2.ok)
        self.assertEqual(parsed2.keep, ["a"])

    def test_malformed_outputs_are_rejected_with_codes(self) -> None:
        cases = [
            ("", "MODEL_OUTPUT_EMPTY"),
            ("   \n", "MODEL_OUTPUT_EMPTY"),
            ("not json at all", "MODEL_OUTPUT_NOT_JSON"),
            ('{"keep": ["a"]} trailing text', "MODEL_OUTPUT_NOT_JSON"),
            ('{"rationale": "no keep"}', "MODEL_OUTPUT_SCHEMA"),
            ('{"keep": "a"}', "MODEL_OUTPUT_SCHEMA"),
            ('{"keep": ["a"], "rationale": 7}', "MODEL_OUTPUT_SCHEMA"),
            ('"a string"', "MODEL_OUTPUT_SCHEMA"),
            ('{"keep": ["a", 2]}', "KEEP_NOT_STRING"),
            ('{"keep": ["a", ""]}', "KEEP_NOT_STRING"),
        ]
        for raw, expected_code in cases:
            with self.subTest(raw=raw):
                parsed = reducer.parse_model_output(raw)
                self.assertFalse(parsed.ok)
                self.assertIsNone(parsed.keep)
                self.assertIsNotNone(parsed.error)
                self.assertEqual(parsed.error["code"], expected_code)

    def test_duplicates_and_order_are_left_to_validator(self) -> None:
        parsed = reducer.parse_model_output('{"keep": ["b", "b", "a"]}')
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.keep, ["b", "b", "a"])


class ValidatorTests(unittest.TestCase):
    def test_valid_target_round_candidate(self) -> None:
        keep = [eid(line) for line in range(33, 39)]
        validation = validate(keep)
        self.assertTrue(validation["valid"], validation["errors"])
        self.assertEqual(validation["status"], "PASS")
        self.assertEqual(error_codes(validation), [])
        self.assertEqual(checks_by_id(validation), {check: "PASS" for check in ("parse", "context", "non_empty", "out_of_bounds", "duplicates", "order", "anchors", "action_guard", "pbt_boundary_guard")})
        self.assertEqual(validation["keep"]["count"], 6)
        self.assertEqual(validation["keep"]["dropped_count"], 64)
        self.assertEqual([a["event_id"] for a in validation["anchors"]["required"]], [eid(33), eid(36), eid(38)])
        self.assertEqual(validation["anchors"]["present"], [eid(33), eid(36), eid(38)])
        self.assertEqual(validation["anchors"]["missing"], [])
        self.assertTrue(validation["guardrails"]["has_action_event"])
        self.assertEqual(validation["guardrails"]["kept_action_count"], 4)
        self.assertEqual(validation["guardrails"]["unbounded_pbt_rounds"], [])
        self.assertEqual(validation["guardrails"]["pbt_rounds_kept"]["pbt-03"]["kept_boundary_markers"], [eid(33), eid(38)])

    def test_out_of_bounds(self) -> None:
        validation = validate([eid(33), eid(36), eid(38), "invented-event"])
        self.assertFalse(validation["valid"])
        self.assertEqual(error_codes(validation), ["KEEP_OUT_OF_BOUNDS"])
        self.assertEqual(validation["keep"]["out_of_bounds_ids"], ["invented-event"])
        self.assertEqual(checks_by_id(validation)["out_of_bounds"], "FAIL")
        self.assertEqual(checks_by_id(validation)["order"], "PASS")

    def test_duplicates(self) -> None:
        validation = validate([eid(33), eid(33), eid(34), eid(36), eid(38)])
        self.assertFalse(validation["valid"])
        self.assertEqual(error_codes(validation), ["KEEP_DUPLICATE"])
        self.assertEqual(validation["keep"]["duplicate_ids"], [eid(33)])
        self.assertEqual(checks_by_id(validation)["duplicates"], "FAIL")
        self.assertEqual(checks_by_id(validation)["order"], "PASS")  # equal ranks are duplicates, not inversions
        self.assertEqual(validation["keep"]["order_violations"], [])

    def test_out_of_order(self) -> None:
        validation = validate([eid(36), eid(33), eid(38)])
        self.assertFalse(validation["valid"])
        self.assertEqual(error_codes(validation), ["KEEP_OUT_OF_ORDER"])
        self.assertEqual(checks_by_id(validation)["order"], "FAIL")
        violations = validation["keep"]["order_violations"]
        self.assertEqual(len(violations), 1)
        self.assertEqual((violations[0]["previous"], violations[0]["current"]), (eid(36), eid(33)))
        self.assertEqual((violations[0]["previous_source_line"], violations[0]["current_source_line"]), (36, 33))

    def test_lost_anchor(self) -> None:
        validation = validate([eid(33), eid(34), eid(35), eid(37), eid(38)])
        self.assertFalse(validation["valid"])
        self.assertEqual(error_codes(validation), ["ANCHOR_MISSING"])
        self.assertEqual([a["event_id"] for a in validation["anchors"]["missing"]], [eid(36)])
        self.assertEqual(validation["anchors"]["present"], [eid(33), eid(38)])
        self.assertEqual(checks_by_id(validation)["anchors"], "FAIL")
        self.assertEqual(checks_by_id(validation)["order"], "PASS")
        self.assertEqual(checks_by_id(validation)["pbt_boundary_guard"], "PASS")

    def test_empty_keep(self) -> None:
        validation = validate([])
        self.assertFalse(validation["valid"])
        self.assertEqual(set(error_codes(validation)), {"KEEP_EMPTY", "ANCHOR_MISSING", "KEEP_NO_ACTION_EVENT"})
        self.assertEqual(checks_by_id(validation)["non_empty"], "FAIL")
        self.assertEqual(checks_by_id(validation)["action_guard"], "FAIL")

    def test_action_guard_requires_actionable_event(self) -> None:
        # Use explicit marker-only anchors so the action guard is the only failing check.
        anchors, source = reducer.resolve_anchors(REAL["rows"], REAL["canonical"], explicit=[eid(33), eid(38)])
        validation = reducer.validate_candidate(
            make_candidate([eid(33), eid(38)]),
            graph=REAL["graph"],
            graph_sha256=REAL["graph_sha"],
            rows=REAL["rows"],
            anchors=anchors,
            anchor_source=source,
        )
        self.assertFalse(validation["valid"])
        self.assertEqual(error_codes(validation), ["KEEP_NO_ACTION_EVENT"])
        self.assertEqual(checks_by_id(validation)["action_guard"], "FAIL")
        self.assertEqual(checks_by_id(validation)["anchors"], "PASS")
        self.assertEqual(checks_by_id(validation)["pbt_boundary_guard"], "PASS")

    def test_pbt_boundary_guard(self) -> None:
        validation = validate([eid(30), eid(33), eid(36), eid(38)])  # pbt-02 action without pbt-02 marker
        self.assertFalse(validation["valid"])
        self.assertEqual(error_codes(validation), ["KEEP_PBT_ROUND_UNBOUNDED"])
        self.assertEqual(checks_by_id(validation)["pbt_boundary_guard"], "FAIL")
        self.assertEqual(validation["guardrails"]["unbounded_pbt_rounds"], ["pbt-02"])
        self.assertEqual(validation["guardrails"]["pbt_rounds_kept"]["pbt-02"]["kept_event_ids"], [eid(30)])
        self.assertEqual(checks_by_id(validation)["anchors"], "PASS")
        self.assertEqual(checks_by_id(validation)["order"], "PASS")

    def test_validator_allows_non_minimal_but_anchor_safe_keep(self) -> None:
        keep = [eid(30), eid(31), eid(32), eid(33), eid(36), eid(38)]
        validation = validate(keep)
        self.assertTrue(validation["valid"], validation["errors"])
        self.assertEqual(validation["keep"]["count"], 6)
        self.assertEqual(validation["guardrails"]["pbt_rounds_kept"]["pbt-02"]["kept_boundary_markers"], [eid(32)])
        self.assertEqual(validation["guardrails"]["pbt_rounds_kept"]["pbt-03"]["kept_boundary_markers"], [eid(33), eid(38)])

    def test_context_mismatch(self) -> None:
        validation = validate([eid(33), eid(36), eid(38)], trace_id="other_trace")
        self.assertFalse(validation["valid"])
        self.assertIn("TRACE_ID_MISMATCH", error_codes(validation))
        validation2 = validate([eid(33), eid(36), eid(38)], graph_sha="0" * 64)
        self.assertFalse(validation2["valid"])
        self.assertIn("GRAPH_HASH_MISMATCH", error_codes(validation2))

    def test_parse_failure_skips_dependent_checks(self) -> None:
        candidate = make_candidate(None, parse_ok=False, parse_error={"code": "MODEL_OUTPUT_NOT_JSON", "message": "bad json"})
        validation = reducer.validate_candidate(
            candidate,
            graph=REAL["graph"],
            graph_sha256=REAL["graph_sha"],
            rows=REAL["rows"],
            anchors=REAL["anchors"],
            anchor_source=REAL["anchor_source"],
        )
        self.assertFalse(validation["valid"])
        self.assertEqual(error_codes(validation), ["MODEL_OUTPUT_NOT_JSON"])
        statuses = checks_by_id(validation)
        self.assertEqual(statuses["parse"], "FAIL")
        self.assertEqual(statuses["context"], "PASS")
        for check_id in ("non_empty", "out_of_bounds", "duplicates", "order", "anchors", "action_guard", "pbt_boundary_guard"):
            self.assertEqual(statuses[check_id], "SKIP")
        self.assertIsNone(validation["keep"])
        self.assertEqual(validation["guardrails"], {"evaluated": False})

    def test_explicit_anchor_can_make_single_event_candidate_valid(self) -> None:
        anchors, source = reducer.resolve_anchors(REAL["rows"], REAL["canonical"], explicit=[eid(1)])
        candidate = make_candidate([eid(1)])
        validation = reducer.validate_candidate(
            candidate,
            graph=REAL["graph"],
            graph_sha256=REAL["graph_sha"],
            rows=REAL["rows"],
            anchors=anchors,
            anchor_source=source,
        )
        self.assertTrue(validation["valid"], validation["errors"])
        self.assertEqual(validation["anchors"]["present"], [eid(1)])
        self.assertEqual(validation["anchors"]["source"], "explicit")


class MockAndArtifactTests(unittest.TestCase):
    def test_mock_adapter_end_to_end(self) -> None:
        evaluation = reducer.evaluate_trace(
            REAL["graph"],
            REAL["events"],
            canonical=REAL["canonical"],
            graph_sha256=REAL["graph_sha"],
            contract_schema=REAL["contract"],
        )
        self.assertTrue(evaluation.candidate["mock_run"])
        self.assertTrue(evaluation.candidate["adapter"]["mock"])
        self.assertEqual(evaluation.candidate["adapter"]["name"], "mock-target-round")
        self.assertEqual(evaluation.anchor_source, "canonical_target_round")
        self.assertEqual(evaluation.candidate["keep"], [eid(line) for line in range(33, 39)])
        self.assertEqual(evaluation.candidate["parse"]["ok"], True)
        self.assertEqual(evaluation.candidate["prompt_version"], reducer.PROMPT_VERSION)
        self.assertEqual(evaluation.candidate["prompt_sha256"], hashlib.sha256(evaluation.prompt.encode("utf-8")).hexdigest())
        self.assertEqual(evaluation.graph_sha256, REAL["graph_sha"])
        self.assertTrue(evaluation.validation["valid"], evaluation.validation["errors"])
        self.assertEqual(evaluation.validation["keep"]["dropped_count"], 64)
        self.assertIn("NOT a real model response", evaluation.candidate["note"])

    def test_stub_adapter_invalid_output_is_preserved_and_rejected(self) -> None:
        raw = '{"keep": ["%s", "%s", "%s"]}' % (eid(36), eid(33), eid(38))
        adapter = reducer.StubAdapter(raw)
        evaluation = reducer.evaluate_trace(
            REAL["graph"],
            REAL["events"],
            canonical=REAL["canonical"],
            adapter=adapter,
            graph_sha256=REAL["graph_sha"],
            contract_schema=REAL["contract"],
        )
        self.assertEqual(evaluation.raw_output, raw)
        self.assertTrue(evaluation.candidate["parse"]["ok"])
        self.assertEqual(evaluation.candidate["keep"], [eid(36), eid(33), eid(38)])
        self.assertFalse(evaluation.validation["valid"])
        self.assertEqual(error_codes(evaluation.validation), ["KEEP_OUT_OF_ORDER"])
        self.assertEqual(evaluation.candidate["adapter"]["name"], "stub-test")
        self.assertTrue(evaluation.candidate["adapter"]["mock"])

    def test_stub_malformed_output_fails_parse(self) -> None:
        adapter = reducer.StubAdapter("no json here")
        evaluation = reducer.evaluate_trace(
            REAL["graph"],
            REAL["events"],
            canonical=REAL["canonical"],
            adapter=adapter,
            graph_sha256=REAL["graph_sha"],
            contract_schema=REAL["contract"],
        )
        self.assertFalse(evaluation.validation["valid"])
        self.assertEqual(error_codes(evaluation.validation), ["MODEL_OUTPUT_NOT_JSON"])
        self.assertIsNone(evaluation.candidate["keep"])
        self.assertEqual(evaluation.raw_output, "no json here")

    def test_real_adapter_name_is_rejected(self) -> None:
        with self.assertRaises(reducer.ReducerError) as caught:
            reducer.evaluate_trace(
                REAL["graph"],
                REAL["events"],
                canonical=REAL["canonical"],
                adapter_name="real-model",
                graph_sha256=REAL["graph_sha"],
                contract_schema=REAL["contract"],
            )
        self.assertEqual(caught.exception.code, "ADAPTER_NOT_AUTHORIZED")

    def test_run_reducer_writes_artifacts_deterministically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            first = reducer.run_reducer(out_dir=tmp1)
            second = reducer.run_reducer(out_dir=tmp2)
            for name in (reducer.PROMPT_ARTIFACT, reducer.RAW_RESPONSE_ARTIFACT, reducer.CANDIDATE_ARTIFACT, reducer.VALIDATION_ARTIFACT):
                self.assertTrue((Path(tmp1) / name).is_file(), name)
                self.assertEqual((Path(tmp1) / name).read_bytes(), (Path(tmp2) / name).read_bytes(), f"{name} not deterministic")
            self.assertEqual(first.candidate_sha256, hashlib.sha256((Path(tmp1) / reducer.CANDIDATE_ARTIFACT).read_bytes()).hexdigest())
            self.assertEqual(first.validation_sha256, hashlib.sha256((Path(tmp1) / reducer.VALIDATION_ARTIFACT).read_bytes()).hexdigest())
            candidate = json.loads((Path(tmp1) / reducer.CANDIDATE_ARTIFACT).read_text(encoding="utf-8"))
            validation = json.loads((Path(tmp1) / reducer.VALIDATION_ARTIFACT).read_text(encoding="utf-8"))
            self.assertTrue(candidate["mock_run"])
            self.assertEqual(candidate["prompt_file"], reducer.PROMPT_ARTIFACT)
            self.assertEqual(candidate["raw_output_file"], reducer.RAW_RESPONSE_ARTIFACT)
            self.assertEqual(validation["candidate_path"], reducer.CANDIDATE_ARTIFACT)
            self.assertEqual(validation["prompt_file"], reducer.PROMPT_ARTIFACT)
            self.assertEqual(validation["raw_output_file"], reducer.RAW_RESPONSE_ARTIFACT)
            self.assertTrue(validation["valid"])
            self.assertEqual(validation["graph_sha256"], REAL["graph_sha"])
            self.assertEqual(candidate["graph_sha256"], REAL["graph_sha"])
            self.assertEqual((Path(tmp1) / reducer.PROMPT_ARTIFACT).read_text(encoding="utf-8"), first.evaluation.prompt)
            self.assertEqual((Path(tmp1) / reducer.RAW_RESPONSE_ARTIFACT).read_text(encoding="utf-8"), first.evaluation.raw_output)
            self.assertEqual(first.evaluation.candidate["keep"], [eid(line) for line in range(33, 39)])

    def test_committed_mock_artifacts(self) -> None:
        for name in (reducer.PROMPT_ARTIFACT, reducer.RAW_RESPONSE_ARTIFACT, reducer.CANDIDATE_ARTIFACT, reducer.VALIDATION_ARTIFACT):
            self.assertTrue((SMOKE_DIR / name).is_file(), f"missing committed artifact {name}")
        graph_bytes = SMOKE_GRAPH.read_bytes()
        graph_sha = hashlib.sha256(graph_bytes).hexdigest()
        candidate = json.loads((SMOKE_DIR / reducer.CANDIDATE_ARTIFACT).read_text(encoding="utf-8"))
        validation = json.loads((SMOKE_DIR / reducer.VALIDATION_ARTIFACT).read_text(encoding="utf-8"))
        prompt_text = (SMOKE_DIR / reducer.PROMPT_ARTIFACT).read_text(encoding="utf-8")
        raw_text = (SMOKE_DIR / reducer.RAW_RESPONSE_ARTIFACT).read_text(encoding="utf-8")
        self.assertTrue(candidate["mock_run"])
        self.assertTrue(candidate["adapter"]["mock"])
        self.assertEqual(candidate["graph_sha256"], graph_sha)
        self.assertEqual(candidate["keep"], [eid(line) for line in range(33, 39)])
        self.assertIsNone(candidate["parse"]["error"])
        self.assertEqual(candidate["prompt_sha256"], hashlib.sha256(prompt_text.encode("utf-8")).hexdigest())
        self.assertEqual(validation["graph_sha256"], graph_sha)
        self.assertTrue(validation["valid"])
        self.assertEqual(validation["status"], "PASS")
        self.assertEqual(validation["errors"], [])
        self.assertEqual(validation["anchors"]["source"], "canonical_target_round")
        self.assertEqual([anchor["event_id"] for anchor in validation["anchors"]["required"]], [eid(33), eid(36), eid(38)])
        self.assertEqual(validation["keep"]["count"], 6)
        self.assertEqual(validation["keep"]["dropped_count"], 64)
        self.assertEqual(validation["candidate_path"], reducer.CANDIDATE_ARTIFACT)
        self.assertEqual(json.loads(raw_text)["keep"], candidate["keep"])
        self.assertIn("2.7.50550-alpha-2025-11-17", prompt_text)
        self.assertNotIn("2.12.0", prompt_text)
        self.assertIn("NOT a real model response", candidate["note"])

    def test_cli_mock_and_real_adapter_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = reducer.main(["--graph", str(SMOKE_GRAPH), "--out-dir", tmp])
            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["status"], "PASS")
            self.assertTrue(payload["valid"])
            self.assertTrue(payload["mock"])
            self.assertEqual(payload["keep_count"], 6)
            self.assertEqual(payload["anchor_source"], "canonical_target_round")
            for name in (reducer.PROMPT_ARTIFACT, reducer.RAW_RESPONSE_ARTIFACT, reducer.CANDIDATE_ARTIFACT, reducer.VALIDATION_ARTIFACT):
                self.assertTrue((Path(tmp) / name).is_file(), name)

        with tempfile.TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
                code = reducer.main(["--graph", str(SMOKE_GRAPH), "--out-dir", tmp, "--adapter", "real-model"])
            self.assertEqual(code, 2)
            self.assertIn("ADAPTER_NOT_AUTHORIZED", stderr.getvalue())
            self.assertFalse((Path(tmp) / reducer.CANDIDATE_ARTIFACT).exists())

    def test_offline_dry_run_pipeline(self) -> None:
        reference_graph = json.loads(SMOKE_GRAPH.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = offline_dry_run.main(["--out-dir", tmp])
            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["status"], "PASS")
            self.assertTrue(payload["mock"])
            self.assertEqual(payload["graph"]["node_count"], 12)
            self.assertEqual(payload["graph"]["edge_count"], 17)
            self.assertEqual(payload["graph"]["self_loop_count"], 3)
            self.assertEqual(payload["graph"]["coverage_all"], {"event_level": 56, "boundary_only": 14, "missing": 0})
            self.assertEqual(payload["graph"]["coverage_actions"], {"event_level": 50, "boundary_only": 14, "missing": 0})
            self.assertEqual(payload["candidate"]["keep_count"], 6)
            self.assertTrue(payload["validation"]["valid"])
            self.assertEqual(json.loads((Path(tmp) / "graph.json").read_text(encoding="utf-8")), reference_graph)
            for name in (
                "graph.json",
                "graph_build_report.json",
                reducer.PROMPT_ARTIFACT,
                reducer.RAW_RESPONSE_ARTIFACT,
                reducer.CANDIDATE_ARTIFACT,
                reducer.VALIDATION_ARTIFACT,
            ):
                self.assertTrue((Path(tmp) / name).is_file(), f"pipeline did not write {name}")
            graph_report = json.loads((Path(tmp) / "graph_build_report.json").read_text(encoding="utf-8"))
            self.assertEqual(graph_report["status"], "PASS")
            candidate = json.loads((Path(tmp) / reducer.CANDIDATE_ARTIFACT).read_text(encoding="utf-8"))
            self.assertTrue(candidate["mock_run"])
            validation = json.loads((Path(tmp) / reducer.VALIDATION_ARTIFACT).read_text(encoding="utf-8"))
            self.assertTrue(validation["valid"])

    def test_offline_dry_run_rejects_real_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
                code = offline_dry_run.main(["--out-dir", tmp, "--adapter", "real-model"])
            self.assertEqual(code, 2)
            self.assertIn("ADAPTER_NOT_AUTHORIZED", stderr.getvalue())
            # Non-mock adapters are rejected before any artifact is written.
            self.assertFalse((Path(tmp) / "graph.json").exists())
            self.assertFalse((Path(tmp) / "graph_build_report.json").exists())
            self.assertFalse((Path(tmp) / reducer.CANDIDATE_ARTIFACT).exists())
            self.assertFalse((Path(tmp) / reducer.PROMPT_ARTIFACT).exists())

    def test_backend_modules_do_not_touch_network_or_provider_keys(self) -> None:
        # LT-WO-11B: platform/backend/local_replay_adapter.py is the single,
        # explicitly-scoped exception for spawning 乙's device_replay.py as a
        # subprocess (and inheriting the process environment so Python/ADB paths
        # work).  Real execution is gated behind allow_real_device=True.
        #
        # LT-WO-16A: platform/backend/llm_model_adapter.py is the single,
        # explicitly-scoped exception for real-model HTTP/env credential access.
        # It is lazy-imported only for an explicit --adapter real-model
        # --allow-real-model opt-in; default mock never reads providers config or
        # calls a model.  Provider labels/keys/metadata are allowlisted/redacted;
        # tests inject fake transports or use a local loopback fake HTTP server.
        forbidden_imports = {"requests", "httpx", "urllib", "urllib3", "socket", "http", "aiohttp", "openai", "anthropic", "dotenv", "subprocess", "google"}
        forbidden_substrings = ("os.environ", "getenv", "load_dotenv", "API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "Authorization", "Bearer ")
        # LT-30B: platform/backend/k2r_reducer.py spawns the existing
        # Kea2Reducer (Reducer_kea/version_9.0/pruneStepsLog_v8.py) via
        # subprocess for the explicitly opt-in --reduction-adapter k2r
        # --allow-k2r-reduction path.  It never imports/calls an LLM or reads
        # provider credentials; only the device serial/app env vars are set
        # (5554 is explicitly refused).
        subprocess_allowed = {"platform/backend/local_replay_adapter.py", "platform/backend/k2r_reducer.py"}
        environ_allowed = {"platform/backend/local_replay_adapter.py", "platform/backend/llm_model_adapter.py", "platform/backend/k2r_reducer.py"}
        network_allowed = {"platform/backend/llm_model_adapter.py"}
        secret_tokens_allowed = {"platform/backend/llm_model_adapter.py"}
        backend_files = sorted((ROOT / "platform" / "backend").glob("*.py"))
        self.assertGreaterEqual(len(backend_files), 4)
        for path in backend_files:
            filename = path.relative_to(ROOT).as_posix()
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=filename)
            imported: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split(".")[0])
            effective_forbidden = set(forbidden_imports)
            if filename in subprocess_allowed:
                effective_forbidden.discard("subprocess")
            if filename in network_allowed:
                effective_forbidden -= {"urllib", "http", "socket"}
            self.assertFalse(imported & effective_forbidden, f"{filename} imports forbidden modules: {sorted(imported & effective_forbidden)}")
            for needle in forbidden_substrings:
                if needle == "os.environ" and filename in environ_allowed:
                    continue
                if needle in ("API_KEY", "Authorization", "Bearer ") and filename in secret_tokens_allowed:
                    continue
                self.assertNotIn(needle, source, f"{filename} contains forbidden token {needle!r}")


if __name__ == "__main__":
    unittest.main()
