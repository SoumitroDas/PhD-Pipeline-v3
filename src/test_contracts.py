#!/usr/bin/env python3
"""
PhD Pipeline v3.8 - Offline Contract & Schema Parity Test Suite (11 Checks)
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


def check_proposal_bank_and_drafter() -> Tuple[bool, str]:
    import datetime as _dt
    from drafter_v3 import load_proposal_bank, _match_proposal_module, DrafterV3Guarded
    from nagger_v3 import NaggerV3Guarded

    bank_path = os.path.join(REPO_ROOT, "assets", "proposal_bank.json")
    if not os.path.isfile(bank_path):
        return False, f"Missing assets/proposal_bank.json at {bank_path}"

    raw_text = open(bank_path, "r", encoding="utf-8").read()
    if "10.1080/25765299.2026.2651569" not in raw_text:
        return False, "assets/proposal_bank.json must anchor verified DOI 10.1080/25765299.2026.2651569"

    bank = load_proposal_bank()
    req_clusters = {"epidemiology", "parameter_estimation", "pinns", "fractional", "predator_prey"}
    if set(bank.keys()) != req_clusters:
        return False, f"Expected clusters {sorted(req_clusters)}, got {sorted(bank.keys())}"

    for cid in req_clusters:
        mod = bank[cid]
        for field in ("keywords", "verified_anchor", "core_pitch", "cv_emphasis", "allowed_quotes"):
            val = mod.get(field)
            if not val:
                return False, f"Cluster '{cid}' missing or empty field '{field}'"

    # Keyword matching & default fallback
    assert _match_proposal_module("Caputo derivative and Adams-Bashforth-Moulton scheme", bank)["cluster_id"] == "fractional"
    assert _match_proposal_module("Physics-Informed Neural Networks and PyTorch", bank)["cluster_id"] == "pinns"
    assert _match_proposal_module("Unrelated ceramics seminar topic", bank)["cluster_id"] == "epidemiology"

    # Fail-closed Claims Ledger verifier
    ep_mod = bank["epidemiology"]
    cv_sample = "Master of Science (M.Sc.) in Applied Mathematics at University of Rajshahi."
    abs_sample = "We analyze vector-host reproduction number thresholds with noisy surveillance incidence."
    good_claims = [
        {"claim": "M.Sc. in Applied Math", "source": "CANDIDATE_CV", "verbatim_quote": "Applied Mathematics at University of Rajshahi"},
        {"claim": "PI studies reproduction thresholds", "source": "PI_ABSTRACT", "verbatim_quote": "vector-host reproduction number thresholds"},
        {"claim": "Published in Q1 journal", "source": "PROPOSAL_BANK", "verbatim_quote": "DOI: 10.1080/25765299.2026.2651569"},
    ]
    ok_res = DrafterV3Guarded._verify_claims_ledger(good_claims, cv_sample, abs_sample, ep_mod)
    assert ok_res["passed"] is True and len(ok_res["verified"]) == 3 and not ok_res["unverified"], ok_res

    bad_claims = good_claims + [
        {"claim": "Hallucinated award", "source": "CANDIDATE_CV", "verbatim_quote": "Fields Medal Winner 2025"},
        {"claim": "Too short quote", "source": "PI_ABSTRACT", "verbatim_quote": "thresholds"},
    ]
    bad_res = DrafterV3Guarded._verify_claims_ledger(bad_claims, cv_sample, abs_sample, ep_mod)
    assert bad_res["passed"] is False and len(bad_res["unverified"]) == 2, bad_res

    empty_res = DrafterV3Guarded._verify_claims_ledger([], cv_sample, abs_sample, ep_mod)
    assert empty_res["passed"] is False

    # Regional classification
    assert DrafterV3Guarded._infer_region("MIT | Mathematics", "prof@mit.edu") == "usa_canada"
    assert DrafterV3Guarded._infer_region("University of Waterloo | Applied Math", "p@uwaterloo.ca") == "usa_canada"
    assert DrafterV3Guarded._infer_region("University of Oxford | Maths", "pi@maths.ox.ac.uk") == "europe_uk"
    assert DrafterV3Guarded._infer_region("Heidelberg University | Biomathematics", "pi@uni-heidelberg.de") == "europe_uk"
    assert DrafterV3Guarded._infer_region("Sorbonne University", "pi@sorbonne-universite.fr") == "europe_uk"
    assert DrafterV3Guarded._infer_region("University of Sydney | Math", "pi@sydney.edu.au") == "other"

    # Partially-pooled hierarchical bandit calculation
    hdr = HeaderMap("Email_Drafts").headers()
    mock_rows = {
        "Email_Drafts": [
            hdr,
            ["2026-12-01", "Prof EU", "a@ox.ac.uk", "S", "B", "Oxford | Math", "SENT", "Positive", "[Structure: S4]", "", "2026-12-10"],
            ["2026-12-01", "Prof US", "b@mit.edu", "S", "B", "MIT | Math", "SENT", "Declined", "[Structure: S1]", "", "2026-12-10"],
        ]
    }
    eu_params = DrafterV3Guarded._compute_pooled_bandit_params(mock_rows, target_region="europe_uk", today=_dt.date(2026, 12, 18))
    us_params = DrafterV3Guarded._compute_pooled_bandit_params(mock_rows, target_region="usa_canada", today=_dt.date(2026, 12, 18))
    # Europe_UK S4: 1.0 (base) + 1.0 (prior) + 1 (k_global) + 0.5*1 (k_reg) = 3.5; beta = 1.0 + 0 + 0 = 1.0
    assert eu_params["S4"]["alpha"] == 3.5 and eu_params["S4"]["beta"] == 1.0, eu_params["S4"]
    # USA_Canada S2: 1.0 + 0.5 (prior) = 1.5; S1 beta: 1.0 + 1 (global loss) + 0.5*1 (reg loss) = 2.5
    assert us_params["S2"]["alpha"] == 1.5 and us_params["S1"]["beta"] == 2.5, us_params

    # Coupling check with NaggerV3Guarded._extract_inbound_reply_text
    sample_checklist = (
        "[Structure: S2] [Cluster: epidemiology] [Region: usa_canada]\n"
        "⚠ UNVERIFIED CLAIM(S): Sample warning\n"
        "PRE-SEND CHECKLIST:\n"
        "• Verify DOI citation\n"
        "CLAIMS LEDGER:\n"
        "• [VERIFIED:PROPOSAL_BANK] DOI: 10.1080/25765299.2026.2651569\n"
        "CV EMPHASIS:\n"
        "Emphasize Q1 Dengue carrying-capacity ODE paper and bifurcation analysis."
    )
    assert NaggerV3Guarded._extract_inbound_reply_text(sample_checklist) == ""

    return True, "proposal_bank.json (5 clusters), Claims Ledger fail-closed verifier, hierarchical bandit, and Nagger coupling passed."


def check_p2_2_grants_brief_and_reputation() -> Tuple[bool, str]:
    import datetime as _dt
    from scout_v3 import ScoutV3Guarded
    from nagger_v3 import NaggerV3Guarded

    # 1. Active grant parser (NSF / NIH / UKRI dates & institution matching)
    records = [
        {"agency": "NSF", "id": "DMS-2401", "awardeeName": "Stanford University", "expDate": "08/31/2026", "title": "Expired prior to 2027"},
        {"agency": "NSF", "id": "DMS-2499", "awardeeName": "Unrelated College", "expDate": "08/31/2028", "title": "Mismatched uni"},
        {"agency": "NIH", "project_num": "1R01AI999", "organization": {"org_name": "Johns Hopkins University"}, "project_end_date": "2028-09-30", "project_title": "Vector-Borne SEIR"},
    ]
    matched = ScoutV3Guarded._parse_active_grant_records(records, min_end_date="2027-09-01", institution="Johns Hopkins University")
    assert matched is not None and matched["award_id"] == "1R01AI999" and matched["end_date"] == "2028-09-30", matched
    rejected_exp = ScoutV3Guarded._parse_active_grant_records([records[0]], min_end_date="2027-09-01", institution="Stanford University")
    assert rejected_exp is None
    rejected_inst = ScoutV3Guarded._parse_active_grant_records([records[1]], min_end_date="2027-09-01", institution="Johns Hopkins University")
    assert rejected_inst is None

    # 2. Decline-reason source yield learning
    sc_hdr = HeaderMap("Scraped_Leads").headers()
    sc_rows = [
        sc_hdr,
        ["2026-12-01", "P1", "U1", "D1", "O1", "https://spamportal.example/1", "", "", "7/10", "Rolling", "REJECTED", "p1@u1.edu", "", "Bad source", "UNVERIFIED"],
        ["2026-12-01", "P2", "U2", "D2", "O2", "https://spamportal.example/2", "", "", "7/10", "Rolling", "REJECTED", "p2@u2.edu", "", "Bad source", "UNVERIFIED"],
        ["2026-12-01", "P3", "U3", "D3", "O3", "https://spamportal.example/3", "", "", "7/10", "Rolling", "REJECTED", "p3@u3.edu", "", "Bad source", "UNVERIFIED"],
        ["2026-12-01", "P4", "U4", "D4", "O4", "https://spamportal.example/4", "", "", "7/10", "Rolling", "REJECTED", "p4@u4.edu", "", "Unfunded", "UNVERIFIED"],
        ["2026-12-01", "P5", "U5", "D5", "O5", "https://spamportal.example/5", "", "", "7/10", "Rolling", "REJECTED", "p5@u5.edu", "", "Not my field", "UNVERIFIED"],
        ["2026-12-01", "P6", "U6", "D6", "O6", "https://gooduni.edu/job", "", "", "9/10", "Rolling", "APPROVED", "p6@gooduni.edu", "", "", "ID-LINKED"],
    ]
    rates = ScoutV3Guarded._compute_source_accept_rates(sc_rows)
    assert rates["spamportal.example"]["penalized"] is True and rates["spamportal.example"]["accept_rate"] == 0.0, rates
    assert rates["gooduni.edu"]["penalized"] is False and rates["gooduni.edu"]["accept_rate"] == 1.0, rates

    # 3. Reputation guard (same-dept block within 7d + >10% bounce pause threshold)
    ed_hdr = HeaderMap("Email_Drafts").headers()
    today_ref = _dt.date(2026, 12, 18)
    ed_rows = [
        ed_hdr,
        ["2026-12-12", "Prof 1", "p1@ox.ac.uk", "S", "B", "Oxford | Mathematics", "SENT", "Bounced", "", "2026-12-22", "2027-01-02", "Rolling", "", "", "2026-12-12", "", "", "0", "", ""],
        ["2026-12-13", "Prof 2", "p2@mit.edu", "S", "B", "MIT | Applied Math", "SENT", "No Reply", "", "2026-12-18", "2026-12-29", "Rolling", "", "", "2026-12-13", "", "", "0", "", ""],
        ["2026-12-14", "Prof 3", "p3@eth.ch", "S", "B", "ETH | Math", "SENT", "Positive", "Happy to chat", "2026-12-24", "2027-01-04", "Rolling", "", "", "2026-12-15", "", "", "0", "Pending My Reply", ""],
        ["2026-12-15", "Prof 4", "p4@toronto.ca", "S", "B", "Toronto | Math", "SENT", "No Reply", "", "2026-12-25", "2027-01-05", "Rolling", "", "", "2026-12-15", "", "", "0", "", ""],
        ["2026-12-16", "Prof 5", "p5@warwick.ac.uk", "S", "B", "Warwick | Math", "SENT", "No Reply", "", "2026-12-26", "2027-01-06", "Rolling", "", "", "2026-12-16", "", "", "0", "", ""],
    ]
    rep = NaggerV3Guarded.check_reputation_guard(ed_rows, today=today_ref)
    assert rep["sent_7d"] == 5 and rep["bounces_7d"] == 1 and rep["pause_outreach"] is True, rep
    assert any("mit | applied math" in d for d in rep["blocked_departments"]), rep["blocked_departments"]

    # 4. Morning Brief 5 sections in exact order
    app_hdr = HeaderMap("Applications_Tracker").headers()
    app_rows = [
        app_hdr,
        ["APP-1", "Prof 3", "ETH Zurich", "Switzerland", "Math", "https://ethz.ch", "2026-12-25T23:59", "Europe/Zurich", "Waived", '{"cv":true,"sop":false}', "C1", "ESOP", '[{"name":"Ref1","status":"Submitted"}]', "Preparing"],
    ]
    sc_brief_rows = [
        sc_hdr,
        ["2026-12-17", "Prof 7", "Waterloo", "Applied Math", "PhD [Active Grant Verified: NSF DMS-1 (ends 2028-09-01)]", "https://waterloo.ca", "Paper", "None", "9/10", "Rolling", "PENDING_APPROVAL", "p7@uwaterloo.ca", "", "", "ID-LINKED"],
    ]
    rad_hdr = HeaderMap("Literature_Radar").headers()
    rad_rows = [
        rad_hdr,
        ["2026-12-18", "PINN SEIR Dengue Model", "Author A", "JMB", "2026-12-15", "https://doi.org/10.1000/test", "PINNs", "Hybrid ODE", "Mix", "High", ""],
    ]
    brief = NaggerV3Guarded.build_morning_brief(ed_rows, app_rows, sc_brief_rows, rad_rows, today=today_ref)
    sec_markers = ["Respond Now", "Due Today", "Application Risks", "Pending High-Fit", "Top Radar Paper"]
    positions = [brief.index(m) for m in sec_markers]
    assert positions == sorted(positions), f"Morning brief sections out of order: {positions}\n{brief}"
    assert "Prof 3" in brief and "Prof 2" in brief and "ETH Zurich" in brief and "Prof 7" in brief and "PINN SEIR Dengue Model" in brief, brief

    # 5. Inline script syntax check on docs/index.html & action check
    html_path = os.path.join(REPO_ROOT, "docs", "index.html")
    html_text = open(html_path, "r", encoding="utf-8").read()
    assert "undo_last_action" in html_text and "decline_reason" in html_text and "declineUndoSnackbar" in html_text
    node_bin = shutil.which("node")
    if node_bin:
        scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html_text, re.S | re.I)
        for idx, s in enumerate(scripts):
            if not s.strip():
                continue
            chk = subprocess.run([node_bin, "--check"], input=s, capture_output=True, text=True, encoding="utf-8")
            if chk.returncode != 0:
                return False, f"docs/index.html script[{idx}] failed node --check: {chk.stderr.strip()}"

    return True, "Grant record parser, yield penalty, reputation guard, 5-section morning brief, and undo UI parity passed."


def check_p2_3_agentic_guardrails() -> Tuple[bool, str]:
    code_gs_path = os.path.join(REPO_ROOT, "Code.gs")
    code_text = open(code_gs_path, "r", encoding="utf-8").read()
    html_text = open(os.path.join(REPO_ROOT, "docs", "index.html"), "r", encoding="utf-8").read()

    assert "confirm_agent_crm_update" in html_text and "confirm_agent_crm_update" in code_text
    assert "confirm_agent_code_pr" in html_text and "confirm_agent_code_pr" in code_text

    # Static safety check inside confirm_agent_code_pr handler block
    m_pr = re.search(r'if\s*\(\s*data\.action\s*===\s*"confirm_agent_code_pr"\s*\)([\s\S]*?)throw new Error\("Unknown action', code_text)
    if not m_pr:
        return False, "Could not locate confirm_agent_code_pr handler block in Code.gs"
    pr_block = m_pr.group(1)
    if "agent/patch-" not in pr_block or "branch: newBranch" not in pr_block:
        return False, "confirm_agent_code_pr must enforce agent/patch- branch naming and pass branch: newBranch"
    if re.search(r'putPayload[\s\S]{0,200}branch\s*:\s*["\']Smain["\']', pr_block):
        return False, "Safety violation: putPayload must never commit directly to Smain"

    node_bin = shutil.which("node")
    if not node_bin:
        return False, "Node.js is required to execute Code.gs agentic guardrail unit checks"

    # Syntax check docs/index.html inline scripts
    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html_text, re.S | re.I)
    for idx, s in enumerate(scripts):
        if not s.strip():
            continue
        chk = subprocess.run([node_bin, "--check"], input=s, capture_output=True, text=True, encoding="utf-8")
        if chk.returncode != 0:
            return False, f"docs/index.html script[{idx}] failed node --check: {chk.stderr.strip()}"

    eval_script = (
        "const fs = require('fs'); const vm = require('vm'); const assert = require('assert');"
        "const code = fs.readFileSync(process.argv[1], 'utf8');"
        "const sandbox = { PropertiesService: { getScriptProperties: () => ({ getProperty: () => '' }) } };"
        "vm.runInNewContext(code, sandbox);"
        "for (const okPath of ['src/scout_v3.py', 'docs/index.html', 'assets/proposal_bank.json', 'Code.gs', 'GmailSync.gs']) {"
        "  assert.strictEqual(sandbox.validateAgentCodePath(okPath).ok, true, 'Expected allowed: ' + okPath);"
        "}"
        "for (const badPath of ['.github/workflows/phd_pipeline_v3.yml', '../secret.txt', '.env', '.git/config', '/abs/path.py']) {"
        "  assert.strictEqual(sandbox.validateAgentCodePath(badPath).ok, false, 'Expected rejected: ' + badPath);"
        "}"
        "assert.strictEqual(sandbox.validateAgentCrmChanges('Audit_Log', { notes: 'x' }).ok, false);"
        "assert.strictEqual(sandbox.validateAgentCrmChanges('Runs_Ledger', { status: 'SUCCESS' }).ok, false);"
        "assert.strictEqual(sandbox.validateAgentCrmChanges('Email_Drafts', { email: 'a@b.com' }).ok, false);"
        "assert.strictEqual(sandbox.validateAgentCrmChanges('Email_Drafts', { gmail_thread_id: 't1' }).ok, false);"
        "const okED = sandbox.validateAgentCrmChanges('Email_Drafts', { reply_status: 'Positive', snooze_until: '2026-12-30' });"
        "assert.strictEqual(okED.ok, true);"
        "assert.strictEqual(okED.sanitized.reply_status, 'Positive');"
        "assert.strictEqual(sandbox.validateAgentCrmChanges('Scraped_Leads', { status: 'APPROVED', decline_reason: '' }).ok, true);"
        "assert.strictEqual(sandbox.validateAgentCrmChanges('Applications_Tracker', { stage: 'Submitted', scholarship: 'DAAD' }).ok, true);"
        "const pOk = sandbox.applyUniqueCodePatch('const x = 1;\\nconst y = 2;', 'const y = 2;', 'const y = 42;');"
        "assert.strictEqual(pOk.ok, true);"
        "assert(pOk.updatedContent.includes('const y = 42;'));"
        "assert.strictEqual(sandbox.applyUniqueCodePatch('const x = 1;', 'missing_snippet_here', 'z').ok, false);"
        "assert.strictEqual(sandbox.applyUniqueCodePatch('repeat_block\\nrepeat_block', 'repeat_block', 'z').ok, false);"
        "assert.strictEqual(sandbox.applyUniqueCodePatch('const abc = 1;', 'abc = 1', 'z').ok, false);"
        "console.log('P2-3 Node guardrails OK');"
    )
    res = subprocess.run([node_bin, "-e", eval_script, code_gs_path], capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        return False, f"Code.gs guardrail tests failed: {res.stderr.strip()}"

    return True, "validateAgentCodePath, validateAgentCrmChanges, applyUniqueCodePatch, PR branch isolation, and Level 1/2 UI parity passed."


def check_p3_1_pivots_and_interview_sim() -> Tuple[bool, str]:
    from scout_v3 import ScoutV3Guarded

    works = [
        {
            "publication_year": 2021,
            "title": "Old SEIR paper",
            "doi": "https://doi.org/10.1000/old",
            "abstract_inverted_index": {"Compartmental": [0], "SEIR": [1]},
            "authorships": [{"author": {"display_name": "Too Old Collaborator", "id": "https://openalex.org/A1"}}],
        },
        {
            "publication_year": 2025,
            "title": "Surgical resection and nursing cohort survey",
            "doi": "https://doi.org/10.1000/clinical",
            "abstract_inverted_index": {"Postoperative": [0], "patient": [1], "outcomes": [2]},
            "authorships": [{"author": {"display_name": "Clinical Surgeon", "id": "https://openalex.org/A2"}}],
        },
        {
            "publication_year": 2024,
            "title": "Compartmental SEIR model with Caputo fractional derivative",
            "doi": "https://doi.org/10.1000/math1",
            "abstract_inverted_index": {"Compartmental": [0], "SEIR": [1], "differential": [2], "equation": [3]},
            "authorships": [
                {"author": {"display_name": "Prof. Declining PI", "id": "https://openalex.org/A0"}},
                {"author": {"display_name": "Existing CRM Prof", "id": "https://openalex.org/A3"}},
                {"author": {"display_name": "Dr. Elena Pivot", "id": "https://openalex.org/A10", "orcid": "https://orcid.org/0000-0001-2345-6789"}, "institutions": [{"display_name": "University of Waterloo", "country_code": "CA"}]},
                {"author": {"display_name": "Dr. Marco Single", "id": "https://openalex.org/A11"}, "institutions": [{"display_name": "ETH Zurich", "country_code": "CH"}]},
            ],
        },
        {
            "publication_year": 2025,
            "title": "Parameter estimation and identifiability in vector-borne epidemic ODEs",
            "doi": "https://doi.org/10.1000/math2",
            "abstract_inverted_index": {"Parameter": [0], "estimation": [1], "identifiability": [2], "ODEs": [3]},
            "authorships": [
                {"author": {"display_name": "D. PI", "id": "https://openalex.org/A0"}},
                {"author": {"display_name": "Dr. Elena Pivot", "id": "https://openalex.org/A10"}, "institutions": [{"display_name": "University of Waterloo", "country_code": "CA"}]},
            ],
        },
    ]

    py_pivots = ScoutV3Guarded._extract_coauthor_pivots_from_works(
        works,
        declining_pi_name="Declining PI",
        existing_names={"Existing CRM Prof"},
        max_pivots=5,
    )
    py_names = [p["name"] for p in py_pivots]
    assert py_names == ["Dr. Elena Pivot", "Dr. Marco Single"], f"Unexpected Python pivots: {py_pivots}"
    assert py_pivots[0]["shared_papers_count"] == 2 and py_pivots[0]["latest_year"] == 2025

    code_gs_path = os.path.join(REPO_ROOT, "Code.gs")
    code_text = open(code_gs_path, "r", encoding="utf-8").read()
    html_text = open(os.path.join(REPO_ROOT, "docs", "index.html"), "r", encoding="utf-8").read()

    for act in ("find_coauthor_pivots", "add_coauthor_pivot_lead", "build_interview_dossier", "mock_interview_turn"):
        assert act in code_text and act in html_text, f"Missing action {act}"

    node_bin = shutil.which("node")
    if not node_bin:
        return False, "Node.js is required for P3-1 offline tests"

    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html_text, re.S | re.I)
    for idx, s in enumerate(scripts):
        if not s.strip():
            continue
        chk = subprocess.run([node_bin, "--check"], input=s, capture_output=True, text=True, encoding="utf-8")
        if chk.returncode != 0:
            return False, f"docs/index.html script[{idx}] failed node --check: {chk.stderr.strip()}"

    works_json = json.dumps(works)
    eval_script = (
        "const fs = require('fs'); const vm = require('vm'); const assert = require('assert');"
        "const code = fs.readFileSync(process.argv[1], 'utf8');"
        "const sandbox = { PropertiesService: { getScriptProperties: () => ({ getProperty: () => '' }) } };"
        "vm.runInNewContext(code, sandbox);"
        "assert.strictEqual(sandbox.reconstructOpenAlexAbstract({ Compartmental: [0], SEIR: [1], model: [2] }), 'Compartmental SEIR model');"
        "assert.strictEqual(sandbox.reconstructOpenAlexAbstract(null), '');"
        f"const works = {works_json};"
        "const existing = new Set(['Existing CRM Prof']);"
        "const jsPivots = sandbox.extractCoauthorPivotsFromWorks(works, 'Declining PI', existing, 5);"
        "assert.strictEqual(jsPivots.length, 2);"
        "assert.strictEqual(jsPivots[0].name, 'Dr. Elena Pivot');"
        "assert.strictEqual(jsPivots[0].shared_papers_count, 2);"
        "assert(jsPivots[0].profile_url.includes('0000-0001-2345-6789'));"
        "const ref = sandbox.buildPoliteReferralReply('Prof. Alice Smith', 'Oxford | Math');"
        "assert(ref.subject && ref.body.includes('Dear Professor Smith') && ref.body.includes('Fall 2027') && !/endorse/i.test(ref.body));"
        "console.log('P3-1 Node checks OK');"
    )
    res = subprocess.run([node_bin, "-e", eval_script, code_gs_path], capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        return False, f"Code.gs P3-1 checks failed: {res.stderr.strip()}"

    return True, "Co-author pivot filtering/ranking, polite referral generator, OpenAlex reconstructor, and Interview Sim parity passed."


def check_p3_2_repro_and_funding_map() -> Tuple[bool, str]:
    """Verify Task P3-2: repro scaffold, curated 12-country funding KB, offline SVG map, Wilson CI & SW cache."""
    assets_kb_path = os.path.join(REPO_ROOT, "assets", "country_funding_rules.json")
    docs_kb_path = os.path.join(REPO_ROOT, "docs", "country_funding_rules.json")
    for p in (assets_kb_path, docs_kb_path):
        if not os.path.exists(p):
            return False, f"Missing curated funding KB: {p}"

    assets_raw = open(assets_kb_path, "r", encoding="utf-8").read()
    docs_raw = open(docs_kb_path, "r", encoding="utf-8").read()
    if assets_raw != docs_raw:
        return False, "assets/country_funding_rules.json and docs/country_funding_rules.json are not byte-for-byte identical"

    kb = json.loads(assets_raw)
    if not kb.get("schema_version") or not re.match(r"^\d{4}-\d{2}-\d{2}$", str(kb.get("last_audited", ""))):
        return False, "Funding KB missing schema_version or ISO last_audited"
    if not kb.get("disclaimer"):
        return False, "Funding KB missing disclaimer"

    countries = kb.get("countries", [])
    expected_12 = {"US", "CA", "GB", "DE", "NL", "CH", "FR", "SE", "AU", "JP", "SG", "HU"}
    found_iso2 = {c.get("iso2") for c in countries}
    if found_iso2 != expected_12:
        return False, f"Funding KB countries mismatch: expected {sorted(expected_12)}, got {sorted(found_iso2)}"

    for c in countries:
        for req_key in ("iso2", "name", "region", "funding_model", "english_test_policy", "fee_waiver_policy", "programs"):
            if not c.get(req_key):
                return False, f"Country {c.get('iso2')} missing {req_key}"
        if not isinstance(c["programs"], list) or len(c["programs"]) < 1:
            return False, f"Country {c['iso2']} must define at least 1 verified program"
        for prog in c["programs"]:
            if not str(prog.get("source_url", "")).startswith("https://"):
                return False, f"Program '{prog.get('name')}' in {c['iso2']} missing https:// source_url"
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(prog.get("last_verified_date", ""))):
                return False, f"Program '{prog.get('name')}' in {c['iso2']} missing ISO last_verified_date"

    # Repro scaffold checks
    import build_repro_scaffold as repro

    eq_text = (
        "Here is the system:\n"
        "\\begin{equation}\n"
        "\\frac{dS}{dt} = -\\beta S I / N\n"
        "\\end{equation}\n"
        "dI/dt = beta * S * I / N - gamma * I\n"
        "$$R_0 = \\frac{\\beta}{\\gamma}$$\n"
    )
    eqs = repro.extract_equation_blocks(eq_text)
    if len(eqs) != 3:
        return False, f"Expected 3 extracted equation blocks, got {len(eqs)}: {eqs}"
    if repro.extract_equation_blocks("No equations here, only prose discussion of dengue fever.") != []:
        return False, "extract_equation_blocks should return [] when no explicit equations exist"

    nb_empty = repro.build_notebook_json({"pi": "Dr. Test", "doi": "10.1000/xyz", "oa_url": "https://example.org/oa"}, [])
    if nb_empty.get("nbformat") != 4 or nb_empty.get("nbformat_minor") != 5 or len(nb_empty.get("cells", [])) != 5:
        return False, "Generated notebook must be nbformat=4, nbformat_minor=5 with 5 cells"
    c1 = "".join(nb_empty["cells"][0]["source"])
    all_nb_text = "\n".join("".join(c["source"]) for c in nb_empty["cells"])
    if "VERIFY FROM FULL TEXT" not in c1:
        return False, "Empty equation notebook must prominently show VERIFY FROM FULL TEXT warning"
    for req_flag in ("SEED = 42", "ENABLE_CAPUTO_EXTENSION = False", "ENABLE_PINN_CHECK = False"):
        if req_flag not in all_nb_text:
            return False, f"Notebook missing required reproducibility guard: {req_flag}"

    nb_with_eq = repro.build_notebook_json({"pi": "Dr. Test", "doi": "10.1000/xyz"}, eqs)
    if "VERIFY FROM FULL TEXT" in "".join(nb_with_eq["cells"][0]["source"]):
        return False, "Notebook with extracted equations should show extracted equations instead of missing-equation warning"

    # PWA map, Wilson CI, ISO2 inference, zero external map CDNs, and SW precache
    html_text = open(os.path.join(REPO_ROOT, "docs", "index.html"), "r", encoding="utf-8").read()
    sw_text = open(os.path.join(REPO_ROOT, "docs", "sw.js"), "r", encoding="utf-8").read()

    if "./country_funding_rules.json" not in sw_text:
        return False, "docs/sw.js must precache ./country_funding_rules.json"

    for marker in ('id="viewCountryMap"', 'id="worldChoroplethSvg"', "wilsonInterval", "inferCountryISO2", "./country_funding_rules.json"):
        if marker not in html_text:
            return False, f"docs/index.html missing P3-2 marker: {marker}"

    required_svg_iso2 = {
        "US", "CA", "GB", "DE", "NL", "CH", "FR", "SE", "IT", "ES",
        "AT", "BE", "NO", "DK", "HU", "AU", "JP", "SG", "CN", "IN", "BD",
    }
    svg_iso2_found = set(re.findall(r'data-iso2="([A-Z]{2})"', html_text))
    missing_svg = required_svg_iso2 - svg_iso2_found
    if missing_svg:
        return False, f"Inline SVG map missing data-iso2 paths: {sorted(missing_svg)}"

    lower_html = html_text.lower()
    for banned_cdn in ("world-atlas", "topojson", "d3js.org", "amcharts", "leaflet", "datamaps", "highcharts"):
        if banned_cdn in lower_html:
            return False, f"External map CDN reference prohibited by offline SVG policy: {banned_cdn}"

    node_bin = shutil.which("node")
    if not node_bin:
        return False, "Node.js is required for P3-2 offline JS checks"

    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html_text, re.S | re.I)
    for idx, s in enumerate(scripts):
        if not s.strip():
            continue
        chk = subprocess.run([node_bin, "--check"], input=s, capture_output=True, text=True, encoding="utf-8")
        if chk.returncode != 0:
            return False, f"docs/index.html script[{idx}] failed node --check: {chk.stderr.strip()}"

    main_script = scripts[-1]
    fn_extract = re.search(r"function extractCountry\(inst, email\).*?\n    \}", main_script, re.S)
    fn_iso_meta = re.search(r"const ISO2_META = \{.*?\n    \};", main_script, re.S)
    fn_infer = re.search(r"function inferCountryISO2\(inst, email, explicitCountry\).*?\n    \}", main_script, re.S)
    fn_wilson = re.search(r"function wilsonInterval\(k, n, z = 1\.96\).*?\n    \}", main_script, re.S)
    if not all([fn_extract, fn_iso_meta, fn_infer, fn_wilson]):
        return False, "Could not locate country/Wilson helper functions in docs/index.html"

    helper_js = "\n".join([fn_extract.group(0), fn_iso_meta.group(0).replace("const ISO2_META", "var ISO2_META"), fn_infer.group(0), fn_wilson.group(0)])
    eval_js = (
        "const vm = require('vm'); const assert = require('assert');"
        "const sandbox = {};"
        "vm.runInNewContext(process.argv[1], sandbox);"
        "const low = sandbox.wilsonInterval(2, 9);"
        "assert.strictEqual(low.suppressed, true);"
        "assert.strictEqual(low.rate, null);"
        "assert(low.label.includes('n < 10'));"
        "const ok = sandbox.wilsonInterval(5, 20);"
        "assert.strictEqual(ok.suppressed, false);"
        "assert(Math.abs(ok.rate - 0.25) < 1e-9);"
        "assert(ok.lower > 0.08 && ok.lower < ok.rate && ok.upper > ok.rate && ok.upper < 0.55);"
        "assert(ok.label.includes('25.0%') && ok.label.includes('Wilson CI'));"
        "assert.strictEqual(sandbox.inferCountryISO2('University of Oxford', 'pi@maths.ox.ac.uk', ''), 'GB');"
        "assert.strictEqual(sandbox.inferCountryISO2('University of Szeged', 'pi@szeged.hu', ''), 'HU');"
        "assert.strictEqual(sandbox.inferCountryISO2('ETH Zurich', 'pi@ethz.ch', ''), 'CH');"
        "assert.strictEqual(sandbox.inferCountryISO2('Stanford University', 'pi@stanford.edu', ''), 'US');"
        "assert.strictEqual(sandbox.inferCountryISO2('National University of Singapore', 'pi@nus.edu.sg', ''), 'SG');"
        "assert.strictEqual(sandbox.inferCountryISO2('University of Rajshahi', 'pi@ru.ac.bd', ''), 'BD');"
        "assert.strictEqual(sandbox.inferCountryISO2('Unknown Institute', 'pi@unknown.invalid', ''), 'OTHER');"
        "console.log('P3-2 Node checks OK');"
    )
    res = subprocess.run([node_bin, "-e", eval_js, helper_js], capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        return False, f"docs/index.html P3-2 Node checks failed: {res.stderr.strip()}"

    return True, "Open-access repro scaffold, 12-country curated KB parity, inline SVG choropleth, Wilson CI suppression, and SW precache passed."


def check_p3_3_share_target_and_networking() -> Tuple[bool, str]:
    """Verify Task P3-3: Android Share Target manifest/SW/parser, 60-90d networking cooldowns, and nagger tag guard."""
    manifest_path = os.path.join(REPO_ROOT, "docs", "manifest.json")
    sw_path = os.path.join(REPO_ROOT, "docs", "sw.js")
    html_path = os.path.join(REPO_ROOT, "docs", "index.html")

    manifest = json.loads(open(manifest_path, "r", encoding="utf-8").read())
    st = manifest.get("share_target") or {}
    params = st.get("params") or {}
    if st.get("method") != "GET" or not all(k in params for k in ("title", "text", "url")):
        return False, "docs/manifest.json missing GET share_target with title, text, and url params"

    sw_text = open(sw_path, "r", encoding="utf-8").read()
    if "phd-command-v3-cache-v29" not in sw_text or "ignoreSearch: true" not in sw_text:
        return False, "docs/sw.js must bump cache to phd-command-v3-cache-v29 and use ignoreSearch: true"

    html_text = open(html_path, "r", encoding="utf-8").read()
    for marker in ('id="navNetwork"', 'id="viewNetwork"', "parseSharedTargetParams", "computeNetworkingStatus", "buildNetworkingCheckInDraft"):
        if marker not in html_text:
            return False, f"docs/index.html missing P3-3 marker: {marker}"

    node_bin = shutil.which("node")
    if not node_bin:
        return False, "Node.js is required for P3-3 offline JS checks"

    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html_text, re.S | re.I)
    for idx, s in enumerate(scripts):
        if not s.strip():
            continue
        chk = subprocess.run([node_bin, "--check"], input=s, capture_output=True, text=True, encoding="utf-8")
        if chk.returncode != 0:
            return False, f"docs/index.html script[{idx}] failed node --check: {chk.stderr.strip()}"

    main_script = scripts[-1]
    fn_share = re.search(r"function parseSharedTargetParams\(searchStr\).*?\n    \}", main_script, re.S)
    fn_goal = re.search(r"function extractRelationshipGoal\(notes, localOverride\).*?\n    \}", main_script, re.S)
    fn_ymd = re.search(r"function _parseYmdUtcMs\(dateVal\).*?\n    \}", main_script, re.S)
    fn_net_status = re.search(r"function computeNetworkingStatus\(lead, todayDate\).*?\n    \}", main_script, re.S)
    fn_draft = re.search(r"function buildNetworkingCheckInDraft\(lead, goal, wasDeclined\).*?\n    \}", main_script, re.S)
    if not all([fn_share, fn_goal, fn_ymd, fn_net_status, fn_draft]):
        return False, "Could not locate P3-3 Share Target / Networking helper functions in docs/index.html"

    helper_js = "\n".join([
        fn_share.group(0),
        fn_goal.group(0),
        fn_ymd.group(0),
        fn_net_status.group(0),
        fn_draft.group(0),
    ])
    eval_js = (
        "const vm = require('vm'); const assert = require('assert');"
        "const sandbox = { URLSearchParams, Date };"
        "vm.runInNewContext(process.argv[1], sandbox);"
        "const sh = sandbox.parseSharedTargetParams('?shared_title=Prof+Smith&shared_text=Check+https%3A%2F%2Fexample.edu&shared_url=https%3A%2F%2Fexample.edu');"
        "assert.strictEqual(sh.hasShare, true);"
        "assert.strictEqual((sh.combinedText.match(/https:\\/\\/example\\.edu/g) || []).length, 1);"
        "const bounced = sandbox.computeNetworkingStatus({ reply_status: 'Bounced', last_contact: '2026-01-01', raw_notes: '' }, '2026-12-18');"
        "assert.strictEqual(bounced.bucket, 'blocked'); assert.strictEqual(bounced.eligible, false);"
        "const optout = sandbox.computeNetworkingStatus({ reply_status: 'No Reply', last_contact: '2026-01-01', raw_notes: 'Please do not contact me again.' }, '2026-12-18');"
        "assert.strictEqual(optout.bucket, 'blocked'); assert.strictEqual(optout.eligible, false);"
        "const decl75 = sandbox.computeNetworkingStatus({ reply_status: 'Declined', last_contact: '2026-10-04', raw_notes: '[Goal: Collaborator]' }, '2026-12-18');"
        "assert.strictEqual(decl75.cooldownDays, 90); assert.strictEqual(decl75.daysSinceContact, 75); assert.strictEqual(decl75.bucket, 'cooling'); assert.strictEqual(decl75.daysRemaining, 15);"
        "const decl95 = sandbox.computeNetworkingStatus({ reply_status: 'Declined', last_contact: '2026-09-14', raw_notes: '[Goal: Collaborator]' }, '2026-12-18');"
        "assert.strictEqual(decl95.cooldownDays, 90); assert.strictEqual(decl95.daysSinceContact, 95); assert.strictEqual(decl95.bucket, 'ready'); assert.strictEqual(decl95.daysRemaining, 0);"
        "const men40 = sandbox.computeNetworkingStatus({ reply_status: 'Positive', last_contact: '2026-11-08', raw_notes: '[Goal: Mentor]' }, '2026-12-18');"
        "assert.strictEqual(men40.cooldownDays, 60); assert.strictEqual(men40.daysSinceContact, 40); assert.strictEqual(men40.bucket, 'cooling'); assert.strictEqual(men40.daysRemaining, 20);"
        "const men65 = sandbox.computeNetworkingStatus({ reply_status: 'Positive', last_contact: '2026-10-14', raw_notes: '[Goal: Mentor]' }, '2026-12-18');"
        "assert.strictEqual(men65.cooldownDays, 60); assert.strictEqual(men65.daysSinceContact, 65); assert.strictEqual(men65.bucket, 'ready'); assert.strictEqual(men65.daysRemaining, 0);"
        "const dr = sandbox.buildNetworkingCheckInDraft({ prof: 'Dr. Jane Doe', inst: 'Oxford' }, 'Collaborator', true);"
        "const fullDraft = (dr.subject + ' ' + dr.body).toLowerCase();"
        "assert(!/apply for a phd|phd opening|funding available|phd position|admission/.test(fullDraft), 'Declined collaborator draft must not ask for PhD/funding');"
        "console.log('P3-3 Node checks OK');"
    )
    res = subprocess.run([node_bin, "-e", eval_js, helper_js], capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        return False, f"docs/index.html P3-3 Node checks failed: {res.stderr.strip()}"

    from nagger_v3 import NaggerV3Guarded

    if NaggerV3Guarded._extract_inbound_reply_text("[Goal: Collaborator] [Reengage: 2027-03-15]") != "":
        return False, "NaggerV3Guarded._extract_inbound_reply_text did not strip networking tags cleanly"

    return True, "Android Share Target manifest/SW/parser, 60-90d cooldowns, decline-safe check-in draft, and nagger tag guard passed."


def check_dynamic_gemini_and_manual_ingest() -> Tuple[bool, str]:
    """Verify Hotfix: zero hardcoded Gemini model IDs, dynamic algorithmic ranking in Python & Node, 12k Manual_Ingest, and dynamic test_pipeline Check 2."""
    code_gs_path = os.path.join(REPO_ROOT, "Code.gs")
    core_path = os.path.join(REPO_ROOT, "src", "cloud_shared_core.py")
    pipe_path = os.path.join(REPO_ROOT, "src", "test_pipeline.py")

    code_text = open(code_gs_path, "r", encoding="utf-8").read()
    core_text = open(core_path, "r", encoding="utf-8").read()
    pipe_text = open(pipe_path, "r", encoding="utf-8").read()

    # 1. Assert ZERO hardcoded gemini model IDs in Code.gs and src/cloud_shared_core.py
    hardcoded_re = re.compile(r'["\'](?:models/)?gemini-(?:\d+(?:\.\d+)?|pro|flash|ultra)[^"\']*["\']', re.I)
    bad_gs = [m for m in hardcoded_re.findall(code_text) if m not in ('"models/gemini-"', "'models/gemini-'")]
    bad_core = [m for m in hardcoded_re.findall(core_text) if m not in ('"models/gemini-"', "'models/gemini-'")]
    if bad_gs:
        return False, f"Hardcoded Gemini model IDs still present in Code.gs: {bad_gs}"
    if bad_core:
        return False, f"Hardcoded Gemini model IDs still present in cloud_shared_core.py: {bad_core}"

    # 2. Verify caching & cooldown markers + 12k Manual_Ingest routing in Code.gs
    for marker in (
        "discoverBestGeminiModels",
        "rankDiscoveredGeminiModels_",
        "GEMINI_DISCOVERED_MODELS",
        "GEMINI_LAST_WORKING_MODEL",
        "GEMINI_COOLDOWN_MODELS",
        "12000",
        "processManualIngestRow_",
        "process_pending_manual_ingest",
    ):
        if marker not in code_text:
            return False, f"Code.gs missing required Hotfix marker: {marker}"

    # Verify dynamic test_pipeline Check 2 has no static == 150 assertion
    if "== 150" in pipe_text:
        return False, "src/test_pipeline.py still contains hardcoded '== 150' assertion"

    # 3. Python algorithmic ranking & filtering test (mock /v1beta/models payload)
    from cloud_shared_core import rank_discovered_gemini_models

    mock_models = [
        {"name": "models/gemini-2.5-flash-tts", "supportedGenerationMethods": ["generateContent"], "description": "Text to speech", "outputTokenLimit": 8192, "inputTokenLimit": 32000},
        {"name": "models/gemini-2.5-flash-image", "supportedGenerationMethods": ["generateContent"], "description": "Image generation model", "outputTokenLimit": 8192, "inputTokenLimit": 32000},
        {"name": "models/gemini-2.0-live", "supportedGenerationMethods": ["bidiGenerateContent", "generateContent"], "description": "Realtime Live API", "outputTokenLimit": 8192, "inputTokenLimit": 32000},
        {"name": "models/embedding-001", "supportedGenerationMethods": ["embedContent"], "description": "Embedding", "outputTokenLimit": 0, "inputTokenLimit": 2048},
        {"name": "models/gemini-1.5-pro", "supportedGenerationMethods": ["generateContent"], "description": "Deprecated model", "outputTokenLimit": 8192, "inputTokenLimit": 1000000},
        {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"], "description": "Stable fast general model", "outputTokenLimit": 8192, "inputTokenLimit": 1000000},
        {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"], "description": "General reasoning model", "outputTokenLimit": 8192, "inputTokenLimit": 1000000},
        {"name": "models/gemini-3.0-flash-preview", "supportedGenerationMethods": ["generateContent"], "description": "Preview fast model", "outputTokenLimit": 8192, "inputTokenLimit": 1000000},
        {"name": "models/gemini-3.0-flash", "supportedGenerationMethods": ["generateContent"], "description": "Newest stable fast model", "outputTokenLimit": 8192, "inputTokenLimit": 1000000},
        {"name": "models/gemini-3.0-flash-lite", "supportedGenerationMethods": ["generateContent"], "description": "Newest lite model", "outputTokenLimit": 16384, "inputTokenLimit": 1000000},
    ]
    py_ranked = rank_discovered_gemini_models(mock_models)
    expected_top = [
        "models/gemini-3.0-flash",
        "models/gemini-3.0-flash-lite",
        "models/gemini-3.0-flash-preview",
        "models/gemini-2.5-flash",
        "models/gemini-2.5-pro",
    ]
    if py_ranked != expected_top:
        return False, f"Python rank_discovered_gemini_models mismatch: expected {expected_top}, got {py_ranked}"

    # 4. Node ranking/filtering parity test on Code.gs rankDiscoveredGeminiModels_
    node_bin = shutil.which("node")
    if not node_bin:
        return False, "Node.js is required for Hotfix ranking parity check"

    eval_script = (
        "const fs = require('fs'); const vm = require('vm'); const assert = require('assert');"
        "const code = fs.readFileSync(process.argv[1], 'utf8');"
        "const sandbox = { PropertiesService: { getScriptProperties: () => ({ getProperty: () => '' }) } };"
        "vm.runInNewContext(code, sandbox);"
        f"const mockModels = {json.dumps(mock_models)};"
        "const ranked = sandbox.rankDiscoveredGeminiModels_(mockModels);"
        f"assert.strictEqual(JSON.stringify(ranked), JSON.stringify({json.dumps(expected_top)}));"
        "console.log('Hotfix Node ranking parity OK');"
    )
    res = subprocess.run([node_bin, "-e", eval_script, code_gs_path], capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        return False, f"Code.gs Hotfix ranking parity failed: {res.stderr.strip()}"

    return True, "Zero hardcoded Gemini IDs, algorithmic Python/JS discovery ranking, CacheService cooldowns, 12k Manual_Ingest, and dynamic pipeline parity passed."


def run_all_contracts() -> bool:
    print("=" * 68)
    print("  PhD Pipeline v3.8 - Offline Contract & Schema Parity Suite (14 Checks)")
    print("=" * 68)

    checks = [
        ("1. Schema Integrity (src/schema.json)", check_schema_integrity),
        ("2. HeaderMap Alias & Reorder Resolution", check_headermap_resolution),
        ("3. Python Width & Schema Parity", check_python_width_and_schema_parity),
        ("4. Code.gs Syntax & Schema Parity", check_code_gs_syntax_and_schema_parity),
        ("5. Frontend/Python -> Code.gs Action Contract", check_action_contracts),
        ("6. Runs_Ledger Telemetry Width & Failure Alert", check_runs_ledger_telemetry),
        ("7. GmailSync.gs Isolation & Schema Parity", check_gmail_sync_isolation),
        ("8. Proposal Bank, Claims Ledger & Pooled Bandit", check_proposal_bank_and_drafter),
        ("9. Grant Signals, Morning Brief & Reputation Guard", check_p2_2_grants_brief_and_reputation),
        ("10. Level 0-2 Agentic Guardrails & PR Isolation", check_p2_3_agentic_guardrails),
        ("11. Co-Author Pivots & Interview Defense Sim", check_p3_1_pivots_and_interview_sim),
        ("12. Repro Scaffold, 12-Country KB & Offline SVG Map", check_p3_2_repro_and_funding_map),
        ("13. Android Share Target & 60-90d Networking", check_p3_3_share_target_and_networking),
        ("14. Dynamic Gemini Discovery, 12k Ingest & Parity", check_dynamic_gemini_and_manual_ingest),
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
    print("  CONTRACT SUITE SUMMARY: " + ("14/14 PASSED" if all_ok else "FAILED"))
    print("=" * 68)
    return all_ok


if __name__ == "__main__":
    sys.exit(0 if run_all_contracts() else 1)
