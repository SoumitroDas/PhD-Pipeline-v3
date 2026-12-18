#!/usr/bin/env python3
"""
PhD Pipeline v3.8 - Offline Contract & Schema Parity Test Suite (7 Checks)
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

import cloud_shared_core
from cloud_shared_core import (
    load_schema,
    col_index_to_letter,
    HeaderMap,
    log_daemon_run,
    CloudNotifier,
)
from optimize_sheet_v34 import STANDARD_TAB_WIDTHS


def check_schema_integrity() -> Tuple[bool, str]:
    schema_path = os.path.join(SRC_DIR, "schema.json")
    if not os.path.isfile(schema_path):
        return False, f"Missing canonical schema file at {schema_path}"

    with open(schema_path, "r", encoding="utf-8") as f:
        schema = json.load(f)

    expected_counts = {
        "Scraped_Leads": 15,
        "Email_Drafts": 20,
        "Literature_Radar": 11,
        "Archive_History": 20,
        "Manual_Ingest": 3,
        "Applications_Tracker": 14,
        "Runs_Ledger": 9,
        "Audit_Log": 7,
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

    return True, "All 8 tabs in src/schema.json have contiguous 0-based indices, unique keys, and Archive_History 20-col parity."


def check_headermap_resolution() -> Tuple[bool, str]:
    assert col_index_to_letter(0) == "A"
    assert col_index_to_letter(15) == "P"
    assert col_index_to_letter(19) == "T"
    assert col_index_to_letter(25) == "Z"
    assert col_index_to_letter(26) == "AA"
    assert col_index_to_letter(27) == "AB"

    # 1. Canonical headers
    hm_canon = HeaderMap("Email_Drafts", HeaderMap("Email_Drafts").headers())
    assert hm_canon.width() == 20
    assert hm_canon.idx("notes") == 8
    assert hm_canon.col_num("notes") == 9
    assert hm_canon.col_letter("notes") == "I"
    assert hm_canon.col_letter("snooze_until") == "P"
    assert hm_canon.col_letter("gmail_thread_id") == "Q"
    assert hm_canon.col_letter("decline_reason") == "T"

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
    assert hm_alias.idx("decline_reason") == 19  # positional fallback

    hm_scraped = HeaderMap("Scraped_Leads", ["Date Found", "PI Name", "Decision", "Email", "Paper 1 & DOI"])
    assert hm_scraped.width() == 15
    assert hm_scraped.idx("status") == 2
    assert hm_scraped.col_letter("status") == "C"
    assert hm_scraped.idx("email") == 3
    assert hm_scraped.idx("paper_1") == 4
    assert hm_scraped.idx("identity_confidence") == 14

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

    # 4. Empty header row -> positional fallback across Tabs 4, 6, 7, 8
    hm_empty = HeaderMap("Archive_History", [])
    assert hm_empty.width() == 20
    assert hm_empty.idx("snooze_until") == 15
    assert hm_empty.col_letter("profile_url") == "N"
    assert hm_empty.col_letter("decline_reason") == "T"

    assert HeaderMap("Applications_Tracker").width() == 14
    assert HeaderMap("Runs_Ledger").width() == 9
    assert HeaderMap("Audit_Log").width() == 7

    hm_radar = HeaderMap("Literature_Radar", ["Abstract"])
    assert hm_radar.idx("abstract_notes") == 0

    return True, "HeaderMap resolves canonical headers, legacy aliases, reordered headers, and empty-row fallbacks across 8 tabs."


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

    return True, "optimize_sheet_v34.STANDARD_TAB_WIDTHS and cloud_shared_core.load_schema() match src/schema.json across all 8 tabs."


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
            "const code = fs.readFileSync(process.argv[1], 'utf8') + '\\n;globalThis.__EXPORTS__ = { "
            "headers: SCHEMA_TAB_HEADERS, "
            "mapED: buildColMap([\"PI Name\", \"Profile URL\"], \"Email_Drafts\"), "
            "mapRuns: buildColMap([\"Daemon\", \"Status\", \"Run Timestamp\"], \"Runs_Ledger\") "
            "};';"
            "const sandbox = { PropertiesService: { getScriptProperties: () => ({ getProperty: () => '' }) } };"
            "vm.runInNewContext(code, sandbox);"
            "console.log(JSON.stringify(sandbox.__EXPORTS__));"
        )
        res = subprocess.run([node_bin, "-e", eval_script, code_gs_path], capture_output=True, text=True)
        if res.returncode != 0:
            return False, f"Failed evaluating Code.gs schema in Node: {res.stderr.strip()}"
        parsed = json.loads(res.stdout.strip())
        gs_headers = parsed.get("headers", {})
        test_map = parsed.get("mapED", {})
        test_runs = parsed.get("mapRuns", {})
        if test_map.get("pi_name") != 0 or test_map.get("profile_url") != 1:
            return False, f"Code.gs buildColMap failed reordered Email_Drafts check: {test_map}"
        if test_runs.get("daemon") != 0 or test_runs.get("status") != 1 or test_runs.get("run_timestamp") != 2:
            return False, f"Code.gs buildColMap failed reordered Runs_Ledger check: {test_runs}"
    else:
        m = re.search(r"const\s+SCHEMA_TAB_HEADERS\s*=\s*(\{[\s\S]*?\});", code_text)
        if not m:
            return False, "Could not locate SCHEMA_TAB_HEADERS in Code.gs"
        json_like = re.sub(r"([A-Za-z_][A-Za-z0-9_]*)\s*:", r'"\1":', m.group(1))
        gs_headers = json.loads(json_like)

    if gs_headers != schema_tabs:
        return False, f"Code.gs SCHEMA_TAB_HEADERS mismatch with src/schema.json: {gs_headers} != {schema_tabs}"

    node_note = "node --check passed" if node_bin else "node absent (regex fallback used)"
    return True, f"Code.gs ({node_note}) SCHEMA_TAB_HEADERS matches src/schema.json for all 8 tabs."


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

        if "action: 'trigger_' + daemon" in txt or 'action: "trigger_" + daemon' in txt:
            for d in re.findall(r"triggerDaemon\(\s*['\"]([a-zA-Z0-9_]+)['\"]", txt):
                actions.add(f"trigger_{d}")
            for d in re.findall(r"\b(scout|drafter|nagger|radar)\s*:", txt):
                actions.add(f"trigger_{d}")

        dispatched.update(actions)

    missing = sorted(dispatched - handled_actions)
    if missing:
        return False, f"Unimplemented GAS actions dispatched by clients: {missing}"

    return True, f"All {len(dispatched)} dispatched GAS actions ({sorted(dispatched)}) have handlers in Code.gs."


def check_runs_ledger_telemetry() -> Tuple[bool, str]:
    expected_width = HeaderMap("Runs_Ledger").width()
    if expected_width != 9:
        return False, f"Expected Runs_Ledger width 9, got {expected_width}"

    class MockWS:
        def __init__(self):
            self.rows = []

        def append_row(self, row, tab_name):
            self.rows.append((tab_name, row))

    ws = MockWS()
    alerts = []
    orig_notify = CloudNotifier.notify
    CloudNotifier.notify = staticmethod(lambda msg: alerts.append(msg))
    try:
        log_daemon_run(ws, "scout", "SUCCESS", 12, 4, 1.236, model_used="models/gemini-3.8-flash", trigger="local")
        log_daemon_run(ws, "radar", "FAILED", 5, 0, 2.5, error="TimeoutError: api stalled", trigger="github_actions")
    finally:
        CloudNotifier.notify = orig_notify

    if len(ws.rows) != 2:
        return False, f"Expected 2 appended telemetry rows, got {len(ws.rows)}"

    for tab_name, row in ws.rows:
        if tab_name != "Runs_Ledger":
            return False, f"Expected Runs_Ledger tab, got {tab_name}"
        if len(row) != expected_width:
            return False, f"Expected {expected_width}-column Runs_Ledger row, got {len(row)}: {row}"

    r_ok = ws.rows[0][1]
    assert r_ok[1] == "scout" and r_ok[2] == "local" and r_ok[3] == "SUCCESS"
    assert r_ok[4] == 12 and r_ok[5] == 4 and r_ok[6] == "models/gemini-3.8-flash" and r_ok[7] == 1.24

    r_fail = ws.rows[1][1]
    assert r_fail[1] == "radar" and r_fail[2] == "github_actions" and r_fail[3] == "FAILED"
    assert "TimeoutError" in r_fail[8]
    if len(alerts) != 1 or "radar" not in alerts[0]:
        return False, f"Expected 1 FAILED Telegram alert for radar, got {alerts}"

    return True, "log_daemon_run produces exact 9-column Runs_Ledger rows and triggers alert on FAILED status."


def check_gmail_sync_isolation() -> Tuple[bool, str]:
    gmail_gs_path = os.path.join(REPO_ROOT, "GmailSync.gs")
    if not os.path.isfile(gmail_gs_path):
        return False, f"Missing GmailSync.gs at {gmail_gs_path}"

    with open(gmail_gs_path, "r", encoding="utf-8") as f:
        gs_text = f.read()

    forbidden_patterns = [
        ("function doGet", r"\bfunction\s+doGet\b"),
        ("function doPost", r"\bfunction\s+doPost\b"),
        (".sendEmail(", r"\.sendEmail\s*\("),
        (".send(", r"\.send\s*\("),
    ]
    for label, pat in forbidden_patterns:
        if re.search(pat, gs_text):
            return False, f"Security invariant violated: forbidden pattern '{label}' found in GmailSync.gs"

    schema = load_schema()
    expected_tabs = {
        t: [c["header"] for c in sorted(schema["tabs"][t]["columns"], key=lambda c: c["index"])]
        for t in ("Email_Drafts", "Runs_Ledger", "Audit_Log")
    }

    node_bin = shutil.which("node")
    if node_bin:
        chk = subprocess.run([node_bin, "--check"], input=gs_text, capture_output=True, text=True, encoding="utf-8")
        if chk.returncode != 0:
            return False, f"node --check GmailSync.gs failed: {chk.stderr.strip()}"

        eval_script = (
            "const fs = require('fs'); const vm = require('vm'); const assert = require('assert');"
            "const code = fs.readFileSync(process.argv[1], 'utf8') + ';globalThis.__HDRS__ = GMAIL_SYNC_TAB_HEADERS;';"
            "const sandbox = {};"
            "vm.runInNewContext(code, sandbox);"
            "const colMapED = sandbox.buildGmailColMap(['My Response Status', 'PI Name', 'Gmail Thread ID'], 'Email_Drafts');"
            "assert.strictEqual(colMapED.my_response_status, 0);"
            "assert.strictEqual(colMapED.pi_name, 1);"
            "assert.strictEqual(colMapED.gmail_thread_id, 2);"
            "assert.strictEqual(sandbox.isBounceMessage('Mailer-Daemon@googlemail.com', 'Delivery Status Notification (Failure)', '550 5.1.1 The email account does not exist'), true);"
            "assert.strictEqual(sandbox.isBounceMessage('prof@mit.edu', 'Re: PhD position', 'Happy to chat next week.'), false);"
            "assert.strictEqual(sandbox.isAutoReplyMessage('Automatic reply: Out of Office', 'I am away from the office until Jan 4.'), true);"
            "assert.strictEqual(sandbox.isAutoReplyMessage('Re: PhD inquiry', 'Please send your CV.'), false);"
            "const rawReply = ['Thanks for reaching out! Please send your CV.', '', 'Best,', 'Dr. Ada', '-- ', 'MIT Math', '', 'On Fri, Dec 18, 2026 at 9:00 AM Soumitro <s@x.com> wrote:', '> Dear Dr. Ada,', '> Prior message'].join(String.fromCharCode(10));"
            "const stripped = sandbox.stripQuotedEmailText(rawReply);"
            "assert(stripped.includes('Please send your CV') && !stripped.includes('Prior message') && !stripped.includes('MIT Math'), stripped);"
            "console.log(JSON.stringify(sandbox.__HDRS__));"
        )
        res = subprocess.run([node_bin, "-e", eval_script, gmail_gs_path], capture_output=True, text=True, encoding="utf-8")
        if res.returncode != 0:
            return False, f"Failed evaluating GmailSync.gs in Node: {res.stderr.strip()}"
        gs_headers = json.loads(res.stdout.strip())
    else:
        m = re.search(r"const\s+GMAIL_SYNC_TAB_HEADERS\s*=\s*(\{[\s\S]*?\});", gs_text)
        if not m:
            return False, "Could not locate GMAIL_SYNC_TAB_HEADERS in GmailSync.gs"
        json_like = re.sub(r"([A-Za-z_][A-Za-z0-9_]*)\s*:", r'"\1":', m.group(1))
        gs_headers = json.loads(json_like)

    if gs_headers != expected_tabs:
        return False, f"GmailSync.gs GMAIL_SYNC_TAB_HEADERS mismatch with src/schema.json: {gs_headers} != {expected_tabs}"

    node_note = "node --check & pure-helper tests passed" if node_bin else "node absent (regex fallback used)"
    return True, f"GmailSync.gs ({node_note}) enforces web-isolation, draft-only safety, and 20/9/7-column schema parity."


def run_all_contracts() -> bool:
    print("=" * 68)
    print("  PhD Pipeline v3.8 - Offline Contract & Schema Parity Suite (7 Checks)")
    print("=" * 68)

    checks = [
        ("1. Schema Integrity (src/schema.json)", check_schema_integrity),
        ("2. HeaderMap Alias & Reorder Resolution", check_headermap_resolution),
        ("3. Python Width & Schema Parity", check_python_width_and_schema_parity),
        ("4. Code.gs Syntax & Schema Parity", check_code_gs_syntax_and_schema_parity),
        ("5. Frontend/Python -> Code.gs Action Contract", check_action_contracts),
        ("6. Runs_Ledger Telemetry Width & Failure Alert", check_runs_ledger_telemetry),
        ("7. GmailSync.gs Isolation & Schema Parity", check_gmail_sync_isolation),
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
    print("  CONTRACT SUITE SUMMARY: " + ("7/7 PASSED" if all_ok else "FAILED"))
    print("=" * 68)
    return all_ok


if __name__ == "__main__":
    sys.exit(0 if run_all_contracts() else 1)
