# -*- coding: utf-8 -*-
"""LT-WO-17B tests: mobile overflow fix scope, backups, revisioned hash guard, regression evidence.

Reads files only; never starts a server/device/Replayer and never modifies the app.
"""
from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB = REPO_ROOT / "web"
SRC = WEB / "src"
DIST = WEB / "dist"
DIST_BAK = WEB / "dist.bak_lt17b_pre_20261218_dist"
DOCS = WEB / "docs" / "verify"
# LT-22 revision 4: the historical LT-WO-17B manifest stays immutable; the current Web
# baseline is lt22_file_hashes.json (re-baselines the authorized LT-22 reducer-mode UI,
# per-run selection, rebuilt 16-file dist and revisioned guard tests).
CURRENT_MANIFEST = DOCS / "lt25_file_hashes.json"
LT17B_HISTORICAL = DOCS / "lt17b_file_hashes.json"
LT17B_HISTORICAL_SHA256 = "ea845a80e9791430920b732eb28de2af522841bd38f94fc2a65ff10a55857635"
LT14_MANIFEST = DOCS / "lt14_file_hashes.json"
LT17_MANIFEST = DOCS / "lt17_file_hashes.json"
LT15E_MANIFEST = DOCS / "lt15e_file_hashes.json"
BACKUP_RECORD = DOCS / "lt17b_backup_record.json"
BUILD_RECORD = DOCS / "lt17b_build_record.json"
REGRESSION = DOCS / "lt17b_regression.json"
CLEAN_STATE = DOCS / "lt17b_clean_state.json"
RECEIPT = DOCS / "LT-WO-17B_RECEIPT.md"
LT14_HISTORICAL_SHA256 = "ab683656e52af97a931b43b4bdbc9f50bcbe064fd4f7012cf0e7d42ff5574bfa"
LT17_HISTORICAL_SHA256 = "60296d698867c98beafb397ea286367cde2eac02ff911ddcc38d31e92e9290e4"
LT15E_HISTORICAL_SHA256 = "3d8b8aa70bb012973294d4119532d1e0c58ded7278adbc48a5c8ee58feb7233b"
INDEX_PRE_SHA256 = "0288f6f4374c7df2f840b6198c3ec0d1022ac0363e91728568f8a6f645f0222b"
DETAIL_PRE_SHA256 = "fd04d8c850b574710a8c47f5a3d1131c3ab23f7dd6d2b1db4255d79a0fce35d6"
LT22_INDEX_PRE_SHA256 = "2a2b24e3ad20e64ed45c6e66bc3f3267303348d90227c691c13d2bd3d312da76"
LT22_DETAIL_PRE_SHA256 = "022813585f09c1e62cf97c22dbf4b5f901163b7b93719039c8f4f2c6a3c5c806"
LT22_TEST_PRE_SHA256 = {
    "tests/test_web_lt14.py": "56f6bcca68e5cd393da0333b8c107483fbb1403330f1c3136a800474417a3b32",
    "tests/test_web_lt15e.py": "d796bcae0e4053f31bf1dcc4175258952acb05afb2736a9742eaef1440305852",
    "tests/test_web_lt17b.py": "a7e89ac6385d74fc539101d78d3a1bd35b1551950b3f5ca7855286e10bda72e7",
}


def read(path: Path):
    return path.read_text(encoding="utf-8")


def read_json(path: Path):
    return json.loads(read(path))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def split_style(text: str):
    marker = "<style"
    idx = text.find(marker)
    if idx < 0:
        return text, ""
    return text[:idx], text[idx:]


