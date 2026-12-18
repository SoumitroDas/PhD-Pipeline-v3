/**
 * PhD Outreach Pipeline v3.8 - Isolated Gmail Sync Daemon (GmailSync.gs)
 * =====================================================================
 * PRIVACY & SECURITY BOUNDARY:
 * - Zero web endpoints (no HTTP GET/POST entrypoints).
 * - Strictly human-in-the-loop: creates Gmail drafts (GmailApp.createDraft)
 *   and reads threads ONLY. Never dispatches live mail automatically.
 *
 * 4-STEP SETUP INSTRUCTIONS:
 * 1. Create a NEW, separate, private Google Apps Script project at script.new
 *    (do NOT merge this file into your public Code.gs Web App project).
 * 2. Paste this entire GmailSync.gs file into Code.gs inside that private project.
 * 3. Open Project Settings -> Script Properties and configure:
 *      - SHEET_ID (Required): Your master Google Sheet ID.
 *      - USER_EMAIL (Optional): Your Gmail address (defaults to active user).
 *      - GMAIL_LABEL (Optional): Label for outreach threads (default: PhD-Outreach-2027).
 *      - CV_DRIVE_FILE_ID (Optional): Google Drive File ID of your CV PDF to attach.
 *      - TELEGRAM_BOT_TOKEN (Optional): Telegram bot token for alerts.
 *      - TELEGRAM_CHAT_ID (Optional): Telegram chat ID for alerts.
 * 4. Run installGmailSyncTrigger() once in the Apps Script editor and grant
 *    requested permissions (Spreadsheet, Gmail, Drive, UrlFetch).
 */

const GMAIL_SYNC_VERSION = "v3.8-p1-4";

const GMAIL_SYNC_TAB_HEADERS = {
  Email_Drafts: [
    "Date Drafted", "PI Name", "Email", "Subject Line", "Full Email Body",
    "Institution & Dept", "Dispatch Status", "PI Reply Status",
    "Reply Summary / Notes", "F1 Due", "F2 Due", "Application Deadline & Reqs",
    "Dept / Portal Link", "Direct Profile URL", "Last Contact Date", "Snooze Until Date",
    "Gmail Thread ID", "Follow-Ups Sent", "My Response Status", "Decline Reason"
  ],
  Runs_Ledger: [
    "Run Timestamp", "Daemon", "Trigger", "Status",
    "Items Scanned", "Items Deposited", "Model Used", "Duration (s)", "Last Log / Error"
  ],
  Audit_Log: [
    "Timestamp", "Actor", "Action", "Tab", "Row", "Before JSON", "After JSON"
  ]
};

const GMAIL_SYNC_ALIASES = {
  Email_Drafts: {
    "date drafted": "date_drafted",
    "pi name": "pi_name",
    "email": "email",
    "subject line": "subject",
    "full email body": "body",
    "institution & dept": "inst_dept",
    "pre-send checklist & cv advice": "inst_dept",
    "dispatch status": "dispatch_status",
    "dispatch status (draft / sent)": "dispatch_status",
    "pi reply status": "reply_status",
    "reply summary / notes": "notes",
    "f1 due": "f1_due",
    "f2 due": "f2_due",
    "application deadline & reqs": "deadline",
    "application deadline": "deadline",
    "dept / portal link": "portal_link",
    "portal link": "portal_link",
    "direct profile url": "profile_url",
    "profile url": "profile_url",
    "last contact date": "last_contact",
    "snooze until date": "snooze_until",
    "gmail thread id": "gmail_thread_id",
    "follow-ups sent": "followups_sent",
    "my response status": "my_response_status",
    "decline reason": "decline_reason"
  },
  Runs_Ledger: {
    "run timestamp": "run_timestamp",
    "daemon": "daemon",
    "trigger": "trigger",
    "status": "status",
    "items scanned": "items_scanned",
    "items deposited": "items_deposited",
    "model used": "model_used",
    "duration (s)": "duration_sec",
    "last log / error": "last_log_error"
  },
  Audit_Log: {
    "timestamp": "timestamp",
    "actor": "actor",
    "action": "action",
    "tab": "tab",
    "row": "row",
    "before json": "before_json",
    "after json": "after_json"
  }
};

