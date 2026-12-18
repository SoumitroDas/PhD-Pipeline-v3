"""
PhD Outreach Pipeline v3.1 Guarded - Shared Core Engine & Configuration
Target: Soumitro Kumar Das (Shuvro)
Architecture: Strict Two-Stage Verification Firewall (Zero unvetted drafts)
"""

import os
import re
import json
import time
import base64
import datetime
import urllib.parse
from typing import List, Dict, Any, Optional, Tuple

import requests

try:
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
except ImportError:
    Credentials = None

# Unified Status Constants
ST_PENDING = "PENDING_APPROVAL"
ST_APPROVED = "APPROVED"
ST_REJECTED = "REJECTED"
ST_DRAFTED = "PROCESSED_DRAFT_READY"

SPREADSHEET_ID = os.getenv("PHD_SHEET_ID", "18ww6rPcncVtwDNnHLborAwraY0PNqQr0wsY16gr9M1E")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GOOGLE_CSE_API_KEY = os.getenv("GOOGLE_CSE_API_KEY", "")
GOOGLE_CSE_CX = os.getenv("GOOGLE_CSE_CX", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
CV_PATH = os.getenv("CV_PATH", "assets/Soumitro_Kumar_Das_CV.md")

BANNED_PHRASES = [
    "I hope this email finds you well",
    "I am writing to express my keen interest",
    "enthusiastic interest",
    "delve",
    "tapestry",
    "testament",
    "beacon",
    "I would be deeply honored to join your prestigious laboratory",
    "structural bottleneck",
    "this specific limitation draws me directly to your work"
]

HARD_REJECT_KEYWORDS = [
    "self-funding", "self-funded", "self fund", "external scholarship required",
    "tuition fees apply", "home students only", "uk/eu only", "home/eu only",
    "domestic students only", "uk nationals only", "us citizens only", "permanent residents only"
]

_INVIS = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000E0000-\U000E007F]")
_CTRL  = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def load_candidate_cv_ground_truth(cv_path: Optional[str] = None) -> str:
    """
    Dynamically loads the candidate's CV (Soumitro_Kumar_Das_CV.md) as the absolute Single Source of Truth.
    Eliminates hardcoded python dictionaries and separate user profile files.
    """
    path = cv_path or CV_PATH
    candidates = [
        path,
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), path),
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "Soumitro_Kumar_Das_CV.md"),
        os.path.join(os.getcwd(), path),
        os.path.join(os.getcwd(), "assets", "Soumitro_Kumar_Das_CV.md")
    ]
    for p in candidates:
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                return f.read().strip()

    raise FileNotFoundError(f"Candidate CV ground truth file not found at: {path}")


def sanitize_input(text: Any, max_len: int = 1500, keep_newlines: bool = False) -> str:
    """
    Sanitizes external strings to prevent prompt injection and encoding crashes.
    Strips invisible unicode prompt injection characters and control characters, preserving newlines when requested.
    """
    if text is None:
        return ""
    s = _CTRL.sub("", _INVIS.sub("", str(text).replace("\r\n", "\n").replace("\r", "\n")))
    s = s.replace("\n", "\n" if keep_newlines else " ").replace("\t", " ")
    s = re.sub(r" {2,}", " ", s)
    if keep_newlines:
        s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()[:max_len]


def sanitize_for_sheet(val: Any) -> Any:
    """
    Sanitizes values for Google Sheets.
    With RAW valueInputOption, formula injection is neutralized without prepending an apostrophe.
    """
    if val is None:
        return ""
    if not isinstance(val, str):
        return val
    return val.strip()


class CloudNotifier:
    """Mobile push notifications via Telegram for laptop-off awareness."""

    @staticmethod
    def notify(message: str) -> None:
        sanitized_msg = sanitize_input(message, max_len=3000, keep_newlines=True)
        print(f"\n[NOTIFICATION] {sanitized_msg}\n")
        if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
            return
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "parse_mode": "Markdown",
            "disable_web_page_preview": True
        }
        try:
            resp = requests.post(url, json=payload, timeout=10)
            if resp.status_code == 400:
                payload.pop("parse_mode", None)
                requests.post(url, json=payload, timeout=10)
        except Exception:
            print("[WARN] Telegram notification failed.")


