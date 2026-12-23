"""Tests for the LT-WO-05 offline graph builder and graph-1 contract validation."""

from __future__ import annotations

import contextlib
import copy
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
from contract_validation import (  # noqa: E402
    ValidationError,
    validate_instance,
    validate_jsonl_events,
)

NORMALIZED = ROOT / "experiments" / "wiki_rename102_v2" / "organized" / "normalized.jsonl"
SOURCE_MAP = ROOT / "experiments" / "wiki_rename102_v2" / "organized" / "source_map.jsonl"
CANONICAL = ROOT / "experiments" / "wiki_rename102_v2" / "canonical.json"
CONTRACT = ROOT / "contracts" / "graph-1.schema.json"
SMOKE_DIR = ROOT / "runs" / "graph_smoke_v1"
SMOKE_GRAPH = SMOKE_DIR / "graph.json"
SMOKE_REPORT = SMOKE_DIR / "graph_build_report.json"
TRACE_ID = "wiki_rename102_v2"


def event_id(line: int) -> str:
    return f"{TRACE_ID}-line-{line:06d}"


def load_real_build() -> graph_builder.BuildOutcome:
    return graph_builder.build_from_paths(write=False)


class ValidatorKeywordTests(unittest.TestCase):
    """Unit tests for the dependency-free Draft 2020-12 subset validator."""

    def test_types_and_boolean_not_integer(self) -> None:
        schema = {"type": "integer", "minimum": 1}
        self.assertEqual(validate_instance(2, schema), [])
        self.assertEqual(validate_instance(2.0, schema), [])  # 2.0 is an integer in JSON Schema
        self.assertTrue(validate_instance(True, schema))
        self.assertTrue(validate_instance(1.5, schema))
        self.assertTrue(validate_instance("2", schema))
        self.assertTrue(validate_instance(0, schema))

    def test_const_enum_and_json_equality(self) -> None:
        schema = {"enum": [1, "a", None, {"x": [1, 2]}]}
        self.assertEqual(validate_instance(1, schema), [])
        self.assertEqual(validate_instance(1.0, schema), [])
        self.assertEqual(validate_instance(None, schema), [])
        self.assertTrue(validate_instance(True, schema))  # bool is not 1
        self.assertEqual(validate_instance({"x": [1, 2]}, schema), [])
        self.assertTrue(validate_instance({"x": [1, 3]}, schema))
        self.assertEqual(validate_instance({}, {"const": {}}), [])
        self.assertTrue(validate_instance({"a": 1}, {"const": {}}))

    def test_combinators_if_then_else_anyof_oneof_not(self) -> None:
        schema = {
            "type": "object",
            "properties": {"kind": {"enum": ["a", "b", "c"]}, "payload": {}},
            "required": ["kind", "payload"],
            "allOf": [
                {
                    "if": {"properties": {"kind": {"const": "a"}}, "required": ["kind"]},
                    "then": {"properties": {"payload": {"const": {}}}},
                    "else": {"properties": {"payload": {"type": "object", "required": ["v"]}}},
                }
            ],
        }
        self.assertEqual(validate_instance({"kind": "a", "payload": {}}, schema), [])
        self.assertTrue(validate_instance({"kind": "a", "payload": {"v": 1}}, schema))
        self.assertEqual(validate_instance({"kind": "b", "payload": {"v": 1}}, schema), [])
        self.assertTrue(validate_instance({"kind": "b", "payload": {}}, schema))

        self.assertEqual(validate_instance(3, {"anyOf": [{"type": "string"}, {"type": "integer"}]}), [])
        self.assertTrue(validate_instance(3.5, {"anyOf": [{"type": "string"}, {"type": "integer"}]}))
        one_of = {"oneOf": [{"type": "integer"}, {"minimum": 1}]}
        self.assertEqual(validate_instance(0, one_of), [])  # integer only
        self.assertTrue(validate_instance(3, one_of))  # matches both branches
        self.assertTrue(validate_instance(3, {"oneOf": [{"type": "integer"}, {"type": "number"}]}))
        self.assertEqual(validate_instance(3, {"not": {"type": "string"}}), [])
        self.assertTrue(validate_instance("x", {"not": {"type": "string"}}))

    def test_refs_arrays_strings_objects(self) -> None:
        schema = {
            "$defs": {"id": {"type": "string", "pattern": "^[a-z]+$", "minLength": 2}},
            "type": "object",
            "additionalProperties": False,
            "required": ["ids", "meta"],
            "properties": {
                "ids": {"type": "array", "items": {"$ref": "#/$defs/id"}, "minItems": 1, "uniqueItems": True},
                "meta": {"type": "object", "patternProperties": {"^x-": {"type": "integer"}}, "additionalProperties": False},
            },
        }
        self.assertEqual(validate_instance({"ids": ["ab", "cd"], "meta": {"x-a": 1}}, schema), [])
        errors = validate_instance({"ids": ["ab", "ab"], "meta": {"x-a": "no", "y": 1}, "extra": True}, schema)
        keywords = {error.keyword for error in errors}
        self.assertIn("uniqueItems", keywords)
        self.assertIn("type", keywords)
        self.assertIn("additionalProperties", keywords)
        self.assertTrue(validate_instance({"ids": ["a"]}, schema))
        self.assertTrue(validate_instance({"ids": []}, schema))
        self.assertTrue(validate_instance({"ids": ["AB"]}, schema))
        self.assertTrue(validate_instance({"ids": ["ab"]}, schema))  # missing meta

        dangling = {"properties": {"x": {"$ref": "#/$defs/missing"}}}
        errors = validate_instance({"x": 1}, dangling)
        self.assertTrue(any(error.keyword == "$ref" for error in errors))

        self.assertEqual(validate_instance("x", True), [])
        self.assertTrue(validate_instance("x", False))

    def test_jsonl_prefix_and_exclusive_bounds(self) -> None:
        schema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "number", "exclusiveMinimum": 0, "maximum": 2}}}
        events = [{"n": 1}, {"n": 0}, {"n": 3}, {}]
        errors = validate_jsonl_events(events, schema)
        paths = {error.pointer() for error in errors}
        self.assertIn("$[1].n", paths)
        self.assertIn("$[2].n", paths)
        self.assertIn("$[3]", paths)
        self.assertTrue(all(isinstance(error, ValidationError) for error in errors))


class GraphContractValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.outcome = load_real_build()
        cls.graph = cls.outcome.graph
        cls.report = cls.outcome.report
        cls.schema = json.loads(CONTRACT.read_text(encoding="utf-8"))

    def assert_invalid(self, graph: dict, keyword: str) -> None:
        errors = validate_instance(graph, self.schema)
        self.assertTrue(errors, "mutated graph unexpectedly passed schema validation")
        self.assertIn(keyword, {error.keyword for error in errors}, f"expected keyword {keyword}, got {[str(e) for e in errors]}")

    def test_generated_graph_is_valid(self) -> None:
        errors = validate_instance(self.graph, self.schema)
        self.assertEqual(errors, [], [str(error) for error in errors])
        self.assertTrue(self.report["schema_validation"]["valid"])
        self.assertEqual(self.report["schema_validation"]["errors"], [])
        self.assertEqual(self.report["status"], "PASS")

    def test_graph_has_all_required_sections(self) -> None:
        for key in ("schema_version", "trace_id", "source_trace_sha256", "nodes", "edges", "self_loops", "event_state", "coverage"):
            self.assertIn(key, self.graph)
        for key in ("event_level_events", "boundary_only_events", "missing_events", "by_event_type"):
            self.assertIn(key, self.graph["coverage"])
        for event_type in ("Monkey", "Script", "ScriptInfo"):
            self.assertIn(event_type, self.graph["coverage"]["by_event_type"])
        for node in self.graph["nodes"]:
            for key in ("state_id", "signature", "resource_id_count", "first_event", "visit_count"):
                self.assertIn(key, node)
        for edge in self.graph["edges"]:
            for key in ("from", "to", "count", "events"):
                self.assertIn(key, edge)
        for state in self.graph["event_state"]:
            for key in ("event_id", "state_id", "coverage"):
                self.assertIn(key, state)

    def test_schema_rejects_mutations(self) -> None:
        base = self.graph

        missing_coverage = copy.deepcopy(base)
        del missing_coverage["coverage"]
        self.assert_invalid(missing_coverage, "required")

        extra_top = copy.deepcopy(base)
        extra_top["unexpected"] = 1
        self.assert_invalid(extra_top, "additionalProperties")

        bad_version = copy.deepcopy(base)
        bad_version["schema_version"] = "graph-2"
        self.assert_invalid(bad_version, "const")

        bad_sha = copy.deepcopy(base)
        bad_sha["source_trace_sha256"] = "not-a-sha"
        self.assert_invalid(bad_sha, "pattern")

        empty_trace_id = copy.deepcopy(base)
        empty_trace_id["trace_id"] = ""
        self.assert_invalid(empty_trace_id, "minLength")

        missing_node_field = copy.deepcopy(base)
        del missing_node_field["nodes"][0]["visit_count"]
        self.assert_invalid(missing_node_field, "required")

        bool_visit_count = copy.deepcopy(base)
        bool_visit_count["nodes"][0]["visit_count"] = True
        self.assert_invalid(bool_visit_count, "type")

        negative_rid_count = copy.deepcopy(base)
        negative_rid_count["nodes"][0]["resource_id_count"] = -1
        self.assert_invalid(negative_rid_count, "minimum")

        zero_edge = copy.deepcopy(base)
        zero_edge["edges"][0]["count"] = 0
        self.assert_invalid(zero_edge, "minimum")

        empty_edge_events = copy.deepcopy(base)
        empty_edge_events["edges"][0]["events"] = []
        self.assert_invalid(empty_edge_events, "minItems")

        duplicate_self_loop = copy.deepcopy(base)
        duplicate_self_loop["self_loops"][0]["events"] = [duplicate_self_loop["self_loops"][0]["events"][0]] * 2
        self.assert_invalid(duplicate_self_loop, "uniqueItems")

        duplicate_coverage = copy.deepcopy(base)
        duplicate_coverage["coverage"]["event_level_events"] = [base["coverage"]["event_level_events"][0]] * 2
        self.assert_invalid(duplicate_coverage, "uniqueItems")

        missing_by_type = copy.deepcopy(base)
        del missing_by_type["coverage"]["by_event_type"]["Script"]
        self.assert_invalid(missing_by_type, "required")

        bad_state_id = copy.deepcopy(base)
        bad_state_id["nodes"][0]["state_id"] = "X1"
        self.assert_invalid(bad_state_id, "pattern")

        bad_edge_endpoint = copy.deepcopy(base)
        bad_edge_endpoint["edges"][0]["from"] = "S99"
        # "S99" matches the pattern; schema cannot know node membership (business assertion does).
        self.assertEqual(validate_instance(bad_edge_endpoint, self.schema), [])

        boundary_with_state = copy.deepcopy(base)
        script_index = next(index for index, entry in enumerate(base["event_state"]) if entry["coverage"] == "boundary_only")
        boundary_with_state["event_state"][script_index]["state_id"] = "S01"
        self.assert_invalid(boundary_with_state, "type")

        event_level_without_state = copy.deepcopy(base)
        monkey_index = next(index for index, entry in enumerate(base["event_state"]) if entry["coverage"] == "event_level")
        event_level_without_state["event_state"][monkey_index]["state_id"] = None
        self.assert_invalid(event_level_without_state, "type")

        boundary_with_pre_state = copy.deepcopy(base)
        boundary_with_pre_state["event_state"][script_index]["pre_state_id"] = "S01"
        self.assert_invalid(boundary_with_pre_state, "type")

        bad_event_type = copy.deepcopy(base)
        bad_event_type["event_state"][0]["event_type"] = "Other"
        self.assert_invalid(bad_event_type, "enum")

        bad_coverage_class = copy.deepcopy(base)
        bad_coverage_class["event_state"][0]["coverage"] = "mapped"
        self.assert_invalid(bad_coverage_class, "enum")