const GMAIL_SYNC_DEFAULT_INDEX = {
  Email_Drafts: {
    date_drafted: 0, pi_name: 1, email: 2, subject: 3, body: 4,
    inst_dept: 5, dispatch_status: 6, reply_status: 7, notes: 8,
    f1_due: 9, f2_due: 10, deadline: 11, portal_link: 12, profile_url: 13,
    last_contact: 14, snooze_until: 15, gmail_thread_id: 16, followups_sent: 17,
    my_response_status: 18, decline_reason: 19
  },
  Runs_Ledger: {
    run_timestamp: 0, daemon: 1, trigger: 2, status: 3,
    items_scanned: 4, items_deposited: 5, model_used: 6,
    duration_sec: 7, last_log_error: 8
  },
  Audit_Log: {
    timestamp: 0, actor: 1, action: 2, tab: 3,
    row: 4, before_json: 5, after_json: 6
  }
};

/**
 * Resolves column indices by normalized header name/alias with positional fallback.
 */
function buildGmailColMap(headerRow, tabName) {
  const canonicalTab = /runs|ledger/i.test(String(tabName || "")) ? "Runs_Ledger"
    : (/audit/i.test(String(tabName || "")) ? "Audit_Log" : "Email_Drafts");
  const defaults = GMAIL_SYNC_DEFAULT_INDEX[canonicalTab] || {};
  const aliases = GMAIL_SYNC_ALIASES[canonicalTab] || {};
  const colMap = {};
  for (const k in defaults) {
    colMap[k] = defaults[k];
  }
  if (Array.isArray(headerRow)) {
    const seen = {};
    for (let i = 0; i < headerRow.length; i++) {
      const norm = String(headerRow[i] || "").trim().toLowerCase().replace(/\s+/g, " ");
      const key = aliases[norm];
      if (key && !seen[key]) {
        colMap[key] = i;
        seen[key] = true;
      }
    }
  }
  return colMap;
}

/**
 * Installs a single 30-minute time-driven trigger for runGmailSyncCycle().
 */
function installGmailSyncTrigger() {
  const triggers = ScriptApp.getProjectTriggers();
  for (let i = 0; i < triggers.length; i++) {
    if (triggers[i].getHandlerFunction() === "runGmailSyncCycle") {
      ScriptApp.deleteTrigger(triggers[i]);
    }
  }
  ScriptApp.newTrigger("runGmailSyncCycle")
    .timeBased()
    .everyMinutes(30)
    .create();
}

/**
 * Main scheduled entry point protected by LockService.
 */
function runGmailSyncCycle() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(15000)) {
    return;
  }

  const startMs = Date.now();
  let runStatus = "SUCCESS";
  let runError = "";
  let ctx = null;

  try {
    ctx = initGmailSyncContext_();
    syncStagedDraftsToGmail(ctx);
    monitorThreadsSentBouncesAndReplies(ctx);
    saveThreadCursors_(ctx.props, ctx.cursors);
  } catch (err) {
    runStatus = "FAILED";
    runError = String((err && err.message) ? err.message : err).slice(0, 300);
    throw err;
  } finally {
    try {
      if (ctx && ctx.runsLedgerSheet) {
        const durSec = Math.round(((Date.now() - startMs) / 1000) * 100) / 100;
        const isoNow = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
        ctx.runsLedgerSheet.appendRow([
          isoNow,
          "gmail_sync",
          "apps_script_trigger",
          runStatus,
          ctx.scanned || 0,
          ctx.deposited || 0,
          "none",
          durSec,
          runError
        ]);
      }
    } catch (telemetryErr) {}
    try {
      lock.releaseLock();
    } catch (lockErr) {}
  }
}