_GEMINI_CACHE_TTL_SEC = 21600
_GEMINI_COOLDOWN_TTL_SEC = 900
_CACHED_DISCOVERED_MODELS: List[str] = []
_CACHED_DISCOVERED_TS: float = 0.0
_CACHED_WORKING_MODEL: Optional[str] = None
_CACHED_WORKING_TS: float = 0.0
_COOLDOWN_MODELS: Dict[str, float] = {}

_GEMINI_EXCLUDE_RE = re.compile(
    r"image|tts|live|audio|video|transcribe|embedding|imagen|veo|lyria|nano-banana|omni|robotics|deep-research|aqa|vision|antigravity|computer-use|deprecated",
    re.I,
)


def get_last_working_model() -> str:
    """Returns the last working Gemini model discovered in this process, or 'none'."""
    return _CACHED_WORKING_MODEL or "none"


def rank_discovered_gemini_models(raw_models: List[Dict[str, Any]]) -> List[str]:
    """Filters and ranks raw /v1beta/models metadata purely algorithmically."""
    usable: List[Tuple[Tuple[float, int, int, int, int], str]] = []
    seen = set()
    for m in raw_models or []:
        if not isinstance(m, dict):
            continue
        name = str(m.get("name") or "").strip()
        methods = m.get("supportedGenerationMethods") or []
        if "generateContent" not in methods or not name.startswith("models/gemini-"):
            continue
        meta_blob = f"{name} {m.get('displayName', '')} {m.get('description', '')}".lower()
        if _GEMINI_EXCLUDE_RE.search(meta_blob):
            continue
        if name in seen:
            continue
        seen.add(name)

        ver_m = re.search(r"gemini-(\d+(?:\.\d+)?)", name, re.I)
        ver = float(ver_m.group(1)) if ver_m else 0.0
        low_name = name.lower()
        stable_rank = 0 if re.search(r"(?:preview|exp|experimental)", low_name) else 1
        if "flash" in low_name and "lite" not in low_name:
            speed_rank = 3
        elif "lite" in low_name:
            speed_rank = 2
        elif "pro" in low_name or "ultra" in low_name:
            speed_rank = 0
        else:
            speed_rank = 1
        out_lim = int(m.get("outputTokenLimit") or 0)
        in_lim = int(m.get("inputTokenLimit") or 0)
        usable.append(((ver, stable_rank, speed_rank, out_lim, in_lim), name))

    usable.sort(key=lambda item: item[0], reverse=True)
    return [name for _, name in usable]


def get_ranked_gemini_models(api_key: str) -> List[str]:
    """
    Dynamically auto-discovers and ranks active Gemini models from /v1beta/models
    with 6-hour in-process caching and 15-minute error-cooldown skipping.
    Zero hardcoded fallback model IDs are used.
    """
    global _CACHED_DISCOVERED_MODELS, _CACHED_DISCOVERED_TS, _COOLDOWN_MODELS, _CACHED_WORKING_MODEL
    if not api_key:
        return []

    now = time.monotonic()
    _COOLDOWN_MODELS = {k: exp for k, exp in _COOLDOWN_MODELS.items() if exp > now}

    if not _CACHED_DISCOVERED_MODELS or (now - _CACHED_DISCOVERED_TS) >= _GEMINI_CACHE_TTL_SEC:
        raw_models: List[Dict[str, Any]] = []
        page_token = ""
        try:
            for _ in range(5):
                url = f"https://generativelanguage.googleapis.com/v1beta/models?pageSize=100&key={api_key}"
                if page_token:
                    url += f"&pageToken={requests.utils.quote(page_token, safe='')}"
                resp = requests.get(url, timeout=10)
                if resp.status_code != 200:
                    break
                payload = resp.json()
                raw_models.extend(payload.get("models", []))
                page_token = str(payload.get("nextPageToken") or "").strip()
                if not page_token:
                    break
        except Exception:
            raw_models = []

        ranked = rank_discovered_gemini_models(raw_models)
        if ranked:
            _CACHED_DISCOVERED_MODELS = ranked
            _CACHED_DISCOVERED_TS = now

    ordered: List[str] = []
    if (
        _CACHED_WORKING_MODEL
        and (now - _CACHED_WORKING_TS) < _GEMINI_CACHE_TTL_SEC
        and _CACHED_WORKING_MODEL not in _COOLDOWN_MODELS
    ):
        ordered.append(_CACHED_WORKING_MODEL)

    for candidate in _CACHED_DISCOVERED_MODELS:
        if candidate not in _COOLDOWN_MODELS and candidate not in ordered:
            ordered.append(candidate)
    return ordered


