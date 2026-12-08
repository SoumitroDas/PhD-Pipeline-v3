#!/usr/bin/env python3
"""
PhD Pipeline v3.7 - Offline Contract & Schema Parity Test Suite (5 Checks)
Runs purely offline (zero network or Google API calls required).
"""

import os
import re
import sys
import json
import shutil
import subprocess
from typing import Dict, List, Set, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SRC_DIR)
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from cloud_shared_core import load_schema, col_index_to_letter, HeaderMap
from optimize_sheet_v34 import STANDARD_TAB_WIDTHS


def check_schema_integrity() -> Tuple[bool, str]:
    schema_path = os.path.join(SRC_DIR, "schema.json")
    if not os.path.isfile(schema_path):
        return False, f"Missing canonical schema file at {schema_path}"

    with open(schema_path, "r", encoding="utf-8") as f:
        schema = json.load(f)

    expected_counts = {
        "Scraped_Leads": 13,
        "Email_Drafts": 16,
        "Literature_Radar": 11,
        "Archive_History": 16,
        "Manual_Ingest": 3,
    }
    tabs = schema.get("tabs", {})
    if set(tabs.keys()) != set(expected_counts.keys()):
        return False, f"Tab mismatch: expected {sorted(expected_counts.keys())}, got {sorted(tabs.keys())}"

    for tab_name, expected_len in expected_counts.items():
        cols = tabs[tab_name].get("columns", [])
        if len(cols) != expected_len:
            return False, f"{tab_name}: expected {expected_len} columns, found {len(cols)}"

        indices = [c.get("index") for c in cols]
        if indices != list(range(expected_len)):
            return False, f"{tab_name}: non-contiguous indices {indices}"

        keys = [c.get("key", "").strip() for c in cols]
        if any(not k for k in keys) or len(set(keys)) != len(keys):
            return False, f"{tab_name}: duplicate or empty column keys {keys}"

        headers = [c.get("header", "").strip() for c in cols]
        if any(not h for h in headers):
            return False, f"{tab_name}: empty canonical header found"

    if tabs["Email_Drafts"]["columns"] != tabs["Archive_History"]["columns"]:
        return False, "Email_Drafts and Archive_History columns do not match"

    return True, "All 5 tabs in src/schema.json have contiguous 0-based indices, unique keys, and Archive_History 16-col parity."


def check_headermap_resolution() -> Tuple[bool, str]:
    assert col_index_to_letter(0) == "A"
    assert col_index_to_letter(15) == "P"
    assert col_index_to_letter(25) == "Z"
    assert col_index_to_letter(26) == "AA"
    assert col_index_to_letter(27) == "AB"

    # 1. Canonical headers
    hm_canon = HeaderMap("Email_Drafts", HeaderMap("Email_Drafts").headers())
    assert hm_canon.width() == 16
    assert hm_canon.idx("notes") == 8
    assert hm_canon.col_num("notes") == 9
    assert hm_canon.col_letter("notes") == "I"
    assert hm_canon.col_letter("snooze_until") == "P"

    # 2. Legacy aliases
    legacy_ed_headers = [
        "Date Drafted", "PI Name", "Email", "Subject Line", "Full Email Body",
        "Pre-Send Checklist & CV Advice", "Dispatch Status (DRAFT / SENT)",
        "PI Reply Status", "Reply Summary / Notes", "F1 Due", "F2 Due",
        "Application Deadline", "Portal Link", "Profile URL", "Last Contact Date",
        "Snooze Until Date"
    ]
    hm_alias = HeaderMap("Email_Drafts", legacy_ed_headers)
    assert hm_alias.idx("inst_dept") == 5
    assert hm_alias.idx("dispatch_status") == 6
    assert hm_alias.idx("deadline") == 11
    assert hm_alias.idx("portal_link") == 12
    assert hm_alias.idx("profile_url") == 13

    hm_scraped = HeaderMap("Scraped_Leads", ["Date Found", "PI Name", "Decision", "Email", "Paper 1 & DOI"])
    assert hm_scraped.idx("status") == 2
    assert hm_scraped.col_letter("status") == "C"
    assert hm_scraped.idx("email") == 3
    assert hm_scraped.idx("paper_1") == 4

    # 3. Reordered header row
    reordered = [
        "Snooze Until Date", "PI Name", "Reply Summary / Notes", "PI Reply Status",
        "Email", "Institution & Dept", "Application Deadline"
    ]
    hm_reord = HeaderMap("Email_Drafts", reordered)
    assert hm_reord.idx("snooze_until") == 0 and hm_reord.col_letter("snooze_until") == "A"
    assert hm_reord.idx("notes") == 2 and hm_reord.col_letter("notes") == "C"
    assert hm_reord.idx("reply_status") == 3 and hm_reord.col_letter("reply_status") == "D"
    assert hm_reord.idx("deadline") == 6 and hm_reord.col_letter("deadline") == "G"
    sample_row = ["2026-12-20", "Dr. Ada", "Note body", "Positive", "ada@ox.ac.uk", "Oxford", "Jan 2027"]
    assert hm_reord.get(sample_row, "pi_name") == "Dr. Ada"
    assert hm_reord.get(sample_row, "notes") == "Note body"
    assert hm_reord.get(sample_row, "f1_due", "MISSING") == "MISSING"

    # 4. Empty header row -> positional fallback
    hm_empty = HeaderMap("Archive_History", [])
    assert hm_empty.idx("snooze_until") == 15
    assert hm_empty.col_letter("profile_url") == "N"
    assert hm_empty.col_letter("notes") == "I"

    hm_radar = HeaderMap("Literature_Radar", ["Abstract"])
    assert hm_radar.idx("abstract_notes") == 0

    return True, "HeaderMap resolves canonical headers, legacy aliases, reordered headers, and empty-row fallbacks."


