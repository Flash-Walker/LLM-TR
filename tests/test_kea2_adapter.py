from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agentic_replayer.errors import UnsupportedActionError
from agentic_replayer.kea2_adapter import organize_trace
from agentic_replayer.trace_compiler import compile_trace_bytes
from agentic_replayer.trace_schema import TraceEvent

ROOT = Path(__file__).resolve().parents[1]
TEMP_ROOT = ROOT / ".test-tmp"
TEMP_ROOT.mkdir(exist_ok=True)
REAL_PACKAGE = Path(r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2")
REAL_ORGANIZED = ROOT / "experiments" / "wiki_rename102_v2" / "organized"


def raw_event(event_type, time_value, step, info, screenshot):
    return {
        "Type": event_type,
        "MonkeyStepsCount": step,
        "Time": time_value,
        "Info": json.dumps(info, ensure_ascii=False),
        "Screenshot": screenshot,
    }


def synthetic_events():
    return [
        raw_event("Monkey", "2026-10-08 00:00:00.500", 1, {
            "act": "CLICK", "text": "", "widget": json.dumps({
                "bounds": "[0,0][10,10]", "class": "android.widget.Button",
                "content-desc": "", "resource-id": "create", "text": "Create",
            }),
        }, "one.png"),
        raw_event("ScriptInfo", "2026-10-08 00:00:01.100", 1, {
            "propName": "Demo.test", "startStepsCount": 1, "state": "start",
        }, "start.png"),
        raw_event("Script", "2026-10-08 00:00:02.000", 1, {
            "jsonrpc": "2.0", "id": 1, "method": "click", "params": [1, 2],
        }, "click.png"),
        raw_event("Script", "2026-10-08 00:00:03.000", 1, {
            "jsonrpc": "2.0", "id": 1, "method": "setText",
            "params": [{"resourceId": "title"}, "f}&(<%xW"],
        }, "text.png"),
        raw_event("ScriptInfo", "2026-10-08 00:00:04.500", 1, {
            "propName": "Demo.test", "startStepsCount": 1, "state": "fail",
        }, "fail.png"),
        raw_event("Monkey", "2026-10-08 00:00:05.500", 2, {
            "act": "BACK", "text": "", "widget": "",
        }, "two.png"),
    ]


def make_package(root: Path, *, include_pbt_end=True) -> Path:
    package = root / "package"
    (package / "screenshots").mkdir(parents=True)
    (package / "xml").mkdir()
    events = synthetic_events()
    (package / "steps.log").write_text(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events), encoding="utf-8"
    )
    for event in events:
        (package / "screenshots" / event["Screenshot"]).write_bytes(b"offline fixture")
    captures = [
        ("0-080000000-00001.xml", "initial"),
        ("1-080001000-00002.xml", "before-pbt"),
    ]
    if include_pbt_end:
        captures.append(("1-080005000-00003.xml", "after-pbt"))
    captures.append((
        "2-080006000-00004.xml" if include_pbt_end else "2-080006000-00003.xml",
        "monkey-two",
    ))
    for name, content in captures:
        (package / "xml" / name).write_text(f"<hierarchy><node text='{content}'/></hierarchy>", encoding="utf-8")
    for step in (0, 1, 2):
        matching = [item for item in captures if item[0].startswith(f"{step}-")]
        content = matching[-1][1]
        (package / "xml" / f"{step}.xml").write_text(
            f"<hierarchy><node text='{content}'/></hierarchy>", encoding="utf-8"
        )
    return package