def strip_json_fences(raw: str) -> str:
    """Removes leading/trailing markdown JSON code fences from LLM responses."""
    s = str(raw or "").strip()
    s = re.sub(r"^```(?:json)?\s*\n?", "", s, flags=re.I)
    s = re.sub(r"\n?```\s*$", "", s)
    return s.strip()


def generate_with_auto_fallback(
    prompt: str,
    system_instruction: str = "",
    temperature: float = 0.2,
    api_key: str = "",
    json_mode: bool = False,
    high_nuance: bool = False,
    max_output_tokens: int = 4096,
) -> str:
    """
    Self-healing waterfall that tries dynamically discovered Gemini models sequentially.
    Applies 15-minute cooldowns on 403/404/429/503 and raises RuntimeError when discovery
    returns 0 usable models or all candidates fail.
    """
    global _CACHED_WORKING_MODEL, _CACHED_WORKING_TS, _COOLDOWN_MODELS
    key = api_key or GEMINI_API_KEY or os.getenv("GEMINI_API_KEY", "")

    if not key:
        raise RuntimeError("GEMINI_API_KEY is not configured in the environment.")

    models = get_ranked_gemini_models(key)
    if not models:
        raise RuntimeError("Gemini model discovery failed or returned 0 usable non-cooled models.")

    generation_config: Dict[str, Any] = {
        "temperature": temperature,
        "maxOutputTokens": max_output_tokens,
    }
    if json_mode:
        generation_config["responseMimeType"] = "application/json"

    payload: Dict[str, Any] = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": generation_config,
    }
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    last_err = ""
    for model_name in models:
        m_path = model_name if model_name.startswith("models/") else f"models/{model_name}"
        url = f"https://generativelanguage.googleapis.com/v1beta/{m_path}:generateContent?key={key}"
        headers = {"Content-Type": "application/json"}
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=35)
            if resp.status_code == 200:
                data = resp.json()
                candidates = data.get("candidates", [])
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    # Strip thinking blocks (where part.get("thought") is True)
                    texts = [
                        p.get("text", "")
                        for p in parts
                        if not p.get("thought") and p.get("text")
                    ]
                    result = "\n".join(texts).strip()
                    if result:
                        _CACHED_WORKING_MODEL = model_name
                        _CACHED_WORKING_TS = time.monotonic()
                        return result
            if resp.status_code in (403, 404, 429, 503):
                _COOLDOWN_MODELS[model_name] = time.monotonic() + _GEMINI_COOLDOWN_TTL_SEC
                if _CACHED_WORKING_MODEL == model_name:
                    _CACHED_WORKING_MODEL = None
            last_err = f"HTTP {resp.status_code}: {resp.text[:200]}"
        except Exception as e:
            last_err = f"{type(e).__name__}: {str(e)}"

    raise RuntimeError(f"All discovered Gemini models failed: {last_err}")


class CloudModelRouter:
    """
    Cloud Model Router using Google AI Studio.
    Universal Dynamic Gemini Model Auto-Discovery & Self-Healing Waterfall.
    """

    def __init__(self, api_key: str = ""):
        self.api_key = api_key or GEMINI_API_KEY or os.getenv("GEMINI_API_KEY", "")

    def generate(
        self,
        prompt: str,
        system_instruction: str = "",
        json_mode: bool = False,
        high_nuance: bool = False,
    ) -> str:
        temp = 0.1 if json_mode else (0.3 if high_nuance else 0.2)
        return generate_with_auto_fallback(
            prompt=prompt,
            system_instruction=system_instruction,
            temperature=temp,
            api_key=self.api_key,
            json_mode=json_mode,
            high_nuance=high_nuance,
        )


