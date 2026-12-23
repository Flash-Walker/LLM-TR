# -*- coding: utf-8 -*-
"""Authoritative schema + profile_hash validation for device_profile.json.

Requires the jsonschema package (Draft 2020-12).  On this machine the
interpreter with jsonschema is D:\\Anaconda\\python.exe; the Python 3.9 device
runtime has uiautomator2 but not jsonschema.  Run this validator with the
jsonschema-capable interpreter and record its output as evidence, e.g.:

    D:\\Anaconda\\python.exe -B platform\\device\\validate_device_profile.py \
      --profile runs\\device_smoke_v1\\device_profile.json \
      --out runs\\device_smoke_v1\\device_profile_schema_validation.json
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from device_common import SCHEMA_PATH  # noqa: E402


def validate(profile_path, schema_path):
    try:
        import jsonschema  # type: ignore
    except Exception as exc:
        raise RuntimeError(
            "jsonschema is not importable by this interpreter (%s); use the "
            "interpreter that has jsonschema" % sys.executable
        ) from exc

    profile = json.loads(Path(profile_path).read_text(encoding="utf-8"))
    schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(profile), key=lambda e: list(e.path))
    payload = {k: v for k, v in profile.items() if k != "profile_hash"}
    recomputed = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    stored = profile.get("profile_hash")
    hash_match = isinstance(stored, str) and bool(re.fullmatch(r"[0-9a-f]{64}", stored)) and stored == recomputed
    try:
        from importlib.metadata import version as _package_version
        jsonschema_version = _package_version("jsonschema")
    except Exception:
        jsonschema_version = "unknown"
    report = {
        "profile_path": str(Path(profile_path)),
        "schema_path": str(Path(schema_path)),
        "schema_draft": "2020-12",
        "validator": "jsonschema.Draft202012Validator",
        "jsonschema_version": jsonschema_version,
        "interpreter": sys.executable,
        "schema_valid": not errors,
        "schema_errors": [
            {"path": [str(p) for p in e.path], "message": e.message}
            for e in errors
        ],
        "profile_hash_stored": stored,
        "profile_hash_recomputed": recomputed,
        "hash_match": bool(hash_match),
        "result": "PASS" if (not errors and hash_match) else "FAIL",
    }
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", required=True)
    parser.add_argument("--schema", default=str(SCHEMA_PATH))
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    try:
        report = validate(args.profile, args.schema)
    except Exception as exc:
        print("VALIDATION ERROR: %s" % exc, file=sys.stderr)
        return 2
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    print(text, end="")
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