class RealTraceGraphTests(unittest.TestCase):
    """LT-WO-05 acceptance checks on experiments/wiki_rename102_v2."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.outcome = load_real_build()
        cls.graph = cls.outcome.graph
        cls.report = cls.outcome.report
        cls.schema = json.loads(CONTRACT.read_text(encoding="utf-8"))
        cls.events = graph_builder.read_jsonl(NORMALIZED)
        cls.event_by_line = {event["source_line_1based"]: event for event in cls.events}
        cls.entry_by_id = {entry["event_id"]: entry for entry in cls.graph["event_state"]}

    def test_summary_counts(self) -> None:
        summary = self.report["summary"]
        self.assertEqual(summary["event_count"], 70)
        self.assertEqual(summary["action_event_count"], 64)
        self.assertEqual(summary["action_event_count"] + summary["non_action_event_count"], 70)
        self.assertEqual(summary["node_count"], 12)
        self.assertEqual(summary["edge_count"], 17)
        self.assertEqual(summary["transition_count"], 50)
        self.assertEqual(summary["self_loop_count"], 3)
        self.assertEqual(summary["self_loop_transition_count"], 36)
        self.assertEqual(summary["event_level_capture_count"], 54)
        self.assertEqual(summary["distinct_signature_count"], 12)
        self.assertEqual(summary["signature_collision_count"], 4)
        self.assertEqual(len(self.graph["nodes"]), 12)
        self.assertEqual(len(self.graph["edges"]), 17)
        self.assertEqual(len(self.graph["self_loops"]), 3)
        self.assertEqual(len(self.graph["event_state"]), 70)
        self.assertEqual(self.report["status"], "PASS")
        self.assertEqual(self.report["schema_validation"]["valid"], True)
        self.assertEqual(len(self.report["business_assertions"]), 13)
        self.assertTrue(all(item["status"] == "PASS" for item in self.report["business_assertions"]))
        self.assertEqual(self.report["missing_details"], [])
        self.assertEqual(len(self.report["boundary_only_details"]), 14)
        self.assertEqual(len(self.report["action_edge_decisions"]), 64)
        self.assertEqual(len(self.report["pbt_marker_events"]), 6)

    def test_schema_validation_using_contract_file(self) -> None:
        errors = validate_instance(self.graph, self.schema)
        self.assertEqual(errors, [])
        self.assertEqual(validate_instance(json.loads(SMOKE_GRAPH.read_text(encoding="utf-8")), self.schema), [])

    def test_coverage_partition_and_by_event_type(self) -> None:
        coverage = self.graph["coverage"]
        level = coverage["event_level_events"]
        boundary = coverage["boundary_only_events"]
        missing = coverage["missing_events"]
        all_ids = [entry["event_id"] for entry in self.graph["event_state"]]
        self.assertEqual(len(level), 56)
        self.assertEqual(len(boundary), 14)
        self.assertEqual(len(missing), 0)
        self.assertEqual(len(level) + len(boundary) + len(missing), 70)
        self.assertEqual(set(level) | set(boundary) | set(missing), set(all_ids))
        self.assertFalse(set(level) & set(boundary))
        self.assertFalse(set(level) & set(missing))
        self.assertFalse(set(boundary) & set(missing))
        self.assertEqual(level, sorted(level, key=lambda event: self.entry_by_id[event]["source_line_1based"]))
        self.assertEqual(boundary, sorted(boundary, key=lambda event: self.entry_by_id[event]["source_line_1based"]))

        expected_boundary_lines = [20, 21, 22, 23, 24, 25, 28, 29, 30, 31, 34, 35, 36, 37]
        self.assertEqual([self.entry_by_id[event_id(line)]["source_line_1based"] for line in expected_boundary_lines], expected_boundary_lines)
        self.assertEqual([self.entry_by_id[event_id(line)]["coverage"] for line in expected_boundary_lines], ["boundary_only"] * 14)
        self.assertEqual(boundary, [event_id(line) for line in expected_boundary_lines])

        by_type = coverage["by_event_type"]
        self.assertEqual(set(by_type), {"Monkey", "Script", "ScriptInfo"})
        self.assertEqual(by_type["Monkey"], {"total": 50, "event_level": 50, "boundary_only": 0, "missing": 0})
        self.assertEqual(by_type["Script"], {"total": 14, "event_level": 0, "boundary_only": 14, "missing": 0})
        self.assertEqual(by_type["ScriptInfo"], {"total": 6, "event_level": 6, "boundary_only": 0, "missing": 0})

        action_events = [event for event in self.events if event["boundary"] == "action"]
        action_level = [event["event_id"] for event in action_events if self.entry_by_id[event["event_id"]]["coverage"] == "event_level"]
        action_boundary = [event["event_id"] for event in action_events if self.entry_by_id[event["event_id"]]["coverage"] == "boundary_only"]
        self.assertEqual(len(action_events), 64)
        self.assertEqual((len(action_level), len(action_boundary)), (50, 14))
        self.assertTrue(all(self.entry_by_id[event_id(line)]["coverage"] == "event_level" for line in range(1, 19)))
        self.assertTrue(all(self.entry_by_id[event_id(line)]["coverage"] == "event_level" for line in range(39, 71)))

    def test_script_boundary_only_never_reuses_state_or_creates_edges(self) -> None:
        edge_events = {witness for edge in self.graph["edges"] for witness in edge["events"]}
        script_entries = [entry for entry in self.graph["event_state"] if entry["event_type"] == "Script"]
        self.assertEqual(len(script_entries), 14)
        for entry in script_entries:
            self.assertEqual(entry["coverage"], "boundary_only")
            self.assertIsNone(entry["state_id"])
            self.assertIsNone(entry["pre_state_id"])
            self.assertIsNone(entry["post_state_id"])
            self.assertNotIn(entry["event_id"], edge_events)
            self.assertIsNotNone(entry["pbt_id"])
        self.assertEqual(set(script_entries[0].keys()) - {"event_id", "state_id", "coverage", "event_type", "source_line_1based", "pre_state_id", "post_state_id", "pbt_id"}, set())

        # PBT boundary markers are event-level but never create edges.
        marker_entries = [entry for entry in self.graph["event_state"] if entry["event_type"] == "ScriptInfo"]
        self.assertEqual(len(marker_entries), 6)
        for entry in marker_entries:
            self.assertEqual(entry["coverage"], "event_level")
            self.assertNotIn(entry["event_id"], edge_events)
            self.assertIsNotNone(entry["state_id"])
        self.assertEqual(marker_entries[0]["event_id"], event_id(19))
        self.assertEqual(marker_entries[0]["state_id"], "S11")
        self.assertEqual(marker_entries[0]["pre_state_id"], "S11")
        self.assertIsNone(marker_entries[0]["post_state_id"])
        for line in (26, 32, 38):
            entry = self.entry_by_id[event_id(line)]
            self.assertEqual(entry["state_id"], "S01")
            self.assertEqual(entry["post_state_id"], "S01")
            self.assertIsNone(entry["pre_state_id"])
        for line in (27, 33):
            entry = self.entry_by_id[event_id(line)]
            self.assertEqual(entry["state_id"], "S01")
            self.assertEqual(entry["pre_state_id"], "S01")
            self.assertIsNone(entry["post_state_id"])

        # The per-action decisions document exactly what happened.
        decisions = {row["event_id"]: row for row in self.report["action_edge_decisions"]}
        self.assertEqual(len(decisions), 64)
        for line in expected_script_lines():
            row = decisions[event_id(line)]
            self.assertEqual(row["event_type"], "Script")
            self.assertEqual(row["coverage"], "boundary_only")
            self.assertFalse(row["edge_created"])
            self.assertEqual(row["decision"], "NO_EDGE_BOUNDARY_ONLY")
            self.assertEqual(row["reason"], "BOUNDARY_ONLY_NO_EVENT_LEVEL_XML")
            self.assertIsNone(row["from"])
            self.assertIsNone(row["to"])
        for line in list(range(1, 19)) + list(range(39, 71)):
            row = decisions[event_id(line)]
            self.assertEqual(row["event_type"], "Monkey")
            self.assertEqual(row["coverage"], "event_level")
            self.assertTrue(row["edge_created"])
            self.assertEqual(row["decision"], "EDGE_CREATED")
            self.assertEqual((row["from"], row["to"]), (row["pre_state_id"], row["post_state_id"]))

    def test_edges_exact_set_and_counts(self) -> None:
        expected_spec = {
            ("S01", "S02"): [1],
            ("S01", "S12"): [39],
            ("S02", "S03"): [2],
            ("S03", "S03"): [3, 4, 5, 17],
            ("S03", "S04"): [6],
            ("S03", "S10"): [14],
            ("S03", "S11"): [18],
            ("S04", "S05"): [7],
            ("S05", "S06"): [8],
            ("S06", "S07"): [9],
            ("S06", "S08"): [11],
            ("S07", "S06"): [10],
            ("S08", "S09"): [12],
            ("S09", "S03"): [13],
            ("S10", "S03"): [16],
            ("S10", "S10"): [15],
            ("S12", "S12"): list(range(40, 71)),
        }
        expected_keys = sorted(expected_spec, key=lambda pair: (int(pair[0][1:]), int(pair[1][1:])))
        self.assertEqual([(edge["from"], edge["to"]) for edge in self.graph["edges"]], expected_keys)
        for edge in self.graph["edges"]:
            key = (edge["from"], edge["to"])
            self.assertEqual(edge["count"], len(edge["events"]))
            self.assertEqual(edge["events"], [event_id(line) for line in expected_spec[key]])
            lines = [self.entry_by_id[witness]["source_line_1based"] for witness in edge["events"]]
            self.assertEqual(lines, sorted(lines))
            self.assertEqual(len(lines), len(set(lines)))
            for witness in edge["events"]:
                entry = self.entry_by_id[witness]
                self.assertEqual(entry["coverage"], "event_level")
                self.assertEqual(entry["event_type"], "Monkey")
                self.assertEqual(entry["pre_state_id"], edge["from"])
                self.assertEqual(entry["post_state_id"], edge["to"])
        self.assertEqual(sum(edge["count"] for edge in self.graph["edges"]), 50)
        witness_events = [witness for edge in self.graph["edges"] for witness in edge["events"]]
        self.assertEqual(len(witness_events), len(set(witness_events)))
        self.assertEqual(set(witness_events), {event_id(line) for line in list(range(1, 19)) + list(range(39, 71))})

    def test_self_loops_mirror_edges(self) -> None:
        expected = [
            {"state_id": "S03", "count": 4, "events": [event_id(line) for line in (3, 4, 5, 17)]},
            {"state_id": "S10", "count": 1, "events": [event_id(15)]},
            {"state_id": "S12", "count": 31, "events": [event_id(line) for line in range(40, 71)]},
        ]
        self.assertEqual(self.graph["self_loops"], expected)
        edge_self_loops = [
            {"state_id": edge["from"], "count": edge["count"], "events": edge["events"]}
            for edge in self.graph["edges"]
            if edge["from"] == edge["to"]
        ]
        self.assertEqual(edge_self_loops, expected)
        self.assertEqual(sum(loop["count"] for loop in expected), 36)

    def test_nodes_signature_resource_ids_and_visit_count(self) -> None:
        expected_nodes = [
            ("S01", "cc3bda1eca", 61, 1, 7),
            ("S02", "b8fce603e7", 25, 1, 2),
            ("S03", "6f78528f5a", 38, 2, 10),
            ("S04", "34aaa64030", 31, 6, 2),
            ("S05", "f3660d1e25", 34, 7, 2),
            ("S06", "c60dae142c", 31, 8, 4),
            ("S07", "7c742bf8fc", 83, 9, 2),
            ("S08", "d0e263b3a5", 34, 11, 2),
            ("S09", "1f1fa66943", 33, 12, 2),
            ("S10", "384944c237", 20, 14, 3),
            ("S11", "a48b1609a1", 67, 18, 2),
            ("S12", "5209e4ed61", 21, 39, 32),
        ]
        self.assertEqual(len(self.graph["nodes"]), len(expected_nodes))
        for node, (state_id, signature, rid_count, first_line, visits) in zip(self.graph["nodes"], expected_nodes):
            self.assertEqual(node["state_id"], state_id)
            self.assertEqual(node["signature"], signature)
            self.assertEqual(node["resource_id_count"], rid_count)
            self.assertEqual(node["first_event"], event_id(first_line))
            self.assertEqual(node["visit_count"], visits)
            self.assertEqual(len(node["resource_ids"]), rid_count)
            self.assertEqual(node["resource_ids"], sorted(set(node["resource_ids"])))
            recomputed = hashlib.md5("\n".join(node["resource_ids"]).encode("utf-8")).hexdigest()[:10]
            self.assertEqual(recomputed, signature)

        # Recompute visit_count/first_event independently from event_state.
        self.assertEqual(len(self.graph["nodes"]), len({node["signature"] for node in self.graph["nodes"]}))
        for node in self.graph["nodes"]:
            observing = [
                entry
                for entry in self.graph["event_state"]
                if node["state_id"] in {entry["state_id"], entry["pre_state_id"], entry["post_state_id"]}
            ]
            self.assertEqual(node["visit_count"], len({entry["event_id"] for entry in observing}))
            first = min(observing, key=lambda entry: (entry["source_line_1based"], entry["event_id"]))
            self.assertEqual(node["first_event"], first["event_id"])
        self.assertEqual(self.graph["nodes"][0]["visit_count"], 7)
        self.assertEqual(
            {entry["source_line_1based"] for entry in self.graph["event_state"] if "S01" in {entry["state_id"], entry["pre_state_id"], entry["post_state_id"]}},
            {1, 26, 27, 32, 33, 38, 39},
        )

    def test_event_to_state_mapping(self) -> None:
        expected = {
            1: ("event_level", "S02", "S01", "S02"),
            2: ("event_level", "S03", "S02", "S03"),
            3: ("event_level", "S03", "S03", "S03"),
            18: ("event_level", "S11", "S03", "S11"),
            19: ("event_level", "S11", "S11", None),
            20: ("boundary_only", None, None, None),
            24: ("boundary_only", None, None, None),
            26: ("event_level", "S01", None, "S01"),
            27: ("event_level", "S01", "S01", None),
            30: ("boundary_only", None, None, None),
            32: ("event_level", "S01", None, "S01"),
            33: ("event_level", "S01", "S01", None),
            36: ("boundary_only", None, None, None),
            38: ("event_level", "S01", None, "S01"),
            39: ("event_level", "S12", "S01", "S12"),
            40: ("event_level", "S12", "S12", "S12"),
            44: ("event_level", "S12", "S12", "S12"),
            52: ("event_level", "S12", "S12", "S12"),
            70: ("event_level", "S12", "S12", "S12"),
        }
        for line, (coverage, state, pre, post) in expected.items():
            entry = self.entry_by_id[event_id(line)]
            self.assertEqual(
                (entry["coverage"], entry["state_id"], entry["pre_state_id"], entry["post_state_id"]),
                (coverage, state, pre, post),
                f"source line {line}",
            )
            self.assertEqual(entry["source_line_1based"], line)

        # Consecutive observed states chain through pre/post captures (no hidden transition).
        self.assertEqual(self.entry_by_id[event_id(1)]["post_state_id"], self.entry_by_id[event_id(2)]["pre_state_id"])
        self.assertEqual(self.entry_by_id[event_id(18)]["post_state_id"], self.entry_by_id[event_id(19)]["pre_state_id"])
        self.assertEqual(self.entry_by_id[event_id(26)]["post_state_id"], self.entry_by_id[event_id(27)]["pre_state_id"])
        self.assertEqual(self.entry_by_id[event_id(32)]["post_state_id"], self.entry_by_id[event_id(33)]["pre_state_id"])
        self.assertEqual(self.entry_by_id[event_id(38)]["post_state_id"], self.entry_by_id[event_id(39)]["pre_state_id"])
        for line in (39, 40, 44, 52, 70):
            entry = self.entry_by_id[event_id(line)]
            self.assertEqual(entry["event_type"], "Monkey")
            self.assertEqual(entry["state_id"], entry["post_state_id"])
        for line in expected_script_lines():
            entry = self.entry_by_id[event_id(line)]
            self.assertEqual(entry["event_type"], "Script")
            self.assertEqual(entry["coverage"], "boundary_only")
            self.assertEqual(entry["pbt_id"], "pbt-01" if line <= 25 else "pbt-02" if line <= 31 else "pbt-03")
        # Every Monkey event is event_level; every Script event boundary_only; every ScriptInfo event event_level.
        for event in self.events:
            entry = self.entry_by_id[event["event_id"]]
            if event["boundary"] == "action" and event["action"] is not None and entry["event_type"] == "Monkey":
                self.assertEqual(entry["coverage"], "event_level")
        self.assertEqual({e["source_line_1based"] for e in self.graph["event_state"] if e["event_type"] == "ScriptInfo"}, {19, 26, 27, 32, 33, 38})

    def test_signature_collision_report(self) -> None:
        collisions = {item["signature"]: item for item in self.report["signature_collisions"]}
        self.assertEqual(set(collisions), {"cc3bda1eca", "6f78528f5a", "c60dae142c", "5209e4ed61"})
        self.assertEqual(self.report["summary"]["signature_collision_groups"], ["cc3bda1eca", "6f78528f5a", "c60dae142c", "5209e4ed61"])
        self.assertEqual(len(self.report["signature_groups"]), 12)

        cc = collisions["cc3bda1eca"]
        self.assertEqual(cc["state_id"], "S01")
        self.assertEqual(cc["resource_id_count"], 61)
        self.assertEqual(cc["capture_count"], 4)
        self.assertEqual(cc["distinct_all_text_fingerprints"], 4)
        self.assertTrue(cc["item_title_divergence"])
        self.assertEqual(cc["content_risk"], "item_title_divergence")
        expected_titles = {
            ("alpha", "beta", "gamma"),
            ("beta", "gamma", "s];Tv)|["),
            (":xXL", "gamma", "s];Tv)|["),
            (":xXL", "f}&(", "s];Tv)|["),
        }
        self.assertEqual({tuple(titles) for titles in cc["distinct_item_title_lists"]}, expected_titles)
        self.assertEqual(
            [item["xml"] for item in cc["captures"]],
            [
                "xml/0-145942727-00001.xml",
                "xml/18-150126724-00020.xml",
                "xml/18-150152542-00021.xml",
                "xml/18-150218899-00022.xml",
            ],
        )
        self.assertEqual(
            [item["event_ids"] for item in cc["captures"]],
            [
                [event_id(1)],
                [event_id(26), event_id(27)],
                [event_id(32), event_id(33)],
                [event_id(38), event_id(39)],
            ],
        )
        self.assertIn("alpha", cc["distinct_text_values"])
        self.assertIn(":xXL", cc["distinct_text_values"])
        self.assertIn("f}&(", cc["distinct_text_values"])
        self.assertIn("s];Tv)|[", cc["distinct_text_values"])

        s03 = collisions["6f78528f5a"]
        self.assertEqual(s03["state_id"], "S03")
        self.assertEqual(s03["capture_count"], 7)
        self.assertEqual(s03["distinct_all_text_fingerprints"], 3)
        self.assertEqual(s03["distinct_app_text_fingerprints"], 2)
        self.assertFalse(s03["item_title_divergence"])

        s06 = collisions["c60dae142c"]
        self.assertEqual(s06["state_id"], "S06")
        self.assertEqual(s06["capture_count"], 2)
        self.assertEqual(s06["distinct_all_text_fingerprints"], 2)
        self.assertEqual(s06["distinct_app_text_fingerprints"], 1)
        self.assertFalse(s06["item_title_divergence"])
        self.assertEqual(s06["content_risk"], "system_ui_or_non_app_text_divergence")

        s12 = collisions["5209e4ed61"]
        self.assertEqual(s12["state_id"], "S12")
        self.assertEqual(s12["capture_count"], 32)
        self.assertEqual(s12["distinct_all_text_fingerprints"], 10)
        self.assertFalse(s12["item_title_divergence"])

        # Every capture is accounted for exactly once.
        self.assertEqual(sum(group["capture_count"] for group in self.report["signature_groups"]), 54)
        self.assertEqual(sum(group["observation_count"] for group in self.report["signature_groups"]), 106)

    def test_committed_smoke_artifacts_match_fresh_build(self) -> None:
        self.assertTrue(SMOKE_GRAPH.is_file(), f"missing smoke artifact: {SMOKE_GRAPH}")
        self.assertTrue(SMOKE_REPORT.is_file(), f"missing smoke report: {SMOKE_REPORT}")
        committed_graph = json.loads(SMOKE_GRAPH.read_text(encoding="utf-8"))
        self.assertEqual(committed_graph, self.graph)
        committed_report = json.loads(SMOKE_REPORT.read_text(encoding="utf-8"))
        self.assertEqual(committed_report["status"], "PASS")
        self.assertEqual(committed_report["summary"], self.report["summary"])
        self.assertEqual(committed_report["action_edge_decisions"], self.report["action_edge_decisions"])
        self.assertEqual(committed_report["boundary_only_details"], self.report["boundary_only_details"])
        self.assertEqual(committed_report["signature_collisions"], self.report["signature_collisions"])
        self.assertEqual(committed_report["business_assertions"], self.report["business_assertions"])
        self.assertEqual(committed_report["artifacts"]["graph_sha256"], self.outcome.graph_sha256)
        self.assertEqual(hashlib.sha256(SMOKE_GRAPH.read_bytes()).hexdigest(), self.outcome.graph_sha256)

    def test_cli_writes_artifacts_and_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "graph.json"
            report = Path(tmp) / "report.json"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = graph_builder.main(["--output", str(output), "--report", str(report)])
            self.assertEqual(code, 0)
            self.assertTrue(output.is_file())
            self.assertTrue(report.is_file())
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["status"], "PASS")
            self.assertEqual(payload["node_count"], 12)
            self.assertEqual(payload["edge_count"], 17)
            self.assertEqual(payload["self_loop_count"], 3)
            self.assertEqual(payload["coverage_all"], {"event_level": 56, "boundary_only": 14, "missing": 0})
            self.assertEqual(payload["coverage_actions"], {"event_level": 50, "boundary_only": 14, "missing": 0})
            first_bytes = output.read_bytes()
            self.assertEqual(hashlib.sha256(first_bytes).hexdigest(), self.outcome.graph_sha256)
            # Second build in the same directory must be byte-identical.
            stdout2 = io.StringIO()
            with contextlib.redirect_stdout(stdout2):
                code2 = graph_builder.main(["--output", str(output), "--report", str(report)])
            self.assertEqual(code2, 0)
            self.assertEqual(output.read_bytes(), first_bytes)
            written_report = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(written_report["status"], "PASS")
            self.assertEqual(written_report["schema_validation"]["valid"], True)


def expected_script_lines() -> list[int]:
    return [20, 21, 22, 23, 24, 25, 28, 29, 30, 31, 34, 35, 36, 37]


class MissingFrameGraphTests(unittest.TestCase):
    """Synthetic frames exercise missing/partial/boundary-only semantics."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        xml_dir = base / "xml"
        xml_dir.mkdir()
        (xml_dir / "a.xml").write_text(
            '<hierarchy rotation="0"><node package="org.wikipedia.alpha" resource-id="app:id/a" class="android.widget.TextView" text="A" /></hierarchy>',
            encoding="utf-8",
        )
        (xml_dir / "b.xml").write_text(
            '<hierarchy rotation="0"><node package="org.wikipedia.alpha" resource-id="app:id/b" class="android.widget.TextView" text="B" /></hierarchy>',
            encoding="utf-8",
        )
        (xml_dir / "c.xml").write_text(
            '<hierarchy rotation="0"><node package="org.wikipedia.alpha" resource-id="app:id/c" class="android.widget.TextView" text="C" /></hierarchy>',
            encoding="utf-8",
        )
        (xml_dir / "d.xml").write_text(
            '<hierarchy rotation="0"><node package="org.wikipedia.alpha" class="android.widget.FrameLayout" text="D" /></hierarchy>',
            encoding="utf-8",
        )

        specs = [
            # id, line, boundary, action, pbt_id, type, pre, post, start_xml, end_xml, event_level
            ("e1", 1, "pbt_start", None, "pbt-01", "ScriptInfo", "xml/a.xml", None, None, None, True),
            ("e2", 2, "action", "click", "pbt-01", "Script", None, None, "xml/a.xml", "xml/b.xml", False),
            ("e3", 3, "action", "click", None, "Monkey", "xml/a.xml", "xml/b.xml", None, None, True),
            ("e4", 4, "action", "click", None, "Monkey", "xml/b.xml", "xml/missing-post.xml", None, None, True),
            ("e5", 5, "action", "click", None, "Monkey", "xml/missing-pre.xml", "xml/c.xml", None, None, True),
            ("e6", 6, "action", "click", None, "Monkey", "xml/c.xml", "xml/c.xml", None, None, True),
            ("e7", 7, "action", "click", "pbt-01", "Script", None, None, "xml/missing-start.xml", "xml/missing-end.xml", False),
            ("e8", 8, "pbt_start", None, "pbt-01", "ScriptInfo", "xml/missing-pre.xml", None, None, None, True),
            ("e9", 9, "action", "click", None, "Monkey", "xml/c.xml", "xml/d.xml", None, None, True),
            ("e10", 10, "pbt_fail", None, "pbt-01", "ScriptInfo", None, "xml/d.xml", None, None, True),
            ("e11", 11, "action", "click", None, "Monkey", "xml/d.xml", "xml/c.xml", None, None, True),
            # Partial boundary context: start boundary resolves, end boundary is missing -> boundary_only with
            # an explicit unresolved reference (never a state and never an edge).
            ("e12", 12, "action", "click", "pbt-01", "Script", None, None, "xml/c.xml", "xml/missing-end.xml", False),
        ]
        cls.events: list[dict] = []
        cls.mappings: list[dict] = []
        for eid, line, boundary, action, pbt_id, event_type, pre, post, start_xml, end_xml, event_level in specs:
            cls.events.append(
                {
                    "schema_version": "ar-event-1",
                    "event_id": eid,
                    "source_line_1based": line,
                    "source_idx_0based": line - 1,
                    "monkey_steps_count": 1,
                    "pbt_id": pbt_id,
                    "boundary": boundary,
                    "action": action,
                    "payload": {},
                    "locator_hints": {"resource_id": None, "content_desc": None, "text": None, "class_name": None, "bounds": None},
                    "evidence_refs": {"pre_xml": pre, "post_xml": post, "screenshot": None},
                }
            )
            cls.mappings.append(
                {
                    "event_id": eid,
                    "source_line_1based": line,
                    "source_event": {"Type": event_type, "MonkeyStepsCount": 1},
                    "xml_mapping": {
                        "event_level_xml_available": event_level,
                        "pre_xml": pre,
                        "post_xml": post,
                        "pbt_start_xml": start_xml,
                        "pbt_end_xml": end_xml,
                    },
                }
            )
        cls.schema = json.loads(CONTRACT.read_text(encoding="utf-8"))
        store = graph_builder.XmlFrameStore(base)
        cls.graph, cls.report = graph_builder.build_graph(
            cls.events,
            cls.mappings,
            store,
            trace_id="selftest_missing",
            source_trace_sha256="a" * 64,
            normalized_trace_sha256="b" * 64,
            contract_schema=cls.schema,
        )
        cls.entries = {entry["event_id"]: entry for entry in cls.graph["event_state"]}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_schema_and_assertions_pass(self) -> None:
        self.assertEqual(validate_instance(self.graph, self.schema), [])
        self.assertEqual(self.report["status"], "PASS")
        self.assertTrue(all(item["status"] == "PASS" for item in self.report["business_assertions"]))

    def test_missing_frames_are_explicit_and_never_reuse_previous_state(self) -> None:
        coverage = self.graph["coverage"]
        self.assertEqual(coverage["event_level_events"], ["e1", "e3", "e5", "e6", "e9", "e10", "e11"])
        self.assertEqual(coverage["boundary_only_events"], ["e2", "e12"])
        self.assertEqual(coverage["missing_events"], ["e4", "e7", "e8"])
        self.assertEqual(
            coverage["by_event_type"],
            {
                "Monkey": {"total": 6, "event_level": 5, "boundary_only": 0, "missing": 1},
                "Script": {"total": 3, "event_level": 0, "boundary_only": 2, "missing": 1},
                "ScriptInfo": {"total": 3, "event_level": 2, "boundary_only": 0, "missing": 1},
            },
        )
        for eid in ("e4", "e7", "e8"):
            entry = self.entries[eid]
            self.assertEqual(entry["coverage"], "missing")
            self.assertIsNone(entry["state_id"])
            self.assertIsNone(entry["pre_state_id"])
            self.assertIsNone(entry["post_state_id"])
        missing = {item["event_id"]: item for item in self.report["missing_details"]}
        self.assertEqual(set(missing), {"e4", "e7", "e8"})
        self.assertIn("post_xml_unresolved:FILE_NOT_FOUND", missing["e4"]["missing_reason"])
        self.assertIn("pre_xml_unresolved:FILE_NOT_FOUND", missing["e8"]["missing_reason"])
        self.assertEqual(missing["e7"]["missing_reason"], "no_event_level_xml_and_no_resolved_boundary_context")
        self.assertEqual(len(missing["e7"]["boundary_context"]), 2)
        self.assertFalse(any(item["resolved"] for item in missing["e7"]["boundary_context"]))

        # e4's pre frame is xml/b.xml (state S02) but the event-level post is missing.
        # It must be marked missing and must not reuse S02 or create an edge.
        edges = {(edge["from"], edge["to"]): edge["events"] for edge in self.graph["edges"]}
        self.assertEqual(edges[("S01", "S02")], ["e3"])  # not e2 and not e4
        self.assertNotIn("e2", [w for witnesses in edges.values() for w in witnesses])
        self.assertNotIn("e4", [w for witnesses in edges.values() for w in witnesses])
        self.assertNotIn("e7", [w for witnesses in edges.values() for w in witnesses])
        self.assertNotIn("e8", [w for witnesses in edges.values() for w in witnesses])

    def test_boundary_only_event_has_no_state_and_no_edge(self) -> None:
        entry = self.entries["e2"]
        self.assertEqual(entry["coverage"], "boundary_only")
        self.assertIsNone(entry["state_id"])
        self.assertIsNone(entry["pre_state_id"])
        self.assertIsNone(entry["post_state_id"])
        self.assertEqual(len(self.report["boundary_only_details"]), 2)
        detail = self.report["boundary_only_details"][0]
        self.assertEqual(detail["event_id"], "e2")
        self.assertTrue(all(ctx["resolved"] for ctx in detail["boundary_context"]))
        self.assertEqual({ctx["xml"] for ctx in detail["boundary_context"]}, {"xml/a.xml", "xml/b.xml"})
        decision = next(row for row in self.report["action_edge_decisions"] if row["event_id"] == "e2")
        self.assertFalse(decision["edge_created"])
        self.assertEqual(decision["decision"], "NO_EDGE_BOUNDARY_ONLY")

    def test_partial_boundary_context_is_boundary_only_with_explicit_unresolved_ref(self) -> None:
        entry = self.entries["e12"]
        self.assertEqual(entry["coverage"], "boundary_only")
        self.assertIsNone(entry["state_id"])
        self.assertIsNone(entry["pre_state_id"])
        self.assertIsNone(entry["post_state_id"])
        detail = next(item for item in self.report["boundary_only_details"] if item["event_id"] == "e12")
        context = {ctx["xml"]: ctx for ctx in detail["boundary_context"]}
        self.assertEqual(set(context), {"xml/c.xml", "xml/missing-end.xml"})
        self.assertTrue(context["xml/c.xml"]["resolved"])
        self.assertFalse(context["xml/missing-end.xml"]["resolved"])
        self.assertEqual(context["xml/missing-end.xml"]["error"], "FILE_NOT_FOUND")
        decision = next(row for row in self.report["action_edge_decisions"] if row["event_id"] == "e12")
        self.assertFalse(decision["edge_created"])
        self.assertEqual(decision["decision"], "NO_EDGE_BOUNDARY_ONLY")
        self.assertEqual(decision["coverage"], "boundary_only")
        self.assertNotIn("e12", {witness for edge in self.graph["edges"] for witness in edge["events"]})

    def test_partial_capture_marks_event_level_but_creates_no_edge(self) -> None:
        entry = self.entries["e5"]
        self.assertEqual(entry["coverage"], "event_level")
        self.assertEqual(entry["state_id"], "S03")
        self.assertIsNone(entry["pre_state_id"])
        self.assertEqual(entry["post_state_id"], "S03")
        decision = next(row for row in self.report["action_edge_decisions"] if row["event_id"] == "e5")
        self.assertFalse(decision["edge_created"])
        self.assertEqual(decision["decision"], "NO_EDGE_PARTIAL")
        self.assertEqual(decision["reason"], "PRE_STATE_UNAVAILABLE")
        self.assertEqual(self.entries["e10"]["state_id"], "S04")  # pbt_fail post capture
        self.assertIsNone(self.entries["e10"]["pre_state_id"])
        self.assertEqual(self.entries["e1"]["state_id"], "S01")
        self.assertEqual(self.entries["e1"]["pre_state_id"], "S01")
        self.assertIsNone(self.entries["e1"]["post_state_id"])

    def test_nodes_edges_self_loops_and_empty_signature(self) -> None:
        nodes = self.graph["nodes"]
        self.assertEqual([node["state_id"] for node in nodes], ["S01", "S02", "S03", "S04"])
        self.assertEqual(
            [node["signature"] for node in nodes],
            [
                hashlib.md5(b"app:id/a").hexdigest()[:10],
                hashlib.md5(b"app:id/b").hexdigest()[:10],
                hashlib.md5(b"app:id/c").hexdigest()[:10],
                "d41d8cd98f",
            ],
        )
        self.assertEqual([node["resource_id_count"] for node in nodes], [1, 1, 1, 0])
        self.assertEqual(nodes[3]["resource_ids"], [])
        self.assertEqual([node["visit_count"] for node in nodes], [2, 1, 4, 3])
        self.assertEqual([node["first_event"] for node in nodes], ["e1", "e3", "e5", "e9"])

        edges = {(edge["from"], edge["to"]): edge for edge in self.graph["edges"]}
        self.assertEqual(set(edges), {("S01", "S02"), ("S03", "S03"), ("S03", "S04"), ("S04", "S03")})
        self.assertEqual(edges[("S01", "S02")]["events"], ["e3"])
        self.assertEqual(edges[("S03", "S03")]["events"], ["e6"])
        self.assertEqual(edges[("S03", "S04")]["events"], ["e9"])
        self.assertEqual(edges[("S04", "S03")]["events"], ["e11"])
        self.assertEqual(
            self.graph["self_loops"],
            [{"state_id": "S03", "count": 1, "events": ["e6"]}],
        )
        self.assertEqual(self.report["summary"]["transition_count"], 4)
        self.assertEqual(self.report["summary"]["self_loop_transition_count"], 1)
        self.assertEqual(self.report["signature_collisions"], [])
        self.assertEqual(self.report["summary"]["coverage"]["action_events"], {"event_level": 5, "boundary_only": 2, "missing": 2})
        self.assertEqual(self.report["summary"]["action_event_count"], 9)
        decisions = {row["event_id"]: row for row in self.report["action_edge_decisions"]}
        self.assertEqual(len(decisions), 9)
        self.assertTrue(decisions["e6"]["edge_created"])
        self.assertEqual(decisions["e4"]["decision"], "NO_EDGE_MISSING")
        self.assertEqual(decisions["e7"]["decision"], "NO_EDGE_MISSING")
        self.assertEqual(decisions["e12"]["decision"], "NO_EDGE_BOUNDARY_ONLY")


if __name__ == "__main__":
    unittest.main()