def _find_env_val(key: str, default: str = "") -> str:
    """Finds an environment variable from os.environ or .env / .env.local files."""
    val = os.getenv(key, "")
    if val:
        return val
    candidates = [
        ".env",
        ".env.local",
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"),
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env.local"),
    ]
    for p in candidates:
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            k, v = line.split("=", 1)
                            if k.strip() == key:
                                return v.strip().strip("'\"")
            except Exception:
                pass
    return default


_CACHED_SCHEMA: Optional[Dict[str, Any]] = None


def load_schema() -> Dict[str, Any]:
    """Loads and caches the canonical 5-tab schema from src/schema.json."""
    global _CACHED_SCHEMA
    if _CACHED_SCHEMA is None:
        schema_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.json")
        with open(schema_path, "r", encoding="utf-8") as f:
            _CACHED_SCHEMA = json.load(f)
    return _CACHED_SCHEMA


def col_index_to_letter(idx: int) -> str:
    """Converts a 0-based column index to an A1-notation column letter (0 -> A, 15 -> P, 26 -> AA)."""
    if idx < 0:
        raise ValueError(f"Column index must be non-negative, got {idx}")
    chars: List[str] = []
    n = idx
    while True:
        n, rem = divmod(n, 26)
        chars.append(chr(ord("A") + rem))
        if n == 0:
            break
        n -= 1
    return "".join(reversed(chars))


class HeaderMap:
    """
    Header-name and alias resolver against src/schema.json with positional fallback.
    Prevents hardcoded column index drift when live sheet headers are reordered or aliased.
    """

    @staticmethod
    def _normalize_header(h: Any) -> str:
        return re.sub(r"\s+", " ", str(h or "").strip().lower())

    def __init__(self, tab_name: str, header_row: Optional[List[Any]] = None):
        schema = load_schema()
        tabs = schema.get("tabs", {})
        if tab_name not in tabs:
            raise KeyError(f"Unknown tab '{tab_name}' in schema.json")

        self.tab_name = tab_name
        self._columns = sorted(tabs[tab_name]["columns"], key=lambda c: c["index"])
        self._headers = [col["header"] for col in self._columns]

        alias_to_key: Dict[str, str] = {}
        for col in self._columns:
            key = col["key"]
            alias_to_key[self._normalize_header(col["header"])] = key
            for alias in col.get("aliases", []):
                alias_to_key[self._normalize_header(alias)] = key

        self._map: Dict[str, int] = {}
        if header_row:
            for pos, cell in enumerate(header_row):
                norm = self._normalize_header(cell)
                if norm in alias_to_key:
                    key = alias_to_key[norm]
                    if key not in self._map:
                        self._map[key] = pos

        for col in self._columns:
            if col["key"] not in self._map:
                self._map[col["key"]] = col["index"]

    def idx(self, key: str) -> int:
        if key not in self._map:
            raise KeyError(f"Unknown column key '{key}' for tab '{self.tab_name}'")
        return self._map[key]

    def col_num(self, key: str) -> int:
        return self.idx(key) + 1

    def col_letter(self, key: str) -> str:
        return col_index_to_letter(self.idx(key))

    def get(self, row: List[Any], key: str, default: str = "") -> str:
        i = self.idx(key)
        if row is None or i < 0 or i >= len(row):
            return default
        val = row[i]
        if val is None:
            return default
        s = str(val).strip()
        return s if s else default

    def width(self) -> int:
        return len(self._columns)

    def headers(self) -> List[str]:
        return list(self._headers)


