# -*- coding: utf-8 -*-
"""Freeze a stable device-profile baseline and compare live profiles to it.

LT-WO-07B rules:
- the volatile fields ``captured_at`` and ``notes`` are excluded from both
  freezing and comparison;
- the frozen baseline is the smoke capture minus those two fields, with a new
  ``profile_hash`` computed over the stable payload;
- all remaining fields are compared one-by-one, including optional fields such
  as ``device_serial``, ``emulator_flags``, ``timezone``, ``rotation`` and
  ``snapshot_name``;
- any difference produces a ``DEVICE_MISMATCH`` result with explicit
  difference entries and ``diff_fields``.

``profile_hash`` itself is not a stable field: the live profile's stored hash
includes captured_at/notes, so comparing that string would always fail.  The
comparison result therefore exposes a separately computed stable-fields hash
for both sides; hash validity of either complete profile remains the job of
``validate_device_profile.py`` / ``device_profile.validate_profile_file``.

This module requires no device and never starts one.
"""
import argparse
import copy
import hashlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path

sys.dont_write_bytecode = True
_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from device_common import DeviceSmokeError, REPO_ROOT  # noqa: E402
from device_profile import compute_profile_hash, validate_profile_manual  # noqa: E402

VOLATILE_FIELDS = ("captured_at", "notes")
HASH_FIELD = "profile_hash"
IGNORED_COMPARISON_FIELDS = VOLATILE_FIELDS + (HASH_FIELD,)
COMPARISON_SCHEMA = "llm-tr-device-profile-comparison-1"

DEFAULT_SOURCE_PROFILE = REPO_ROOT / "runs" / "device_smoke_v1" / "device_profile.json"
BASELINE_PATH = (
    Path(__file__).resolve().parent
    / "profiles"
    / "wiki_rename102_v2_device_profile_v1.json"
)


class DeviceProfileCompareError(ValueError):
    """Raised for unusable inputs (not for field differences)."""


def _load_profile_obj(value, label):
    if isinstance(value, Mapping):
        return copy.deepcopy(dict(value))
    if isinstance(value, (str, Path)):
        path = Path(value)
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise DeviceProfileCompareError("%s profile is unreadable: %s" % (label, exc))
        except json.JSONDecodeError as exc:
            raise DeviceProfileCompareError("%s profile is not valid JSON: %s" % (label, exc))
        if not isinstance(loaded, dict):
            raise DeviceProfileCompareError("%s profile must be a JSON object" % label)
        return loaded
    raise DeviceProfileCompareError(
        "%s profile must be a mapping or a path, got %r" % (label, type(value).__name__)
    )


def stable_view(profile):
    """Return the fields that participate in freeze/compare (no volatile/hash)."""
    return {
        key: copy.deepcopy(value)
        for key, value in profile.items()
        if key not in IGNORED_COMPARISON_FIELDS
    }


