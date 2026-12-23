# -*- coding: utf-8 -*-
"""Deterministic LT-WO-12B clean-reset Oracle fixtures (alpha / beta / gamma).

Positive/precondition clean-reset fixtures use the clean-reset Saved page
geometry observed in runs/lt10_replay_v81_v1/reset/after.xml:
  row0 alpha [42,967][804,1024]
  row1 beta  [42,1255][804,1312]  (title [42,1255][125,1312])
  row2 gamma [42,1543][804,1600]
Expected new name: f}&(<%xW. Old target beta must disappear; target row1 must
show the truncated strict prefix f}&(; context rows alpha/gamma must remain.

Usage: py -3.9 -B platform\\device\\oracle_fixtures\\build_clean_reset_fixtures.py
"""
from __future__ import annotations

import hashlib
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent / "clean_reset"
REPO_ROOT = Path(__file__).resolve().parents[3]
LT10_RESET_AFTER = REPO_ROOT / "runs" / "lt10_replay_v81_v1" / "reset" / "after.xml"

ALPHA = "alpha"
BETA = "beta"
GAMMA = "gamma"
EXPECTED = "f}&(<%xW"
TRUNCATED = "f}&("


def _node(parent, *, cls="android.widget.TextView", rid="", text="", desc="", clickable="false", focused="false", bounds=""):
    return ET.SubElement(parent, "node", {
        "index": "0", "text": text, "resource-id": rid, "class": cls, "package": "org.wikipedia.alpha",
        "content-desc": desc, "checkable": "false", "checked": "false", "clickable": clickable,
        "enabled": "true", "focusable": "false", "focused": focused, "scrollable": "false",
        "long-clickable": "false", "password": "false", "selected": "false", "bounds": bounds,
    })


def _fmt(bounds):
    return "[%d,%d][%d,%d]" % tuple(bounds)


def _saved_page(rows, *, header=True, empty=False):
    root = ET.Element("hierarchy", {"rotation": "0"})
    if header:
        _node(root, cls="android.widget.TextView", text="Saved", bounds="[42,183][216,268]")
        _node(root, cls="android.widget.FrameLayout", rid="org.wikipedia.alpha:id/nav_tab_reading_lists",
              desc="Saved", clickable="true", bounds="[216,2172][432,2361]")
    if empty:
        _node(root, cls="android.widget.TextView", text="No reading lists yet", bounds="[42,967][804,1024]")
        return root
    for _row_index, title, container_bounds, title_bounds, desc_bounds in rows:
        _node(root, cls="android.view.ViewGroup", rid="org.wikipedia.alpha:id/item_title_container",
              clickable="true", bounds=_fmt(container_bounds))
        _node(root, cls="android.widget.TextView", rid="org.wikipedia.alpha:id/item_title",
              text=title, bounds=_fmt(title_bounds))
        _node(root, cls="android.widget.TextView", rid="org.wikipedia.alpha:id/item_reading_list_statistical_description",
              text="0 articles", bounds=_fmt(desc_bounds))
    return root


def _rows(row_titles, *, y0=967, gap=288, row_height=57, title_widths=None):
    """Build rows with the clean-reset vertical rhythm (967, 1255, 1543)."""
    title_widths = title_widths or [103, 73, 68]
    result = []
    for index, title in enumerate(row_titles):
        if title is None:
            continue
        y = y0 + index * gap
        width = title_widths[index] if index < len(title_widths) else max(60, 14 * len(title))
        result.append((
            index,
            title,
            [42, y, 804, y + row_height],
            [42, y, 42 + width, y + row_height],
            [42, y + 73, 804, y + 124],
        ))
    return result