class GoogleWorkspaceClient:
    """
    Manages spreadsheet tabs securely with least-privilege spreadsheets scope:
    - Tab 1: Scraped_Leads
    - Tab 2: Email_Drafts
    - Tab 3: Literature_Radar
    - Tab 4: Archive_History
    - Tab 5: Manual_Ingest
    Includes universal GAS Web App proxy fallback when OAuth tokens are absent.
    """

    SCOPES = [
        "https://www.googleapis.com/auth/spreadsheets"
    ]

    def __init__(self):
        self.gas_url = _find_env_val("PHD_GAS_URL", "")
        self.app_secret = _find_env_val("PHD_APP_SECRET", "phd_pipeline_secret_2026")
        self.creds = None
        self.sheets = None
        try:
            self.creds = self._load_credentials()
            if self.creds:
                self.sheets = build("sheets", "v4", credentials=self.creds)
        except Exception as e:
            if not self.gas_url:
                raise RuntimeError(f"Google Workspace OAuth failed ({e}) and no PHD_GAS_URL configured.")
            print(f"[INFO] Google Workspace OAuth unavailable ({e}). Falling back to GAS Web App proxy: {self.gas_url[:35]}...")
            self.sheets = None

    def _load_credentials(self):
        if Credentials is None:
            raise RuntimeError("google-api-python-client is not installed.")

        token_b64 = (os.getenv("GOOGLE_TOKEN_JSON_B64") or "").strip()
        token_path = os.getenv("GOOGLE_TOKEN_PATH", "token.json")

        creds = None
        if token_b64 and token_b64 != "null":
            try:
                token_info = json.loads(base64.b64decode(token_b64).decode("utf-8"))
                creds = Credentials.from_authorized_user_info(token_info, self.SCOPES)
            except Exception as e:
                print(f"[WARN] Failed to decode GOOGLE_TOKEN_JSON_B64 secret: {e}")
        elif os.path.exists(token_path):
            try:
                creds = Credentials.from_authorized_user_file(token_path, self.SCOPES)
            except Exception as e:
                print(f"[WARN] Failed to load credentials from {token_path}: {e}")

        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as e:
                print(f"[WARN] Failed to refresh Google OAuth token: {e}")
                creds = None

        if creds is None:
            raise RuntimeError("No valid Google OAuth token available in runtime environment.")
        return creds

    def _call_gas(self, op: str, **kwargs) -> Any:
        if not self.gas_url:
            raise RuntimeError("Cannot execute sheet op: both OAuth and PHD_GAS_URL are missing.")
        payload = {
            "action": "raw_sheet_op",
            "secret": self.app_secret,
            "op": op,
            **kwargs
        }
        resp = requests.post(self.gas_url, json=payload, headers={"Content-Type": "application/json"}, timeout=45)
        resp.raise_for_status()
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"GAS raw_sheet_op '{op}' failed: {data.get('error', 'Unknown error')}")
        return data.get("result")

    def ensure_three_tabs(self) -> None:
        """Guarantees all 8 schema.json tabs exist and non-destructively appends any missing trailing header columns."""
        schema = load_schema()
        tab_headers = {
            tab_name: [col["header"] for col in sorted(tab_cfg["columns"], key=lambda c: c["index"])]
            for tab_name, tab_cfg in schema.get("tabs", {}).items()
        }

        if self.sheets:
            meta = self.sheets.spreadsheets().get(spreadsheetId=SPREADSHEET_ID).execute()
            sheet_props = {
                s["properties"]["title"]: s["properties"]
                for s in meta.get("sheets", [])
            }
            requests_body = []
            for tab_name in tab_headers:
                if tab_name not in sheet_props:
                    requests_body.append({"addSheet": {"properties": {"title": tab_name}}})

            if requests_body:
                self.sheets.spreadsheets().batchUpdate(
                    spreadsheetId=SPREADSHEET_ID,
                    body={"requests": requests_body}
                ).execute()
                for tab_name, headers in tab_headers.items():
                    if tab_name not in sheet_props:
                        self.append_row(headers, tab_name=tab_name)

            # Non-destructive header alignment for pre-existing tabs
            expand_requests = []
            for tab_name, headers in tab_headers.items():
                if tab_name not in sheet_props:
                    continue
                props = sheet_props[tab_name]
                row1_res = self.sheets.spreadsheets().values().get(
                    spreadsheetId=SPREADSHEET_ID,
                    range=f"{tab_name}!1:1"
                ).execute()
                row1 = (row1_res.get("values") or [[]])[0]
                if len(row1) < len(headers):
                    cur_grid_cols = props.get("gridProperties", {}).get("columnCount", len(row1))
                    if cur_grid_cols < len(headers):
                        expand_requests.append({
                            "appendDimension": {
                                "sheetId": props["sheetId"],
                                "dimension": "COLUMNS",
                                "length": len(headers) - cur_grid_cols
                            }
                        })
                    if expand_requests:
                        self.sheets.spreadsheets().batchUpdate(
                            spreadsheetId=SPREADSHEET_ID,
                            body={"requests": expand_requests}
                        ).execute()
                        expand_requests = []
                    if len(row1) == 0:
                        self.append_row(headers, tab_name=tab_name)
                    else:
                        missing = headers[len(row1):]
                        start_col = col_index_to_letter(len(row1))
                        end_col = col_index_to_letter(len(headers) - 1)
                        self.update_cell_range(f"{start_col}1:{end_col}1", [missing], tab_name=tab_name)
        else:
            self._call_gas("ensure_tabs", tab_headers=tab_headers)

    def ensure_all_tabs(self) -> None:
        """Canonical alias for ensure_three_tabs() guaranteeing all 8 tabs."""
        self.ensure_three_tabs()

    def get_all_rows(self, tab_name: str, raw: bool = False) -> List[List[str]]:
        if self.sheets:
            kwargs: Dict[str, Any] = {
                "spreadsheetId": SPREADSHEET_ID,
                "range": f"{tab_name}!A1:Z2500"
            }
            if raw:
                kwargs["valueRenderOption"] = "UNFORMATTED_VALUE"
            res = self.sheets.spreadsheets().values().get(**kwargs).execute()
            return res.get("values", [])
        else:
            res = self._call_gas("get_all_rows", tab=tab_name, raw=raw)
            return res if isinstance(res, list) else []

    def append_row(self, values: List[Any], tab_name: str) -> None:
        safe_values = [sanitize_for_sheet(v) for v in values]
        if self.sheets:
            self.sheets.spreadsheets().values().append(
                spreadsheetId=SPREADSHEET_ID,
                range=f"{tab_name}!A1",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": [safe_values]}
            ).execute()
        else:
            self._call_gas("append_row", tab=tab_name, values=safe_values)

    def append_rows(self, rows: List[List[Any]], tab_name: str) -> None:
        safe_rows = [[sanitize_for_sheet(c) for c in r] for r in rows]
        if self.sheets:
            self.sheets.spreadsheets().values().append(
                spreadsheetId=SPREADSHEET_ID,
                range=f"{tab_name}!A1",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": safe_rows}
            ).execute()
        else:
            self._call_gas("append_rows", tab=tab_name, rows=safe_rows)

    def update_cell_range(self, cell_range: str, values: List[List[Any]], tab_name: str) -> None:
        safe_values = [[sanitize_for_sheet(c) for c in row] for row in values]
        if self.sheets:
            self.sheets.spreadsheets().values().update(
                spreadsheetId=SPREADSHEET_ID,
                range=f"{tab_name}!{cell_range}",
                valueInputOption="RAW",
                body={"values": safe_values}
            ).execute()
        else:
            self._call_gas("update_cell_range", tab=tab_name, range=cell_range, values=safe_values)

    def clear_tab(self, tab_name: str, keep_header: bool = True) -> None:
        """Clears rows from a tab, optionally preserving the header row (A1:Z1)."""
        if self.sheets:
            range_to_clear = f"{tab_name}!A2:Z2500" if keep_header else f"{tab_name}!A1:Z2500"
            self.sheets.spreadsheets().values().clear(
                spreadsheetId=SPREADSHEET_ID,
                range=range_to_clear
            ).execute()
        else:
            self._call_gas("clear_tab", tab=tab_name, keep_header=keep_header)

    def ensure_literature_tab(self) -> None:
        """Alias to ensure backward compatibility with literature radar."""
        self.ensure_three_tabs()