function initGmailSyncContext_() {
  const props = PropertiesService.getScriptProperties();
  const sheetId = String(props.getProperty("SHEET_ID") || "").trim();
  if (!sheetId || sheetId === "YOUR_SHEET_ID_HERE") {
    throw new Error("Missing SHEET_ID in Script Properties");
  }

  const ss = SpreadsheetApp.openById(sheetId);
  const emailDraftsSheet = ensureSyncTabHeaders_(ss, "Email_Drafts");
  const runsLedgerSheet = ensureSyncTabHeaders_(ss, "Runs_Ledger");
  const auditLogSheet = ensureSyncTabHeaders_(ss, "Audit_Log");

  let userEmail = String(props.getProperty("USER_EMAIL") || "").trim();
  if (!userEmail) {
    try {
      userEmail = String(Session.getActiveUser().getEmail() || "").trim();
    } catch (e) {
      userEmail = "";
    }
  }

  const labelName = String(props.getProperty("GMAIL_LABEL") || "PhD-Outreach-2027").trim() || "PhD-Outreach-2027";
  const cvDriveFileId = String(props.getProperty("CV_DRIVE_FILE_ID") || "").trim();
  const telegramToken = String(props.getProperty("TELEGRAM_BOT_TOKEN") || "").trim();
  const telegramChatId = String(props.getProperty("TELEGRAM_CHAT_ID") || "").trim();

  let cursors = {};
  try {
    const rawCursors = String(props.getProperty("GMAIL_THREAD_CURSORS") || "").trim();
    if (rawCursors) {
      const parsed = JSON.parse(rawCursors);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        cursors = parsed;
      }
    }
  } catch (e) {
    cursors = {};
  }

  const todayDhaka = Utilities.formatDate(new Date(), "Asia/Dhaka", "yyyy-MM-dd");

  return {
    props: props,
    ss: ss,
    emailDraftsSheet: emailDraftsSheet,
    runsLedgerSheet: runsLedgerSheet,
    auditLogSheet: auditLogSheet,
    userEmail: extractBareEmail_(userEmail),
    labelName: labelName,
    cvDriveFileId: cvDriveFileId,
    telegramToken: telegramToken,
    telegramChatId: telegramChatId,
    cursors: cursors,
    todayDhaka: todayDhaka,
    scanned: 0,
    deposited: 0,
    searchLookups: 0
  };
}

function getTabCaseInsensitive_(ss, name) {
  const direct = ss.getSheetByName(name);
  if (direct) return direct;
  const target = String(name || "").toLowerCase().replace(/[\s_-]/g, "");
  const sheets = ss.getSheets();
  for (let i = 0; i < sheets.length; i++) {
    const cur = sheets[i].getName().toLowerCase().replace(/[\s_-]/g, "");
    if (cur === target) return sheets[i];
  }
  return null;
}

function ensureSyncTabHeaders_(ss, tabName) {
  const headers = GMAIL_SYNC_TAB_HEADERS[tabName] || [];
  let sheet = getTabCaseInsensitive_(ss, tabName);
  if (!sheet) {
    sheet = ss.insertSheet(tabName);
    if (headers.length > 0) sheet.appendRow(headers);
    return sheet;
  }
  const lr = sheet.getLastRow();
  const lc = sheet.getLastColumn();
  if (headers.length > 0) {
    if (lr === 0 || lc === 0) {
      sheet.appendRow(headers);
    } else if (lc < headers.length) {
      const maxCols = sheet.getMaxColumns();
      if (maxCols < headers.length) {
        sheet.insertColumnsAfter(maxCols, headers.length - maxCols);
      }
      const missing = headers.slice(lc);
      sheet.getRange(1, lc + 1, 1, missing.length).setValues([missing]);
    }
  }
  return sheet;
}

function getOrCreateGmailLabel_(labelName) {
  if (!labelName) return null;
  return GmailApp.getUserLabelByName(labelName) || GmailApp.createLabel(labelName);
}

function saveThreadCursors_(props, cursors) {
  let serialized = JSON.stringify(cursors || {});
  if (serialized.length > 8200) {
    // Keep within Apps Script 9KB property size limit
    const keys = Object.keys(cursors);
    const trimmed = {};
    const keepFrom = Math.max(0, keys.length - 180);
    for (let i = keepFrom; i < keys.length; i++) {
      const k = keys[i];
      const arr = Array.isArray(cursors[k]) ? cursors[k].slice(-10) : [];
      trimmed[k] = arr;
    }
    serialized = JSON.stringify(trimmed);
  }
  props.setProperty("GMAIL_THREAD_CURSORS", serialized);
}

function recordCursorMsg_(cursors, threadId, msgId) {
  if (!threadId || !msgId) return;
  if (!Array.isArray(cursors[threadId])) {
    cursors[threadId] = [];
  }
  if (cursors[threadId].indexOf(msgId) === -1) {
    cursors[threadId].push(msgId);
    if (cursors[threadId].length > 30) {
      cursors[threadId] = cursors[threadId].slice(-30);
    }
  }
}

function hasCursorMsg_(cursors, threadId, msgId) {
  return Boolean(cursors && Array.isArray(cursors[threadId]) && cursors[threadId].indexOf(msgId) !== -1);
}