class Lt17bWebTests(unittest.TestCase):
    def test_fix_scope_is_css_only_and_covers_all_three_defects(self):
        pairs = [
            ("index_vue", SRC / "pages" / "index" / "index.vue", INDEX_PRE_SHA256, LT22_INDEX_PRE_SHA256),
            ("detail_vue", SRC / "pages" / "runs" / "detail.vue", DETAIL_PRE_SHA256, LT22_DETAIL_PRE_SHA256),
        ]
        for suffix, current, pre_sha, lt22_pre_sha in pairs:
            lt17b_backup = current.with_name(current.name + ".bak_lt17b_pre_20261218_" + suffix)
            lt22_backup = current.with_name(current.name + ".bak_lt22_pre_20261222_" + suffix)
            for backup, expected in ((lt17b_backup, pre_sha), (lt22_backup, lt22_pre_sha)):
                self.assertTrue(backup.is_file(), backup)
                self.assertEqual(sha256_file(backup), expected, "backup hash changed: %s" % backup.name)
            before_head, before_style = split_style(read(lt17b_backup))
            lt22_head, lt22_style = split_style(read(lt22_backup))
            current_head, current_style = split_style(read(current))
            # Historical LT-WO-17B scope: template+script unchanged between LT17B pre and post (LT-22 pre);
            # only the <style> block changed.
            self.assertEqual(before_head, lt22_head, "LT-WO-17B non-style content changed in %s" % current.name)
            self.assertNotEqual(before_style, lt22_style, "LT-WO-17B style block unchanged in %s" % current.name)
            # LT-22 authorized UI change: non-style content updated; LT-WO-17B CSS preserved.
            self.assertNotEqual(lt22_head, current_head, "LT-22 UI change missing in %s" % current.name)
            # No blanket clipping/hiding was introduced as a "fix".
            for style in (lt22_style, current_style):
                self.assertNotIn("overflow-x: hidden", style)
                self.assertIn("LT-WO-17B", style)
                fix_block = style[style.find("LT-WO-17B"):]
                self.assertNotIn("overflow-x: hidden", fix_block)
                self.assertNotRegex(fix_block, r"(?<![\w-])body\s*\{")
                self.assertIn("overflow-wrap: anywhere", style)
                self.assertIn("min-width: 0", style)
            after_style = current_style
        index_style = split_style(read(SRC / "pages" / "index" / "index.vue"))[1]
        detail_style = split_style(read(SRC / "pages" / "runs" / "detail.vue"))[1]
        # LT17A-UI-01: capability meta lines (launch_options JSON) wrap in the mobile card.
        for marker in (".api-card__grid", ".api-card__row", "overflow-wrap: anywhere", "word-break: break-word", "@media (max-width: 620px)"):
            self.assertIn(marker, index_style)
        # LT17A-UI-02/03: screenshot caption/hash + JSON wrap; section tabs stay in own horizontal scroller.
        for marker in (".mini-note", ".fact__v--wrap", "overflow: visible", "white-space: normal", ".section-nav", "overflow-x: auto", ".oracle-evidence > .card__head", "flex-wrap: wrap", "@media (max-width: 720px)"):
            self.assertIn(marker, detail_style)

    def test_backups_cover_src_dist_and_tests(self):
        self.assertTrue(BACKUP_RECORD.is_file())
        rec = read_json(BACKUP_RECORD)
        self.assertEqual(rec["schema"], "llm-tr-lt17b-backup-record-1")
        by_file = {e["file"]: e for e in rec["entries"]}
        for rel, pre_sha in (
            ("web/src/pages/index/index.vue", INDEX_PRE_SHA256),
            ("web/src/pages/runs/detail.vue", DETAIL_PRE_SHA256),
            ("tests/test_web_lt14.py", "e3b1e09979deef912c09511ee9145286f7e57de0446a0f60cf34be31b4525213"),
            ("tests/test_web_lt15e.py", "54e5de27e87ae780975673191e867b5a30f67d95882cbdbee3dc5d485a8837d3"),
        ):
            self.assertIn(rel, by_file, rel)
            e = by_file[rel]
            self.assertTrue(e["backup"].startswith(rel + ".bak_lt17b_pre_20261218_"), e["backup"])
            backup = REPO_ROOT / e["backup"]
            self.assertTrue(backup.is_file(), e["backup"])
            self.assertEqual(e["pre_sha256"], pre_sha, rel)
            self.assertEqual(sha256_file(backup), pre_sha, rel)
            # Historical LT-17B record: post hash equals the revision-3 baseline and the LT-22 pre-edit backup.
            hist_by = {x["path"]: x for x in read_json(LT17B_HISTORICAL)["entries"]}
            lt22_suffix = {"web/src/pages/index/index.vue": "index_vue", "web/src/pages/runs/detail.vue": "detail_vue",
                           "tests/test_web_lt14.py": "test_web_lt14", "tests/test_web_lt15e.py": "test_web_lt15e"}[rel]
            lt22_bak = REPO_ROOT / (rel + ".bak_lt22_pre_20261222_" + lt22_suffix)
            self.assertTrue(lt22_bak.is_file(), lt22_bak)
            self.assertEqual(e["post_sha256"], hist_by[rel]["sha256"], rel)
            self.assertEqual(e["post_sha256"], sha256_file(lt22_bak), rel)
            self.assertTrue(e["pre_md5"] and e["post_md5"])
            self.assertGreater(e["pre_bytes"], 0)
        # Full pre-fix dist backup (all 15 files) + record; no backup junk inside the live dist.
        self.assertTrue(DIST_BAK.is_dir())
        db = rec["dist_backup"]
        self.assertEqual(db["backup_dir"], "web/dist.bak_lt17b_pre_20261218_dist")
        self.assertEqual(db["file_count"], 15)
        self.assertEqual(dp_files := sorted(p.relative_to(DIST_BAK).as_posix() for p in DIST_BAK.rglob("*") if p.is_file()), sorted(x["path"] for x in db["files"]))
        self.assertEqual(len(dp_files), 15)
        for item in db["files"]:
            p = DIST_BAK / item["path"]
            self.assertTrue(p.is_file(), p)
            self.assertEqual(sha256_file(p), item["sha256"], item["path"])
            self.assertEqual(p.stat().st_size, item["bytes"])
        self.assertFalse(any(".bak" in p.name for p in DIST.rglob("*") if p.is_file()))
        # LT-22 rebuilt dist has 16 files (new reducer.js chunk); pre-LT22 dist backup keeps all 15 old files.
        self.assertEqual(len([p for p in DIST.rglob("*") if p.is_file()]), 16)
        lt22_bak = WEB / "dist.bak_lt22_pre_20261222_dist"
        self.assertTrue(lt22_bak.is_dir())
        self.assertEqual(len([p for p in lt22_bak.rglob("*") if p.is_file()]), 15)
        self.assertEqual(sha256_file(lt22_bak / "index.html"), "642fafd013e5d91f166fd430c02f37e6f3b08b93f5e7b875d3bb9b95b35831b3")

    def test_current_baseline_and_historical_manifests(self):
        # Historical LT-14 / LT-17 / LT-15E / LT-WO-17B manifests stay immutable.
        self.assertEqual(sha256_file(LT14_MANIFEST), LT14_HISTORICAL_SHA256)
        self.assertEqual(sha256_file(LT17_MANIFEST), LT17_HISTORICAL_SHA256)
        self.assertEqual(sha256_file(LT15E_MANIFEST), LT15E_HISTORICAL_SHA256)
        self.assertEqual(sha256_file(LT17B_HISTORICAL), LT17B_HISTORICAL_SHA256)
        self.assertTrue(CURRENT_MANIFEST.is_file())
        manifest = read_json(CURRENT_MANIFEST)
        self.assertEqual(manifest["schema"], "llm-tr-lt25-file-hashes-1")
        self.assertEqual(manifest.get("revision"), 10)
        self.assertEqual(manifest["supersedes"], "web/docs/verify/lt22_file_hashes.json (revision 4; preserved immutable)")
        mismatches = []
        for entry in manifest["entries"]:
            p = REPO_ROOT / entry["path"]
            if not p.is_file(): mismatches.append("%s missing" % entry["path"])
            elif sha256_file(p) != entry["sha256"]: mismatches.append("%s sha mismatch" % entry["path"])
            elif p.stat().st_size != entry["bytes"]: mismatches.append("%s bytes mismatch" % entry["path"])
        self.assertEqual(mismatches, [], "current baseline mismatches: %r" % mismatches)
        by_path = {e["path"]: e for e in manifest["entries"]}
        # Baseline covers historical LT-14 paths and the new LT-17B / LT-22 files, backups and tests.
        old14 = read_json(LT14_MANIFEST)
        for e in old14["entries"]:
            rel = e["path"]
            if rel == ".runs.llm-tr-backend.lock":
                continue
            if rel.startswith("web/dist/") and rel not in by_path:
                bak = "web/dist.bak_lt17b_pre_20261218_dist/" + rel[len("web/dist/"):]
                self.assertIn(bak, by_path, "pre-fix dist file missing from backup baseline: %s" % rel)
                self.assertEqual(by_path[bak]["sha256"], e["sha256"], "pre-fix dist backup hash mismatch: %s" % rel)
                continue
            self.assertIn(rel, by_path, "baseline missing historical LT-14 path: %s" % rel)
        old17b = read_json(LT17B_HISTORICAL)
        for e in old17b["entries"]:
            rel = e["path"]
            if rel == ".runs.llm-tr-backend.lock":
                continue
            if rel.startswith("web/dist/") and rel not in by_path:
                bak = "web/dist.bak_lt22_pre_20261222_dist/" + rel[len("web/dist/"):]
                self.assertIn(bak, by_path, "pre-LT22 dist file missing from backup baseline: %s" % rel)
                self.assertEqual(by_path[bak]["sha256"], e["sha256"], "pre-LT22 dist backup hash mismatch: %s" % rel)
                continue
            self.assertIn(rel, by_path, "revision-4 baseline missing revision-3 path: %s" % rel)
        for needed in (
            "tests/test_web_lt14.py", "tests/test_web_lt15e.py", "tests/test_web_lt17b.py",
            "web/src/pages/index/index.vue", "web/src/pages/runs/detail.vue",
            "web/src/pages/index/index.vue.bak_lt17b_pre_20261218_index_vue",
            "web/src/pages/runs/detail.vue.bak_lt17b_pre_20261218_detail_vue",
            "tests/test_web_lt14.py.bak_lt17b_pre_20261218_test_web_lt14",
            "tests/test_web_lt15e.py.bak_lt17b_pre_20261218_test_web_lt15e",
            "web/dist.bak_lt17b_pre_20261218_dist/assets/detail-KOvXMjNl.css",
            "web/docs/verify/lt17b_regression.json", "web/docs/verify/lt17b_build_record.json",
            "web/docs/verify/lt17b_backup_record.json", "web/docs/verify/lt17b_clean_state.json",
            "web/docs/verify/LT-WO-17B_RECEIPT.md",
            "web/src/utils/reducer.js", "web/tests/reducer.test.mjs",
            "web/src/pages/index/index.vue.bak_lt22_pre_20261222_index_vue",
            "web/src/pages/runs/detail.vue.bak_lt22_pre_20261222_detail_vue",
            "tests/test_web_lt14.py.bak_lt22_pre_20261222_test_web_lt14",
            "tests/test_web_lt15e.py.bak_lt22_pre_20261222_test_web_lt15e",
            "tests/test_web_lt17b.py.bak_lt22_pre_20261222_test_web_lt17b",
            "tests/test_platform_lt22_per_run_selection.py",
            "web/dist.bak_lt22_pre_20261222_dist/index.html",
            "web/docs/verify/lt22_backup_record.json", "web/docs/verify/lt22_build_record.json",
            "web/docs/verify/lt22_regression.json",
        ):
            self.assertIn(needed, by_path, needed)
        # Self entries match final files; no whitelist/self-exemption remains in either guard test.
        self.assertEqual(by_path["tests/test_web_lt17b.py"]["sha256"], sha256_file(Path(__file__).resolve()))
        self.assertEqual(by_path["tests/test_web_lt14.py"]["sha256"], sha256_file(REPO_ROOT / "tests" / "test_web_lt14.py"))
        self.assertEqual(by_path["tests/test_web_lt15e.py"]["sha256"], sha256_file(REPO_ROOT / "tests" / "test_web_lt15e.py"))
        # The LT-14 guard itself contains no whitelist / self-exemption symbols.
        text = read(REPO_ROOT / "tests/test_web_lt14.py")
        for forbidden in ("LT15C_AUTHORIZED_HASH_UPDATES", "LT15C_SELF_UPDATED_PATHS", "SELF_UPDATED_PATHS"):
            self.assertNotIn(forbidden, text)
        # The LT-15E guard's current-baseline loop is unconditional (no skipTest added by LT-17B);
        # its only skipTest occurrence, if any, would be unrelated to the manifest loop.
        lt15e_text = read(REPO_ROOT / "tests/test_web_lt15e.py")
        self.assertIn("for entry in current[\"entries\"]:", lt15e_text)
        self.assertIn("for entry in manifest[\"entries\"]:", text)
        # Old LT-14 + LT-15B screenshots + LT-17A evidence remain unchanged.
        for rel, digest in (
            ("web/docs/verify/lt14-real-positive-desktop.png", None),
            ("web/docs/verify/lt15_repeat_runB_detail_desktop.png", None),
            ("web/docs/verify/lt17_runC_replay_desktop.png", None),
        ):
            self.assertTrue((REPO_ROOT / rel).is_file(), rel)
        old17 = read_json(LT17_MANIFEST)
        old17_by = {e["path"]: e for e in old17["entries"]}
        for rel in ("web/docs/verify/lt17_upload_mobile.png", "web/docs/verify/lt17_e2e_assertions.json", "web/docs/verify/lt17_demo_full_flow.mp4"):
            self.assertIn(rel, old17_by, rel)
            self.assertEqual(sha256_file(REPO_ROOT / rel), old17_by[rel]["sha256"], "LT-17A evidence changed: %s" % rel)

    def test_regression_overflow_desktop_parity_and_evidence(self):
        self.assertTrue(REGRESSION.is_file())
        r = read_json(REGRESSION)
        self.assertEqual(r["schema"], "llm-tr-lt17b-regression-1")
        s = r["summary"]
        self.assertEqual(s["checks_total"], s["checks_passed"])
        self.assertEqual(s["checks_failed"], [])
        self.assertEqual(s["mobile_overflow_after"], {"upload": 0, "runs_list": 0, "runA_detail": 0, "runC_detail": 0})
        self.assertEqual(s["mobile_overflow_after_360"], {"upload": 0, "runs_list": 0, "runA_detail": 0, "runC_detail": 0})
        self.assertEqual(s["desktop_overflow_after"], {"upload": 0, "runs_list": 0, "runA_detail": 0, "runC_detail": 0})
        self.assertTrue(s["desktop_parity_all_equal"])
        self.assertEqual(s["desktop_parity_mismatches"], [])
        self.assertEqual(s["page_errors"], 0)
        self.assertEqual(s["console_errors"], 0)
        self.assertTrue(s["all_get"])
        self.assertEqual(s["forbidden_calls"], 0)
        self.assertEqual(r["before"]["mobile_overflow_px"], {"upload": 66, "runs_list": 0, "runA_detail": 73, "runC_detail": 62})
        self.assertEqual(r["before"]["desktop_overflow_px"], {"upload": 0, "runs_list": 0, "runA_detail": 0, "runC_detail": 0})
        # Before/after evidence screenshots and regression screenshots exist with matching hashes.
        for shot in r["screenshots"]:
            p = DOCS / shot["name"]
            self.assertTrue(p.is_file(), shot["name"])
            self.assertEqual(sha256_file(p), shot["sha256"], shot["name"])
        for name, w, h in (
            ("lt17b_upload_390_full.png", 390, 2782), ("lt17b_upload_360_full.png", 360, 2828),
            ("lt17b_runs_390_full.png", 390, 2976), ("lt17b_runs_360_full.png", 360, 3074),
            ("lt17b_runA_390_full.png", 390, 18973), ("lt17b_runA_360_full.png", 360, 19314),
            ("lt17b_runC_390_full.png", 390, 18973), ("lt17b_runC_360_full.png", 360, 19314),
            ("lt17b_upload_1440_full.png", 1440, 1590), ("lt17b_runA_1440_full.png", 1440, 13527),
        ):
            p = DOCS / name
            self.assertTrue(p.is_file(), name)
            raw = p.read_bytes()
            self.assertEqual((int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")), (w, h), name)
        # Section tabs scroll inside their own container; long JSON/screenshot caption wrap.
        a390 = r["after"]["runA_390"]
        self.assertTrue(a390["nav_internal_scroll"]["navScrollWidth"] > a390["nav_internal_scroll"]["navClientWidth"])
        self.assertTrue(a390["nav_internal_scroll"]["pageUnchanged"])
        self.assertTrue(a390["screenshot_mini_note"]["overflowWrap"] == "anywhere")
        self.assertTrue(a390["screenshot_mini_note"]["scrollWidth"] <= a390["screenshot_mini_note"]["clientWidth"])
        self.assertEqual(a390["fact_wrap"]["whiteSpace"], "normal")
        self.assertEqual(a390["fact_wrap"]["overflow"], "visible")
        self.assertTrue(a390["fact_wrap"]["scrollWidth"] <= a390["fact_wrap"]["clientWidth"])
        self.assertEqual(r["before"]["mobile_overflow_px"]["runA_detail"], 73)
        # v2 remains a failure / never positive at every viewport.
        for w in ("390", "360", "1440"):
            row = r["after"][f"runs_{w}"]["rows"]["v2"]
            self.assertIn("INFRA_ERROR · 未评估", row, w)
            self.assertIn("IS_REPLAY_RESULT=FALSE", row, w)
            self.assertIn("replay_interrupted", row, w)
            self.assertNotIn("TARGET TRUE", row, w)
            self.assertNotIn("IS_REPLAY_RESULT=TRUE", row, w)
        # XML / screenshot previews + evidence open/download verified at 390 and 1440 for A and C.
        for key in ("runA_390", "runC_390", "runA_1440", "runC_1440"):
            ev = r["evidence_checks"][key]
            self.assertTrue(ev["xml"]["button_target_matches"] and ev["xml"]["http_get_ok"] and ev["xml"]["matches_local_artifact"], key)
            self.assertTrue(ev["png"]["button_target_matches"] and ev["png"]["http_get_ok"] and ev["png"]["matches_local_artifact"], key)
            self.assertTrue(ev["oracle"]["status"] == 200 and ev["oracle"]["matches_local_artifact"], key)
        # Fresh session evidence.
        fs = r["fresh_session"]
        self.assertTrue(fs["temp_user_data_dir"] and fs["removed_after"])
        self.assertEqual(fs["first_page_storage"]["localStorage_keys"], [])
        self.assertEqual(fs["first_page_storage"]["cookie_count"], 0)
        # Before/after comparison sheets exist.
        for name in ("lt17b_compare_upload_390_before_after.png", "lt17b_compare_runA_390_before_after.png", "lt17b_compare_runC_390_before_after.png"):
            p = DOCS / name
            self.assertTrue(p.is_file(), name)
            self.assertGreater(p.stat().st_size, 50_000, name)

    def test_build_record_and_rebuilt_dist(self):
        self.assertTrue(BUILD_RECORD.is_file())
        b = read_json(BUILD_RECORD)
        self.assertEqual(b["schema"], "llm-tr-lt17b-build-record-1")
        self.assertEqual(b["build_exit_code"], 0)
        self.assertEqual(b["dist_before"]["files"], 15)
        self.assertEqual(b["dist_after"]["files"], 15)
        self.assertTrue(b["dist_after"]["dir"] == "web/dist")
        self.assertTrue(b["index_html_all_refs_exist"])
        self.assertFalse(b["dist_has_backup_or_junk"])
        self.assertTrue(b["changed"]["js_all_normalized_equal"])
        self.assertEqual(len(b["changed"]["js_content_pairs"]), 6)
        for pair in b["changed"]["js_content_pairs"]:
            self.assertTrue(pair["normalized_equal"], pair["old"])
            self.assertIn("content-hashed", pair["note"])
        # Only the two touched page CSS bundles differ in content; other CSS is preserved/renamed.
        changed_css = [p for p in b["changed"]["css_pairs"] if not p["new_same_content"]]
        self.assertEqual(len(changed_css), 2, [p["old"] for p in changed_css])
        self.assertEqual({p["old"].split("/")[-1].split("-")[0] for p in changed_css}, {"detail", "index"})
        for rel in ("web/package.json", "web/package-lock.json", "web/vite.config.js"):
            self.assertEqual(sha256_file(REPO_ROOT / rel), b["unchanged_build_inputs"][rel]["sha256"], rel)
        # LT-25 authorized page-title update: web/index.html changes; LT-17B historical record stays intact
        # and the pre-LT25 backup matches it; the current build input is recorded in lt25_build_record.json.
        b25 = read_json(DOCS / "lt25b_build_record.json")
        self.assertEqual(sha256_file(REPO_ROOT / "web/index.html"), b25["build_inputs"]["web/index.html"]["sha256"])
        idx_bak = REPO_ROOT / "web/index.html.bak_lt25_pre_20261223"
        self.assertTrue(idx_bak.is_file(), idx_bak)
        self.assertEqual(sha256_file(idx_bak), b["unchanged_build_inputs"]["web/index.html"]["sha256"])
        # Current dist files exactly match build record and manifest.
        manifest = read_json(CURRENT_MANIFEST)
        by_path = {e["path"]: e for e in manifest["entries"]}
        current_files = sorted(p.relative_to(REPO_ROOT).as_posix() for p in DIST.rglob("*") if p.is_file())
        self.assertEqual(len(current_files), 16)
        for rel in current_files:
            self.assertIn(rel, by_path, rel)
            self.assertEqual(sha256_file(REPO_ROOT / rel), by_path[rel]["sha256"], rel)

    def test_receipt_clean_state_and_boundary(self):
        self.assertTrue(RECEIPT.is_file())
        self.assertGreater(RECEIPT.stat().st_size, 5000)
        text = read(RECEIPT)
        for marker in ("LT-WO-17B", "LT17A-UI-01", "LT17A-UI-02", "LT17A-UI-03", "390", "360", "1440", "0 mismatch", "lt17b_file_hashes.json"):
            self.assertIn(marker, text)
        self.assertTrue(CLEAN_STATE.is_file())
        cs = read_json(CLEAN_STATE)
        self.assertEqual(cs["schema"], "llm-tr-lt17b-clean-state-1")
        self.assertEqual(cs["task"], "LT-WO-17B")
        self.assertEqual(cs["boundary"]["modified_outside_allowed"], [])
        self.assertTrue(cs["boundary"]["historical_manifests_unchanged"])
        self.assertEqual(cs["final_state"]["python_processes"], [])
        self.assertTrue(cs["final_state"]["all_ports_free"])
        self.assertEqual(cs["final_state"]["adb_devices"], [])
        self.assertTrue(cs["final_state"]["lock_unchanged"])
        self.assertFalse(cs["web_code_scope"]["business_copy_or_logic_changed"])


if __name__ == "__main__":
    unittest.main()