def log_daemon_run(
    ws: Any,
    daemon: str,
    status: str,
    scanned: int,
    deposited: int,
    duration_sec: float,
    model_used: str = "",
    error: str = "",
    trigger: str = "",
) -> None:
    """Appends a 9-column telemetry record to Tab 7 (Runs_Ledger) and alerts on failures."""
    if not ws:
        return
    resolved_trigger = trigger or ("github_actions" if os.getenv("GITHUB_ACTIONS") == "true" else "local")
    resolved_model = model_used or get_last_working_model()
    ts_utc = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    safe_error = sanitize_input(error, max_len=300)
    row = [
        ts_utc,
        str(daemon),
        resolved_trigger,
        str(status),
        int(scanned),
        int(deposited),
        resolved_model,
        round(float(duration_sec), 2),
        safe_error,
    ]
    try:
        ws.append_row(row, tab_name="Runs_Ledger")
    except Exception as log_err:
        print(f"[WARN] Runs_Ledger telemetry failed for {daemon}: {log_err}")

    if str(status).upper() == "FAILED":
        try:
            CloudNotifier.notify(
                f"🚨 *Daemon FAILED:* `{daemon}`\n"
                f"Trigger: `{resolved_trigger}` | Duration: `{round(float(duration_sec), 2)}s`\n"
                f"Error: {safe_error}"
            )
        except Exception:
            pass