def check_python_width_and_schema_parity() -> Tuple[bool, str]:
    schema = load_schema()
    schema_tabs = schema.get("tabs", {})
    if set(STANDARD_TAB_WIDTHS.keys()) != set(schema_tabs.keys()):
        return False, f"STANDARD_TAB_WIDTHS tabs {sorted(STANDARD_TAB_WIDTHS.keys())} != schema tabs {sorted(schema_tabs.keys())}"

    for tab_name, widths in STANDARD_TAB_WIDTHS.items():
        schema_cols = schema_tabs[tab_name]["columns"]
        if len(widths) != len(schema_cols):
            return False, f"{tab_name}: STANDARD_TAB_WIDTHS has {len(widths)} entries vs {len(schema_cols)} in schema.json"
        for i, span in enumerate(widths):
            if span[0] != i or span[1] != i + 1 or span[2] <= 0:
                return False, f"{tab_name}: invalid width tuple {span} at index {i}"

    return True, "optimize_sheet_v34.STANDARD_TAB_WIDTHS and cloud_shared_core.load_schema() match src/schema.json across all 5 tabs."


def check_code_gs_syntax_and_schema_parity() -> Tuple[bool, str]:
    code_gs_path = os.path.join(REPO_ROOT, "Code.gs")
    if not os.path.isfile(code_gs_path):
        return False, f"Missing Code.gs at {code_gs_path}"

    with open(code_gs_path, "r", encoding="utf-8") as f:
        code_text = f.read()

    schema = load_schema()
    schema_tabs = {
        t: [c["header"] for c in sorted(cfg["columns"], key=lambda c: c["index"])]
        for t, cfg in schema["tabs"].items()
    }

    node_bin = shutil.which("node")
    gs_headers = None
    if node_bin:
        chk = subprocess.run([node_bin, "--check"], input=code_text, capture_output=True, text=True, encoding="utf-8")
        if chk.returncode != 0:
            return False, f"node --check Code.gs failed: {chk.stderr.strip()}"

        eval_script = (
            "const fs = require('fs'); const vm = require('vm');"
            "const code = fs.readFileSync(process.argv[1], 'utf8') + '\\n;globalThis.__EXPORTS__ = { headers: SCHEMA_TAB_HEADERS, map: buildColMap([\"PI Name\", \"Profile URL\"], \"Email_Drafts\") };';"
            "const sandbox = { PropertiesService: { getScriptProperties: () => ({ getProperty: () => '' }) } };"
            "vm.runInNewContext(code, sandbox);"
            "console.log(JSON.stringify(sandbox.__EXPORTS__));"
        )
        res = subprocess.run([node_bin, "-e", eval_script, code_gs_path], capture_output=True, text=True)
        if res.returncode != 0:
            return False, f"Failed evaluating Code.gs schema in Node: {res.stderr.strip()}"
        parsed = json.loads(res.stdout.strip())
        gs_headers = parsed.get("headers", {})
        test_map = parsed.get("map", {})
        if test_map.get("pi_name") != 0 or test_map.get("profile_url") != 1:
            return False, f"Code.gs buildColMap failed reordered header check: {test_map}"
    else:
        m = re.search(r"const\s+SCHEMA_TAB_HEADERS\s*=\s*(\{[\s\S]*?\});", code_text)
        if not m:
            return False, "Could not locate SCHEMA_TAB_HEADERS in Code.gs"
        json_like = re.sub(r"([A-Za-z_][A-Za-z0-9_]*)\s*:", r'"\1":', m.group(1))
        gs_headers = json.loads(json_like)

    if gs_headers != schema_tabs:
        return False, f"Code.gs SCHEMA_TAB_HEADERS mismatch with src/schema.json: {gs_headers} != {schema_tabs}"

    node_note = "node --check passed" if node_bin else "node absent (regex fallback used)"
    return True, f"Code.gs ({node_note}) SCHEMA_TAB_HEADERS matches src/schema.json for all 5 tabs."