def _dialog(*, name_bounds, desc_bounds, ok_bounds, cancel_bounds, name_text=EXPECTED, extra_widget=None):
    root = ET.Element("hierarchy", {"rotation": "0"})
    _node(root, cls="android.widget.FrameLayout", bounds="[28,700][1052,1800]")
    _node(root, cls="android.widget.LinearLayout", bounds="[91,900][989,1600]")
    _node(root, cls="android.widget.LinearLayout", rid="org.wikipedia.alpha:id/text_input_container",
          bounds="[133,%d][947,%d]" % (name_bounds[1], name_bounds[3] + 60))
    _node(root, cls="android.widget.EditText", rid="org.wikipedia.alpha:id/text_input",
          text=name_text, clickable="true", focused="true", bounds=_fmt(name_bounds))
    _node(root, cls="android.widget.LinearLayout", rid="org.wikipedia.alpha:id/secondary_text_input_container",
          bounds="[133,%d][947,%d]" % (desc_bounds[1], desc_bounds[3]))
    _node(root, cls="android.widget.EditText", rid="org.wikipedia.alpha:id/secondary_text_input",
          text="Description (optional)", clickable="true", focused="false", bounds=_fmt(desc_bounds))
    if extra_widget:
        _node(root, cls="android.view.View", rid=extra_widget["rid"], text=extra_widget.get("text", ""),
              clickable="true", bounds=extra_widget["bounds"])
    _node(root, cls="android.widget.ScrollView", rid="org.wikipedia.alpha:id/buttonPanel",
          bounds="[91,%d][989,%d]" % (ok_bounds[1] - 37, ok_bounds[3] + 37))
    _node(root, cls="android.widget.Button", rid="android:id/button2", text="Cancel",
          clickable="true", bounds=_fmt(cancel_bounds))
    _node(root, cls="android.widget.Button", rid="android:id/button1", text="OK",
          clickable="true", bounds=_fmt(ok_bounds))
    return root


def _write(root, name):
    path = FIXTURE_DIR / name
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def main():
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    generated = []
    # Recorded clean-reset reference (post-reset, pre-replay state from LT-10).
    if LT10_RESET_AFTER.is_file():
        target = FIXTURE_DIR / "clean_reset_reset_after_reference.xml"
        shutil.copy2(LT10_RESET_AFTER, target)
        generated.append(target)
    generated.append(_write(_saved_page(_rows([ALPHA, TRUNCATED, GAMMA])), "clean_reset_positive_truncated_prefix.xml"))
    generated.append(_write(_saved_page(_rows([ALPHA, EXPECTED, GAMMA])), "clean_reset_negative_full_title.xml"))
    generated.append(_write(_saved_page(_rows([ALPHA, BETA, GAMMA])), "clean_reset_precondition_old_name_beta.xml"))
    generated.append(_write(_saved_page(_rows([ALPHA, GAMMA])), "clean_reset_precondition_target_missing.xml"))
    generated.append(_write(_saved_page([], empty=True), "clean_reset_precondition_empty_saved_page.xml"))
    generated.append(_write(_saved_page([], header=False, empty=True), "clean_reset_precondition_saved_page_not_visible.xml"))
    generated.append(_write(_saved_page(_rows([TRUNCATED, ALPHA, GAMMA])), "clean_reset_perturb_row_order_prefix_moved.xml"))
    generated.append(_write(_saved_page(_rows([GAMMA, TRUNCATED, ALPHA])), "clean_reset_perturb_context_rows_swapped.xml"))
    generated.append(_write(_saved_page(_rows([ALPHA, TRUNCATED, GAMMA], y0=1167)), "clean_reset_perturb_target_row_shifted.xml"))
    generated.append(_write(_saved_page(_rows([TRUNCATED, TRUNCATED, GAMMA])), "clean_reset_perturb_duplicate_prefix.xml"))
    generated.append(_write(_dialog(
        name_bounds=[133, 974, 947, 1120],
        desc_bounds=[133, 1182, 947, 1328],
        ok_bounds=[758, 1407, 926, 1533],
        cancel_bounds=[522, 1407, 737, 1533],
    ), "clean_reset_precondition_dialog_open.xml"))
    generated.append(_write(_dialog(
        name_bounds=[133, 820, 947, 966],
        desc_bounds=[133, 1020, 947, 1120],
        ok_bounds=[758, 1300, 926, 1426],
        cancel_bounds=[522, 1300, 737, 1426],
    ), "clean_reset_perturb_dialog_shifted_click_hits_description.xml"))
    generated.append(_write(_dialog(
        name_bounds=[133, 820, 947, 966],
        desc_bounds=[133, 1180, 947, 1326],
        ok_bounds=[758, 1350, 926, 1476],
        cancel_bounds=[522, 1350, 737, 1476],
        extra_widget={"rid": "org.wikipedia.alpha:id/unrelated_overlay_button", "text": "Unrelated", "bounds": "[700,1000][950,1120]"},
    ), "clean_reset_perturb_same_coord_hits_other_widget.xml"))

    lines = ["# LT-WO-12B clean-reset fixtures", "", "Generated by `build_clean_reset_fixtures.py`.", ""]
    for path in generated:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append("- `%s` (sha256=%s)" % (path.name, digest))
    with (FIXTURE_DIR / "README.md").open("w", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(lines) + "\n")
    print("clean-reset fixtures written:", len(generated))


if __name__ == "__main__":
    main()