function appendSyncAuditLog_(ctx, actionName, rowNum, beforeRow, afterRow) {
  try {
    if (!ctx || !ctx.auditLogSheet) return;
    const isoNow = new Date().toISOString();
    ctx.auditLogSheet.appendRow([
      isoNow,
      "gmail_sync",
      actionName,
      "Email_Drafts",
      rowNum,
      JSON.stringify(beforeRow || []),
      JSON.stringify(afterRow || [])
    ]);
  } catch (e) {}
}

function sendTelegramAlert_(ctx, text) {
  if (!ctx || !ctx.telegramToken || !ctx.telegramChatId || !text) return;
  try {
    const url = "https://api.telegram.org/bot" + encodeURIComponent(ctx.telegramToken) + "/sendMessage";
    UrlFetchApp.fetch(url, {
      method: "post",
      contentType: "application/json",
      payload: JSON.stringify({
        chat_id: ctx.telegramChatId,
        text: String(text).slice(0, 3900)
      }),
      muteHttpExceptions: true
    });
  } catch (e) {}
}

function extractBareEmail_(str) {
  const s = String(str || "").trim().toLowerCase();
  const m = s.match(/<([^>\s]+@[^>\s]+)>/);
  if (m) return m[1];
  const m2 = s.match(/([a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})/i);
  return m2 ? m2[1].toLowerCase() : s;
}

function formatSyncDate_(val) {
  if (!val) return "";
  if (val instanceof Date) {
    return Utilities.formatDate(val, "Asia/Dhaka", "yyyy-MM-dd");
  }
  return String(val).trim();
}

/**
 * Stage 3: Creates Gmail drafts for Email_Drafts rows staged with dispatch_status === "STAGE_GMAIL".
 */
function syncStagedDraftsToGmail(ctx) {
  const sheet = ctx.emailDraftsSheet;
  const lastRow = sheet.getLastRow();
  const lastCol = Math.max(sheet.getLastColumn(), 20);
  if (lastRow <= 1) return;

  const headerRow = sheet.getRange(1, 1, 1, lastCol).getValues()[0];
  const colMap = buildGmailColMap(headerRow, "Email_Drafts");
  const rows = sheet.getRange(2, 1, lastRow - 1, lastCol).getValues();

  let cvAttachment = null;
  if (ctx.cvDriveFileId) {
    cvAttachment = DriveApp.getFileById(ctx.cvDriveFileId).getAs(MimeType.PDF);
  }
  let label = null;

  for (let i = 0; i < rows.length; i++) {
    const r = rows[i].slice();
    const rowNum = i + 2;
    const dStat = String(r[colMap.dispatch_status] || "").trim().toUpperCase();
    const threadIdExisting = String(r[colMap.gmail_thread_id] || "").trim();
    if (dStat !== "STAGE_GMAIL" || threadIdExisting) continue;

    const email = String(r[colMap.email] || "").trim();
    const subject = String(r[colMap.subject] || "").trim();
    const body = String(r[colMap.body] || "").trim();
    if (!email || email.indexOf("@") === -1 || !subject || !body) continue;

    const beforeRow = r.slice();
    const options = cvAttachment ? { attachments: [cvAttachment] } : {};
    const draft = GmailApp.createDraft(email, subject, body, options);
    const msg = draft.getMessage();
    const thread = msg.getThread();
    const threadId = thread.getId();
    const msgId = msg.getId();

    if (!label && ctx.labelName) {
      label = getOrCreateGmailLabel_(ctx.labelName);
    }
    if (label) {
      thread.addLabel(label);
    }

    sheet.getRange(rowNum, colMap.gmail_thread_id + 1).setValue(threadId);
    sheet.getRange(rowNum, colMap.dispatch_status + 1).setValue("DRAFT_IN_GMAIL");
    recordCursorMsg_(ctx.cursors, threadId, msgId);

    const afterRow = r.slice();
    afterRow[colMap.gmail_thread_id] = threadId;
    afterRow[colMap.dispatch_status] = "DRAFT_IN_GMAIL";
    appendSyncAuditLog_(ctx, "create_gmail_draft", rowNum, beforeRow, afterRow);
    ctx.deposited++;
  }
}

/**
 * Pure helper: Detects mailer-daemon/postmaster bounces & 550/undeliverable failures.
 */
