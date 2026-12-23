# -*- coding: utf-8 -*-
"""Named local-device targets for the LLM-TR device replay adapter.

The platform historically targeted one frozen AVD (Pixel_9 / emulator-5554).
This registry keeps that default byte-for-byte compatible while allowing a
second local AVD (Pixel_9_b / emulator-5556) to be selected explicitly or
automatically from the uploaded package's baseline device profile.

Selection order:
1. ``LLM_TR_DEVICE_TARGET`` environment variable (``pixel9`` or ``pixel9_b``;
   aliases ``5554``/``5556`` and AVD names are accepted).
2. The default ``pixel9`` target.

``device_replay.py`` additionally bootstraps the environment variable from an
explicit ``--baseline-profile`` argument before importing ``device_common`` so
an existing backend adapter can submit either package without restart flags.
"""
import hashlib
import json
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
UPLOADED_TUTORIAL_PACKAGE = REPO_ROOT / "uploads" / "pkg_12f64c62f6454fc5" / "extracted"

TARGETS = {
    "pixel9": {
        "name": "pixel9",
        "avd": "Pixel_9",
        "serial": "emulator-5554",
        "port": 5554,
        "image_id": "system-images;android-36;google_apis_playstore;x86_64",
        "apk_sha256": "fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1",
        "source_package": Path(r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2"),
        "reset_script_name": "RestartWiki_rename.py",
        "reset_script_path": Path(r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\restart\RestartWiki_rename.py"),
        "reset_script_sha256": "0c472b325e1e4294410c7e8ac4a08d21fec399ca17ebb93c81c80d47568743eb",
        "preset_sha256": "7c559f66c30906e9208637e2bb797be4088d15dbaed97082e378b456f6140367",
        "profile_path": REPO_ROOT / "platform" / "device" / "profiles" / "wiki_rename102_v2_device_profile_v1.json",
        "profile_hash": "1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402",
        "oracle_contract_path": REPO_ROOT / "platform" / "device" / "oracle_inputs" / "wiki_rename102_v2_clean_reset.json",
        "reference_reset_xml": REPO_ROOT / "runs" / "lt10_replay_v81_v1" / "reset" / "after.xml",
        "description": "Frozen legacy Pixel_9 / emulator-5554 target (LT-WO-07 default).",
    },
    "pixel9_b": {
        "name": "pixel9_b",
        "avd": "Pixel_9_b",
        "serial": "emulator-5556",
        "port": 5556,
        "image_id": "system-images;android-36;google_apis_playstore;x86_64",
        "apk_sha256": "fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1",
        "source_package": Path(r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename_tutorial_r1_v1"),
        "reset_script_name": "RestartWikiRename_bl291.py",
        "reset_script_path": Path(r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename_tutorial_r1_v1\restart\RestartWikiRename_bl291.py"),
        "reset_script_sha256": "ed7d86a85b1e49f4ba546e3da59aed5819cb3e144c75e72771fbdbf87316adb2",
        "preset_sha256": "7c559f66c30906e9208637e2bb797be4088d15dbaed97082e378b456f6140367",
        "profile_path": REPO_ROOT / "platform" / "device" / "profiles" / "wiki_rename_tutorial_r1_v1_device_profile_v1.json",
        "profile_hash": "4fdfdbd83dcfb8f78e6e8b2b75de8b96ee395f93e58178dac4257dc238b37eb0",
        "package_profile_hash": "6b691b9ba616df9dfecca96ccbab52de8afbe08d72f0b2d8a11c25d1e524dec4",
        "oracle_contract_path": REPO_ROOT / "platform" / "device" / "oracle_inputs" / "wiki_rename_tutorial_r1_v1_clean_reset.json",
        "reference_reset_xml": REPO_ROOT / "platform" / "device" / "oracle_inputs" / "wiki_rename_tutorial_r1_v1_reset_after_reference.xml",
        "description": "Alternate local Pixel_9_b / emulator-5556 AVD used for tutorial replay; never touches emulator-5554.",
    },
    "markor2199": {
        "name": "markor2199",
        "avd": "kea2199_api33",
        "serial": "emulator-5556",
        "port": 5556,
        "image_id": "system-images;android-33;google_apis;x86_64",
        "apk_sha256": "6f7b1b3ec768a14e130ef02dd80d00170a8e00d291e1f87e158c16f8c3f8ac9b",
        "apk_rel": "app/net.gsantner.markor-2.12.0-vc149-base.apk",
        "app_package": "net.gsantner.markor",
        "expected_version_name": "2.12.0",
        "expected_version_code": 149,
        "source_package": Path(r"D:\KEA\v1.0.3\Kea2\LLM_TR\markor2199_lt28_v1"),
        "reset_script_name": "RestartMarkor2199_lt28.py",
        "reset_script_path": Path(r"D:\KEA\v1.0.3\Kea2\LLM_TR\markor2199_lt28_v1\restart\RestartMarkor2199_lt28.py"),
        "reset_script_sha256": "39624ec017e61623a5eb293ccde7d4f4ecfc4a349b3e781068eb0ce5e0925916",
        "preset_rel": "restart/markor2199_seed.json",
        "preset_sha256": "0e543d3953917758bb177cad64b28c9f9e553e74791c738d655935a4f32a6047",
        "reset_markers": ["RESTART-MARKOR2199 OK"],
        "reset_verify_prefix": "verify:",
        "oracle_kind": "markor_file_type_suffix",
        "profile_path": REPO_ROOT / "platform" / "device" / "profiles" / "markor2199_lt28_v1_device_profile_v1.json",
        "profile_hash": "a127f18a2c690017b066450a51c050ae14070c5639e936c9463614b919789759",
        "package_profile_hash": "52f3c97228572370b6fa8f29eab3b84d143369057374e6bf09288bf0c7fec244",
        "oracle_contract_path": REPO_ROOT / "platform" / "device" / "oracle_inputs" / "markor2199_lt28_v1_clean_reset.json",
        "reference_reset_xml": REPO_ROOT / "platform" / "device" / "oracle_inputs" / "markor2199_lt28_v1_reset_after_reference.xml",
        "description": "LT-28 Markor #2199 target on AVD kea2199_api33 / emulator-5556; never touches emulator-5554.",
    },
}

TARGET_ALIASES = {
    "pixel9": "pixel9",
    "pixel_9": "pixel9",
    "5554": "pixel9",
    "emulator-5554": "pixel9",
    "pixel9_b": "pixel9_b",
    "pixel_9_b": "pixel9_b",
    "5556": "pixel9_b",
    "emulator-5556": "pixel9_b",
    "markor2199": "markor2199",
    "markor": "markor2199",
    "markor2199_lt28": "markor2199",
    "kea2199_api33": "markor2199",
}

PROFILE_HASH_TO_TARGET = {
    target["profile_hash"]: name for name, target in TARGETS.items()
}
TARGET_ENV_VAR = "LLM_TR_DEVICE_TARGET"
DEFAULT_TARGET_NAME = "pixel9"


def normalize_target_name(value):
    key = str(value or "").strip().lower()
    if key not in TARGET_ALIASES:
        raise ValueError(
            "unknown device target %r (supported: %s)"
            % (value, ", ".join(sorted(set(TARGET_ALIASES.values()))))
        )
    return TARGET_ALIASES[key]


def active_target_name():
    raw = os.environ.get(TARGET_ENV_VAR)
    if raw is None or not str(raw).strip():
        return DEFAULT_TARGET_NAME
    return normalize_target_name(raw)


def get_target(name=None):
    key = active_target_name() if name is None else normalize_target_name(name)
    return dict(TARGETS[key])


def stable_profile_hash(profile):
    """Mirror profile_compare.stable_fields_hash without importing platform code."""
    if not isinstance(profile, dict):
        raise ValueError("profile must be a JSON object")
    stable = {
        k: v for k, v in profile.items()
        if k not in ("profile_hash", "captured_at", "notes")
    }
    canon = json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def detect_target_name_from_profile_path(profile_path):
    """Return the registered target name matching a baseline profile, or None."""
    try:
        path = Path(profile_path)
        if not path.is_file():
            return None
        profile = json.loads(path.read_text(encoding="utf-8"))
        digest = stable_profile_hash(profile)
    except Exception:
        return None
    return PROFILE_HASH_TO_TARGET.get(digest)


def describe():
    target = get_target()
    return "%s/%s (port %d)" % (target["avd"], target["serial"], target["port"])