def check_action_contracts() -> Tuple[bool, str]:
    code_gs_path = os.path.join(REPO_ROOT, "Code.gs")
    with open(code_gs_path, "r", encoding="utf-8") as f:
        code_text = f.read()

    handled_actions: Set[str] = set(re.findall(r'data\.action\s*===\s*[\'"]([a-zA-Z0-9_]+)[\'"]', code_text))

    scan_targets = [
        "docs/index.html",
        "src/cloud_shared_core.py",
        "src/fix_profiles.py",
        "src/nagger_v3.py",
        "src/optimize_sheet_v34.py",
        "src/test_pipeline.py",
    ]

    dispatched: Set[str] = set()
    per_file: Dict[str, List[str]] = {}
    for rel in scan_targets:
        full_path = os.path.join(REPO_ROOT, rel)
        with open(full_path, "r", encoding="utf-8") as f:
            txt = f.read()

        hits = re.findall(
            r'(?:postGAS\s*\(\s*\{[^\}]*?action:\s*[\'"]([a-zA-Z0-9_]+)[\'"]|[\'"]action[\'"]\s*:\s*[\'"]([a-zA-Z0-9_]+)[\'"])',
            txt,
            re.S,
        )
        actions = {a or b for a, b in hits}

        # Handle triggerDaemon('scout' | 'drafter' | 'nagger' | 'radar') -> 'trigger_' + daemon in docs/index.html
        if "action: 'trigger_' + daemon" in txt or 'action: "trigger_" + daemon' in txt:
            for d in re.findall(r"triggerDaemon\(\s*['\"]([a-zA-Z0-9_]+)['\"]", txt):
                actions.add(f"trigger_{d}")
            for d in re.findall(r"\b(scout|drafter|nagger|radar)\s*:", txt):
                actions.add(f"trigger_{d}")

        per_file[rel] = sorted(actions)
        dispatched.update(actions)

    missing = sorted(dispatched - handled_actions)
    if missing:
        return False, f"Unimplemented GAS actions dispatched by clients: {missing}"

    return True, f"All {len(dispatched)} dispatched GAS actions ({sorted(dispatched)}) have handlers in Code.gs."


def run_all_contracts() -> bool:
    print("=" * 68)
    print("  PhD Pipeline v3.7 - Offline Contract & Schema Parity Suite (5 Checks)")
    print("=" * 68)

    checks = [
        ("1. Schema Integrity (src/schema.json)", check_schema_integrity),
        ("2. HeaderMap Alias & Reorder Resolution", check_headermap_resolution),
        ("3. Python Width & Schema Parity", check_python_width_and_schema_parity),
        ("4. Code.gs Syntax & Schema Parity", check_code_gs_syntax_and_schema_parity),
        ("5. Frontend/Python -> Code.gs Action Contract", check_action_contracts),
    ]

    all_ok = True
    for label, fn in checks:
        print(f"\nRunning {label}...")
        try:
            ok, msg = fn()
        except Exception as e:
            ok, msg = False, f"Exception: {e}"
        tag = "[PASS]" if ok else "[FAIL]"
        print(f"  {tag} {msg}")
        if not ok:
            all_ok = False

    print("\n" + "=" * 68)
    print("  CONTRACT SUITE SUMMARY: " + ("5/5 PASSED" if all_ok else "FAILED"))
    print("=" * 68)
    return all_ok


if __name__ == "__main__":
    sys.exit(0 if run_all_contracts() else 1)