def stable_fields_hash(profile):
    """Canonical SHA-256 over the stable fields only (same canonicalization as profile_hash)."""
    payload = stable_view(_load_profile_obj(profile, "profile"))
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def freeze_baseline(source_profile=DEFAULT_SOURCE_PROFILE, out_path=BASELINE_PATH,
                    *, validate=True):
    """Derive the frozen baseline from a live/smoke profile without touching the source.

    Removes captured_at, notes and the old profile_hash, recomputes profile_hash
    over the remaining fields, validates it, and writes the result to out_path.
    """
    source = _load_profile_obj(source_profile, "source")
    if validate:
        validate_profile_manual(source)
    baseline = stable_view(source)
    baseline[HASH_FIELD] = compute_profile_hash(baseline)
    if validate:
        validate_profile_manual(baseline)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(baseline, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary = out.with_name(out.name + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    temporary.replace(out)
    return baseline


def _values_equal(left, right):
    # bool is a subclass of int in Python; do not let True == 1 pass silently.
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    return left == right


def compare_profiles(baseline, live, *, baseline_source=None, live_source=None):
    """Compare all stable fields and return a DEVICE_MISMATCH structure on failure.

    Inputs may be dicts or paths to JSON files.  Missing fields are reported as
    differences (with explicit presence flags); captured_at, notes and
    profile_hash are ignored.  This function raises only for unusable input
    objects/JSON, never merely because fields differ.
    """
    base_obj = _load_profile_obj(baseline, "baseline")
    live_obj = _load_profile_obj(live, "live")
    fields = sorted((set(base_obj) | set(live_obj)) - set(IGNORED_COMPARISON_FIELDS))
    diffs = []
    for field in fields:
        in_base = field in base_obj
        in_live = field in live_obj
        if not in_base and not in_live:
            continue
        if in_base and in_live:
            if not _values_equal(base_obj[field], live_obj[field]):
                diffs.append({
                    "field": field,
                    "reason": "value_mismatch",
                    "expected_present": True,
                    "expected": base_obj[field],
                    "actual_present": True,
                    "actual": live_obj[field],
                })
        elif in_base and not in_live:
            diffs.append({
                "field": field,
                "reason": "missing_in_live",
                "expected_present": True,
                "expected": base_obj[field],
                "actual_present": False,
                "actual": None,
            })
        else:
            diffs.append({
                "field": field,
                "reason": "missing_in_baseline",
                "expected_present": False,
                "expected": None,
                "actual_present": True,
                "actual": live_obj[field],
            })
    match = not diffs
    base_hash = stable_fields_hash(base_obj)
    live_hash = stable_fields_hash(live_obj)
    result = {
        "schema": COMPARISON_SCHEMA,
        "match": match,
        "status": "MATCH" if match else "DEVICE_MISMATCH",
        # Align the mismatch state with replay-result-1 vocabulary.  A match is
        # not an execution status; the comparison itself never enters replay.
        "execution_status": None if match else "DEVICE_MISMATCH",
        "oracle_status": "NOT_EVALUABLE",
        "target_reproduced": None,
        "diff_fields": [item["field"] for item in diffs],
        "diffs": diffs,
        "diff_count": len(diffs),
        "checked_fields": fields,
        "checked_field_count": len(fields),
        "ignored_fields": list(IGNORED_COMPARISON_FIELDS),
        "volatile_fields_ignored": list(VOLATILE_FIELDS),
        "stable_fields_hash_baseline": base_hash,
        "stable_fields_hash_live": live_hash,
        "profile_hash_baseline": base_obj.get(HASH_FIELD),
        "profile_hash_live": live_obj.get(HASH_FIELD),
        "baseline_source": str(baseline_source) if baseline_source is not None else None,
        "live_source": str(live_source) if live_source is not None else None,
    }
    return result


def compare_live_to_baseline(live, baseline_path=BASELINE_PATH):
    """Convenience path-based comparison against the frozen baseline file."""
    baseline_path = Path(baseline_path)
    result = compare_profiles(
        baseline_path,
        live,
        baseline_source=str(baseline_path),
        live_source=str(live) if isinstance(live, (str, Path)) else None,
    )
    return result


def _print_json(value, out_path=None):
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    if out_path:
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    sys.stdout.write(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description="LT-WO-07B device-profile baseline/compare")
    sub = parser.add_subparsers(dest="command", required=True)

    freeze_parser = sub.add_parser("freeze", help="derive frozen baseline from the smoke profile")
    freeze_parser.add_argument("--source", default=str(DEFAULT_SOURCE_PROFILE))
    freeze_parser.add_argument("--out", default=str(BASELINE_PATH))

    compare_parser = sub.add_parser("compare", help="compare live profile vs frozen baseline")
    compare_parser.add_argument("--baseline", default=str(BASELINE_PATH))
    compare_parser.add_argument("--live", required=True)
    compare_parser.add_argument("--out", default=None)

    args = parser.parse_args(argv)
    try:
        if args.command == "freeze":
            baseline = freeze_baseline(args.source, args.out)
            _print_json({
                "status": "FROZEN",
                "out": str(Path(args.out)),
                "source": str(Path(args.source)),
                "removed_fields": list(VOLATILE_FIELDS),
                "profile_hash": baseline["profile_hash"],
                "stable_fields_hash": stable_fields_hash(baseline),
                "schema_version": baseline["schema_version"],
            })
            return 0
        # compare
        result = compare_live_to_baseline(args.live, args.baseline)
        _print_json(result, args.out)
        return 0 if result["match"] else 1
    except (DeviceProfileCompareError, DeviceSmokeError) as exc:
        print("profile compare error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