function isBounceMessage(from, subject, plainBody) {
  const f = String(from || "").toLowerCase();
  if (f.indexOf("mailer-daemon@") !== -1 || f.indexOf("postmaster@") !== -1) {
    return true;
  }
  const combined = String(subject || "") + "\n" + String(plainBody || "");
  return /delivery status notification|undeliverable|address not found|user unknown|550 5\.1\.1|mailbox unavailable|recipient address rejected/i.test(combined);
}

/**
 * Pure helper: Detects OOO / automated vacation acknowledgements.
 */
function isAutoReplyMessage(subject, plainBody) {
  const combined = String(subject || "") + "\n" + String(plainBody || "");
  return /automatic reply|out of office|auto[- ]?reply|vacation reply|away from (?:the )?office/i.test(combined);
}

/**
 * Pure helper: Strips quoted Gmail reply history, > quote lines, and --  signatures; caps at 800 chars.
 */
function stripQuotedEmailText(plainBody) {
  let text = String(plainBody || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  if (!text.trim()) return "";

  // Cut off standard "-----Original Message-----" and Outlook horizontal rule dividers
  text = text.replace(/\n\s*-{4,}\s*Original Message\s*-{4,}[\s\S]*$/i, "");
  text = text.replace(/\n_{10,}[\s\S]*$/m, "");

  // Cut off "On <date>, <sender> wrote:" quote headers (handles single or wrapped lines)
  text = text.replace(/\n\s*On [^\n]{8,160}(?:\n[^\n]{1,120})?\bwrote:\s*(?:\n|$)[\s\S]*$/i, "");

  // Cut off standard RFC 3676 signature separator (--  or --\n)
  text = text.replace(/\n--[ \t]*\n[\s\S]*$/, "");

  // Remove individual lines starting with '>'
  const keptLines = text.split("\n").filter(function(line) {
    return !/^\s*>/.test(line);
  });

  const collapsed = keptLines.join(" ").replace(/\s+/g, " ").trim();
  return collapsed.length > 800 ? collapsed.slice(0, 800).trim() : collapsed;
}

function extractShortBounceReason_(subject, plainBody) {
  const sub = String(subject || "").trim();
  const lines = String(plainBody || "").replace(/\r/g, "").split("\n");
  for (let i = 0; i < lines.length; i++) {
    const ln = lines[i].trim();
    if (!ln) continue;
    if (/550|undeliverable|address not found|user unknown|mailbox unavailable|rejected|delivery/i.test(ln)) {
      return ln.slice(0, 160);
    }
  }
  return (sub || "Delivery failure returned by mail server").slice(0, 160);
}

/**
 * Stage 4: Scans Email_Drafts rows to bind threads, detect SENT mail, catch bounces,
 * filter OOO auto-replies, ingest unread/read inbound PI replies into Queue B,
 * and check the 7-day bounce rate guard.
 */
function monitorThreadsSentBouncesAndReplies(ctx) {
  const sheet = ctx.emailDraftsSheet;
  const lastRow = sheet.getLastRow();
  const lastCol = Math.max(sheet.getLastColumn(), 20);
  if (lastRow <= 1) return;

  const headerRow = sheet.getRange(1, 1, 1, lastCol).getValues()[0];
  const colMap = buildGmailColMap(headerRow, "Email_Drafts");
  const rows = sheet.getRange(2, 1, lastRow - 1, lastCol).getValues();

  const nowMs = new Date(ctx.todayDhaka + "T00:00:00Z").getTime();
  let sentLast7d = 0;
  let bouncesLast7d = 0;

  for (let i = 0; i < rows.length; i++) {
    const r = rows[i].slice();
    const rowNum = i + 2;
    const piName = String(r[colMap.pi_name] || "").trim();
    const email = extractBareEmail_(r[colMap.email] || "");
    if (!piName || !email || email.indexOf("@") === -1) continue;

    ctx.scanned++;

    let dispatchStatus = String(r[colMap.dispatch_status] || "").trim().toUpperCase();
    let replyStatus = String(r[colMap.reply_status] || "").trim();
    let notes = String(r[colMap.notes] || "").trim();
    let lastContact = formatSyncDate_(r[colMap.last_contact]) || formatSyncDate_(r[colMap.date_drafted]);

    const checkRecent7d = function(dateIso) {
      if (!dateIso || !/^\d{4}-\d{2}-\d{2}/.test(dateIso)) return false;
      const dMs = new Date(dateIso.slice(0, 10) + "T00:00:00Z").getTime();
      if (isNaN(dMs)) return false;
      const diff = (nowMs - dMs) / 86400000;
      return diff >= -1 && diff <= 7;
    };

    if (/declin|reject|bounc/i.test(replyStatus)) {
      if (/bounc/i.test(replyStatus) && checkRecent7d(lastContact)) {
        bouncesLast7d++;
        sentLast7d++;
      }
      continue;
    }

    if (dispatchStatus === "SENT" && checkRecent7d(lastContact)) {
      sentLast7d++;
    }

    let threadId = String(r[colMap.gmail_thread_id] || "").trim();
    let thread = null;
    if (threadId) {
      try {
        thread = GmailApp.getThreadById(threadId);
      } catch (e) {
        thread = null;
      }
    } else if (dispatchStatus === "SENT" && ctx.searchLookups < 15) {
      ctx.searchLookups++;
      try {
        const matches = GmailApp.search('to:"' + email + '"', 0, 3);
        if (matches && matches.length > 0) {
          thread = matches[0];
          threadId = thread.getId();
          sheet.getRange(rowNum, colMap.gmail_thread_id + 1).setValue(threadId);
          r[colMap.gmail_thread_id] = threadId;
        }
      } catch (searchErr) {}
    }

    if (!thread || !threadId) continue;

    const messages = thread.getMessages();
    if (!messages || messages.length === 0) continue;

    // 4a. True SENT Detection (draft promoted when non-draft user message appears)
    if (dispatchStatus === "DRAFT_IN_GMAIL" || dispatchStatus === "DRAFT" || dispatchStatus === "STAGE_GMAIL") {
      let sentMsg = null;
      for (let m = 0; m < messages.length; m++) {
        const msg = messages[m];
        if (msg.isDraft()) continue;
        const fromBare = extractBareEmail_(msg.getFrom());
        if (!ctx.userEmail || fromBare === ctx.userEmail) {
          sentMsg = msg;
          break;
        }
      }
      if (sentMsg) {
        const beforeRow = r.slice();
        const sentDateObj = sentMsg.getDate();
        const sentDateStr = Utilities.formatDate(sentDateObj, "Asia/Dhaka", "yyyy-MM-dd");
        const f1Str = Utilities.formatDate(new Date(sentDateObj.getTime() + 10 * 86400000), "Asia/Dhaka", "yyyy-MM-dd");
        const f2Str = Utilities.formatDate(new Date(sentDateObj.getTime() + 21 * 86400000), "Asia/Dhaka", "yyyy-MM-dd");

        sheet.getRange(rowNum, colMap.dispatch_status + 1).setValue("SENT");
        sheet.getRange(rowNum, colMap.last_contact + 1).setValue(sentDateStr);
        r[colMap.dispatch_status] = "SENT";
        r[colMap.last_contact] = sentDateStr;
        dispatchStatus = "SENT";
        lastContact = sentDateStr;
        if (checkRecent7d(sentDateStr)) sentLast7d++;

        if (!formatSyncDate_(r[colMap.date_drafted])) {
          sheet.getRange(rowNum, colMap.date_drafted + 1).setValue(sentDateStr);
          r[colMap.date_drafted] = sentDateStr;
        }
        if (!formatSyncDate_(r[colMap.f1_due])) {
          sheet.getRange(rowNum, colMap.f1_due + 1).setValue(f1Str);
          r[colMap.f1_due] = f1Str;
        }
        if (!formatSyncDate_(r[colMap.f2_due])) {
          sheet.getRange(rowNum, colMap.f2_due + 1).setValue(f2Str);
          r[colMap.f2_due] = f2Str;
        }

        recordCursorMsg_(ctx.cursors, threadId, sentMsg.getId());
        appendSyncAuditLog_(ctx, "auto_mark_sent", rowNum, beforeRow, r);
        ctx.deposited++;
      }
    }

    // 4b. Chronological message inspection (Bounces, OOO filter, Read-safe Inbound PI Replies)
    for (let m = 0; m < messages.length; m++) {
      const msg = messages[m];
      if (msg.isDraft()) continue;

      const msgId = msg.getId();
      if (hasCursorMsg_(ctx.cursors, threadId, msgId)) continue;

      const fromRaw = String(msg.getFrom() || "");
      const fromBare = extractBareEmail_(fromRaw);
      const subject = String(msg.getSubject() || "");
      const plainBody = String(msg.getPlainBody() || "");
      const msgDateStr = Utilities.formatDate(msg.getDate(), "Asia/Dhaka", "yyyy-MM-dd");

      // Bounce Guard
      if (isBounceMessage(fromRaw, subject, plainBody)) {
        recordCursorMsg_(ctx.cursors, threadId, msgId);
        if (!/bounc/i.test(replyStatus)) {
          const beforeRow = r.slice();
          const shortReason = extractShortBounceReason_(subject, plainBody);
          const bounceEntry = "[" + msgDateStr + " Bounce Detected]: " + shortReason;
          notes = notes ? (notes + "\n" + bounceEntry) : bounceEntry;

          sheet.getRange(rowNum, colMap.reply_status + 1).setValue("Bounced");
          sheet.getRange(rowNum, colMap.notes + 1).setValue(notes);
          sheet.getRange(rowNum, colMap.last_contact + 1).setValue(msgDateStr);

          r[colMap.reply_status] = "Bounced";
          r[colMap.notes] = notes;
          r[colMap.last_contact] = msgDateStr;
          replyStatus = "Bounced";

          if (checkRecent7d(msgDateStr)) {
            bouncesLast7d++;
            if (!checkRecent7d(lastContact)) sentLast7d++;
          }

          appendSyncAuditLog_(ctx, "auto_mark_bounced", rowNum, beforeRow, r);
          sendTelegramAlert_(ctx, "🚨 Bounce Detected: " + piName + " (" + email + ")\nReason: " + shortReason);
          ctx.deposited++;
        }
        break;
      }

      // Skip user's own outbound messages
      if (ctx.userEmail && fromBare === ctx.userEmail) {
        recordCursorMsg_(ctx.cursors, threadId, msgId);
        continue;
      }

      // Auto-Reply / OOO Filter
      if (isAutoReplyMessage(subject, plainBody)) {
        recordCursorMsg_(ctx.cursors, threadId, msgId);
        const oooTag = "[" + msgDateStr + " Auto-Reply Ignored]";
        if (notes.indexOf(oooTag) === -1) {
          notes = notes ? (notes + "\n" + oooTag) : oooTag;
          sheet.getRange(rowNum, colMap.notes + 1).setValue(notes);
          r[colMap.notes] = notes;
        }
        continue;
      }

      // Read-Safe Inbound PI Reply Ingestion (independent of is:unread)
      const beforeRow = r.slice();
      const cleanText = stripQuotedEmailText(plainBody) || subject.slice(0, 200) || "(Empty email body)";
      const replyEntry = "[" + msgDateStr + " Reply Received from PI]: " + cleanText;
      notes = notes ? (notes + "\n" + replyEntry) : replyEntry;

      sheet.getRange(rowNum, colMap.notes + 1).setValue(notes);
      sheet.getRange(rowNum, colMap.my_response_status + 1).setValue("Pending My Reply");
      sheet.getRange(rowNum, colMap.last_contact + 1).setValue(msgDateStr);
      r[colMap.notes] = notes;
      r[colMap.my_response_status] = "Pending My Reply";
      r[colMap.last_contact] = msgDateStr;

      if (!replyStatus || /^(?:no reply|pending|n\/a)$/i.test(replyStatus)) {
        sheet.getRange(rowNum, colMap.reply_status + 1).setValue("Replied (auto - classify)");
        r[colMap.reply_status] = "Replied (auto - classify)";
        replyStatus = "Replied (auto - classify)";
      }

      recordCursorMsg_(ctx.cursors, threadId, msgId);
      appendSyncAuditLog_(ctx, "ingest_pi_reply", rowNum, beforeRow, r);
      sendTelegramAlert_(ctx, "📬 New PI Reply Ingested (Queue B): " + piName + "\n" + cleanText.slice(0, 220));
      ctx.deposited++;
    }
  }

  // 4c. Weekly Bounce-Rate Guard
  if (sentLast7d >= 5 && (bouncesLast7d / sentLast7d) > 0.10) {
    const pct = Math.round((bouncesLast7d / sentLast7d) * 100);
    sendTelegramAlert_(
      ctx,
      "⚠️ Outreach Reputation Alert: 7-day bounce rate exceeded 10% (" + bouncesLast7d + "/" + sentLast7d + " = " + pct + "%)."
    );
  }
}