class AcademicVerifier:
    """Zero-hallucination verification using OpenAlex REST API."""

    OPENALEX_BASE = "https://api.openalex.org"
    HEADERS = {"User-Agent": "PhDPipelineV31/3.1 (mailto:dassoumitrokumar@gmail.com)"}

    @classmethod
    def verify_pi_and_fetch_papers(cls, prof_name: str, institution: str = "") -> Dict[str, Any]:
        clean_name = sanitize_input(prof_name, max_len=100)
        clean_inst = sanitize_input(institution, max_len=100)
        search_q = f"{clean_name} {clean_inst}".strip()
        url = f"{cls.OPENALEX_BASE}/authors?search={urllib.parse.quote(search_q)}&per-page=3"
        try:
            resp = requests.get(url, headers=cls.HEADERS, timeout=15)
            resp.raise_for_status()
            results = resp.json().get("results", [])
            if not results:
                return {"verified": False, "recent_count": 0, "papers": [], "orcid": "", "profile_url": ""}

            author = results[0]
            author_id = author.get("id", "")
            orcid = (author.get("orcid") or "").replace("https://orcid.org/", "")

            counts_by_year = {c["year"]: c["works_count"] for c in author.get("counts_by_year", [])}
            recent_count = counts_by_year.get(2026, 0) + counts_by_year.get(2025, 0) + counts_by_year.get(2024, 0)

            works_url = (
                f"{cls.OPENALEX_BASE}/works?filter=author.id:{author_id},from_publication_date:2023-01-01"
                f"&sort=publication_date:desc&per-page=5"
            )
            w_resp = requests.get(works_url, headers=cls.HEADERS, timeout=15)
            w_resp.raise_for_status()
            works = w_resp.json().get("results", [])

            papers = []
            for w in works[:2]:
                title = sanitize_input(w.get("title", ""), max_len=250)
                doi = sanitize_input(w.get("doi", "") or w.get("id", ""), max_len=200)
                abstract = cls._reconstruct_abstract(w.get("abstract_inverted_index"))
                if title:
                    papers.append({"title": title, "doi": doi, "abstract": abstract})

            return {
                "verified": True,
                "orcid": orcid,
                "profile_url": author_id,
                "recent_count": recent_count,
                "papers": papers
            }
        except Exception:
            return {"verified": False, "recent_count": 0, "papers": [], "orcid": "", "profile_url": ""}

    @staticmethod
    def _reconstruct_abstract(inverted_index: Optional[Dict[str, List[int]]]) -> str:
        if not inverted_index:
            return ""
        word_positions = []
        for word, positions in inverted_index.items():
            for pos in positions:
                word_positions.append((pos, word))
        word_positions.sort(key=lambda x: x[0])
        return sanitize_input(" ".join(w for _, w in word_positions), max_len=1200)