def read_jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class SyntheticAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=TEMP_ROOT)
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_synthetic_mapping_distinguishes_event_and_pbt_boundaries(self):
        package = make_package(self.root)
        output = self.root / "organized"
        report = organize_trace(package, "synthetic", output)
        normalized = read_jsonl(output / "normalized.jsonl")
        source_map = read_jsonl(output / "source_map.jsonl")
        self.assertEqual(report["events"], 6)
        self.assertTrue(report["lossless_checks_passed"])
        self.assertEqual(report["xml_captures"]["unresolved"], [])
        self.assertEqual(normalized[0]["evidence_refs"]["pre_xml"], "xml/0-080000000-00001.xml")
        self.assertEqual(normalized[0]["evidence_refs"]["post_xml"], "xml/1-080001000-00002.xml")
        self.assertEqual(normalized[3]["payload"], {"text": "f}&(<%xW"})
        self.assertEqual(normalized[3]["locator_hints"]["resource_id"], "title")
        for index in (2, 3):
            self.assertIsNone(normalized[index]["evidence_refs"]["pre_xml"])
            self.assertIsNone(normalized[index]["evidence_refs"]["post_xml"])
            mapping = source_map[index]["xml_mapping"]
            self.assertEqual(mapping["status"], "PBT_BOUNDARY_CONTEXT_ONLY")
            self.assertEqual(mapping["pbt_start_xml"], "xml/1-080001000-00002.xml")
            self.assertEqual(mapping["pbt_end_xml"], "xml/1-080005000-00003.xml")
        self.assertEqual(normalized[4]["boundary"], "pbt_fail")
        self.assertEqual(normalized[4]["evidence_refs"]["post_xml"], "xml/1-080005000-00003.xml")
        self.assertEqual(normalized[5]["evidence_refs"]["pre_xml"], "xml/1-080005000-00003.xml")
        self.assertEqual(normalized[5]["action"], "back")

    def test_missing_pbt_end_capture_is_explicit_and_pre_state_becomes_unresolved(self):
        package = make_package(self.root, include_pbt_end=False)
        output = self.root / "organized"
        report = organize_trace(package, "synthetic", output)
        normalized = read_jsonl(output / "normalized.jsonl")
        source_map = read_jsonl(output / "source_map.jsonl")
        self.assertEqual(report["xml_captures"]["unresolved"][0]["reason"], "PBT_END_XML_NOT_FOUND")
        self.assertIsNone(normalized[4]["evidence_refs"]["post_xml"])
        self.assertIsNone(source_map[2]["xml_mapping"]["pbt_end_xml"])
        self.assertIsNone(normalized[5]["evidence_refs"]["pre_xml"])
        self.assertTrue(source_map[5]["xml_mapping"]["pre_xml_unresolved"])


@unittest.skipUnless(REAL_ORGANIZED.is_dir(), "organized real trace has not been generated")
class RealTraceOrganizationTests(unittest.TestCase):
    def test_real_trace_is_lossless_and_all_references_resolve(self):
        normalized = read_jsonl(REAL_ORGANIZED / "normalized.jsonl")
        source_map = read_jsonl(REAL_ORGANIZED / "source_map.jsonl")
        original = [json.loads(line) for line in (REAL_PACKAGE / "steps.log").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(normalized), len(source_map), len(original))
        self.assertEqual(len(normalized), 70)
        self.assertEqual([record["source_event"] for record in source_map], original)
        self.assertEqual([event["source_line_1based"] for event in normalized], list(range(1, 71)))
        self.assertEqual([event["source_idx_0based"] for event in normalized], list(range(70)))
        self.assertEqual(len({event["event_id"] for event in normalized}), 70)
        for event in normalized:
            TraceEvent.from_dict(event)
            for key, reference in event["evidence_refs"].items():
                if reference is not None:
                    self.assertTrue((REAL_PACKAGE / reference).is_file(), (event["event_id"], key, reference))
        monkey = [event for event in normalized if original[event["source_idx_0based"]]["Type"] == "Monkey"]
        scripts = [event for event in normalized if original[event["source_idx_0based"]]["Type"] == "Script"]
        self.assertEqual(len(monkey), 50)
        self.assertTrue(all(event["evidence_refs"]["post_xml"] for event in monkey))
        self.assertEqual(len(scripts), 14)
        self.assertTrue(all(event["evidence_refs"]["pre_xml"] is None for event in scripts))
        self.assertTrue(all(event["evidence_refs"]["post_xml"] is None for event in scripts))
        for event in scripts:
            mapping = source_map[event["source_idx_0based"]]["xml_mapping"]
            self.assertEqual(mapping["status"], "PBT_BOUNDARY_CONTEXT_ONLY")
            self.assertTrue(mapping["pbt_start_xml"])
            self.assertTrue(mapping["pbt_end_xml"])
        self.assertEqual(normalized[35]["payload"], {"text": "f}&(<%xW"})
        self.assertEqual(normalized[35]["source_line_1based"], 36)
        self.assertEqual(normalized[35]["monkey_steps_count"], 18)
        self.assertEqual(normalized[37]["evidence_refs"]["post_xml"], "xml/18-150218899-00022.xml")

    def test_real_trace_remains_fail_closed_in_p0(self):
        with self.assertRaises(UnsupportedActionError) as caught:
            compile_trace_bytes((REAL_ORGANIZED / "normalized.jsonl").read_bytes())
        self.assertIn("scroll_left_right", str(caught.exception))
        report = json.loads((REAL_ORGANIZED / "organization_report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["p0_compile"]["error_code"], "UNSUPPORTED_ACTION")
        self.assertEqual(report["xml_captures"]["unresolved"], [])
        self.assertEqual(report["xml_captures"]["script_event_level_xml"], 0)
        self.assertEqual(report["pbt_rounds_detail"][2]["start_xml"], "xml/18-150152542-00021.xml")
        self.assertEqual(report["pbt_rounds_detail"][2]["end_xml"], "xml/18-150218899-00022.xml")


if __name__ == "__main__":
    unittest.main()
