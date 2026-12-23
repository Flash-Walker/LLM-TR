from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET


class VerificationError(RuntimeError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def hash_stream(stream) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hash_stream(stream)


def load_events(path: Path) -> list[dict]:
    events = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        event = json.loads(line)
        require(isinstance(event, dict), f"steps.log line {line_number} is not an object")
        info = event.get("Info")
        if isinstance(info, str) and info:
            event["_parsed_info"] = json.loads(info)
        else:
            event["_parsed_info"] = {}
        event["_line"] = line_number
        events.append(event)
    return events


def verify(package_dir: Path, zip_path: Path) -> dict:
    package_dir = package_dir.resolve()
    zip_path = zip_path.resolve()
    manifest_path = package_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    require(manifest.get("schema") == "llm-tr/trace-package@v1", "unexpected package schema")
    require(manifest.get("trace_id") == "wiki_rename102_v2", "unexpected trace identity")

    events = load_events(package_dir / "steps.log")
    event_types = Counter(event.get("Type") for event in events)
    states = Counter(
        event["_parsed_info"].get("state")
        for event in events if event.get("Type") == "ScriptInfo"
    )
    monkey_actions = Counter(
        event["_parsed_info"].get("act")
        for event in events if event.get("Type") == "Monkey"
    )
    script_methods = Counter(
        event["_parsed_info"].get("method")
        for event in events if event.get("Type") == "Script"
    )
    expected_trace = manifest["trace"]
    require(len(events) == expected_trace["events"] == 70, "event count mismatch")
    require(dict(event_types) == expected_trace["event_types"], "event type counts mismatch")
    require(dict(states) == expected_trace["scriptinfo_states"], "ScriptInfo state counts mismatch")
    require(event_types["Monkey"] + event_types["Script"] == expected_trace["gui_actions"], "GUI action count mismatch")

    screenshots = sorted((package_dir / "screenshots").glob("*.png"))
    require(len(screenshots) == expected_trace["screenshot_files"], "screenshot count mismatch")
    missing_screenshots = []
    for event in events:
        screenshot = event.get("Screenshot")
        if screenshot:
            require(Path(screenshot).name == screenshot, f"unsafe screenshot reference at line {event['_line']}")
            if not (package_dir / "screenshots" / screenshot).is_file():
                missing_screenshots.append(screenshot)
    require(not missing_screenshots, f"missing screenshots: {missing_screenshots}")

    xml_files = sorted((package_dir / "xml").glob("*.xml"))
    for xml_path in xml_files:
        ET.parse(xml_path)
    xml_png_files = sorted((package_dir / "xml").glob("*.png"))
    require(len(xml_files) == expected_trace["accessibility_xml_files"], "accessibility XML count mismatch")
    require(len(xml_png_files) == expected_trace["xml_state_png_files"], "XML-state PNG count mismatch")

    key_file_results = {}
    for relative, expected in manifest["key_files"].items():
        path = package_dir / relative
        require(path.is_file(), f"missing key file: {relative}")
        actual_bytes = path.stat().st_size
        actual_hash = file_sha256(path)
        require(actual_bytes == expected["bytes"], f"byte count mismatch: {relative}")
        require(actual_hash.lower() == expected["sha256"].lower(), f"sha256 mismatch: {relative}")
        key_file_results[relative] = {"bytes": actual_bytes, "sha256": actual_hash}

    with zipfile.ZipFile(zip_path) as archive:
        require(archive.testzip() is None, "ZIP CRC check failed")
        archive_names = sorted(info.filename for info in archive.infolist() if not info.is_dir())
        require(len(archive_names) == len(set(archive_names)), "ZIP contains duplicate paths")
        disk_files = sorted(path for path in package_dir.rglob("*") if path.is_file())
        expected_names = sorted(
            f"{package_dir.name}/{path.relative_to(package_dir).as_posix()}" for path in disk_files
        )
        require(archive_names == expected_names, "ZIP and directory file sets differ")
        for path in disk_files:
            relative = path.relative_to(package_dir).as_posix()
            archive_name = f"{package_dir.name}/{relative}"
            with archive.open(archive_name) as stream:
                zipped_hash = hash_stream(stream)
            require(zipped_hash == file_sha256(path), f"ZIP content differs from directory: {relative}")

    return {
        "schema": "ar-trace-package-verification-1",
        "status": "PASS",
        "trace_id": manifest["trace_id"],
        "package_dir": str(package_dir),
        "zip_path": str(zip_path),
        "zip_bytes": zip_path.stat().st_size,
        "zip_sha256": file_sha256(zip_path),
        "manifest_sha256": file_sha256(manifest_path),
        "events": len(events),
        "event_types": dict(event_types),
        "scriptinfo_states": dict(states),
        "gui_actions": event_types["Monkey"] + event_types["Script"],
        "monkey_actions": dict(monkey_actions),
        "script_methods": dict(script_methods),
        "screenshots": len(screenshots),
        "accessibility_xml_files": len(xml_files),
        "xml_state_png_files": len(xml_png_files),
        "all_event_screenshot_references_resolve": True,
        "all_accessibility_xml_files_parse": True,
        "zip_crc_ok": True,
        "zip_matches_directory_for_every_file": True,
        "key_files": key_file_results,
        "verification_scope": "offline files only; no device, network, model, or new replay",
        "xml_mapping_status": "not frozen; retain xml/ and derive Script mapping from Kea2 step/capture names",
        "historical_replay_evidence": manifest["historical_replay_evidence"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify the wiki_rename102_v2 package without replay or device access.")
    parser.add_argument("--package-dir", type=Path, required=True)
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = verify(args.package_dir, args.zip)
    except (VerificationError, OSError, ValueError, ET.ParseError, zipfile.BadZipFile) as exc:
        print(f"VERIFICATION FAILED: {exc}")
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
