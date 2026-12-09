import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Chat exports seen in the wild:
#  Android  10/10/25, 9:15 pm - Alice: text          iOS  [10/10/2025, 9:15:11 PM] Alice: text
#  ISO      2025-10-10 21:15:11 Alice: text          Telegram/JSON is converted to the ISO form by json_chat_to_text()
_DT = r"(\d{1,2}/\d{1,2}/\d{2,4}),?\s+(\d{1,2}[:.]\d{2}(?:[:.]\d{2})?(?:\s*[apAP]\.?[mM]\.?)?)"
CHAT_PATTERNS = [
    re.compile(r"^\[?" + _DT + r"\]?\s*(?:-\s*)?([^:]{1,80}):\s*(.*)$"),
    re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?)\s+([^:]{1,80}):\s*(.*)$"),
]
_STRIP = dict.fromkeys(map(ord, "‎‏‪‬﻿"), None)
_SPACES = dict.fromkeys(map(ord, "   "), " ")


def read_text(file_path: Path) -> str:
    """Decode a text export: UTF-8 (with/without BOM) and UTF-16 are all seen from phones and Windows tools."""
    raw = Path(file_path).read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if raw[:3] == b"\xef\xbb\xbf":
        raw = raw[3:]
    return raw.decode("utf-8", errors="replace")


def json_chat_to_text(raw: str) -> Optional[str]:
    """Telegram / generic JSON message export -> one ISO line per message, or None when it is not a chat export."""
    try:
        obj = json.loads(raw)
    except ValueError:
        return None
    msgs = obj.get("messages") if isinstance(obj, dict) else obj if isinstance(obj, list) else None
    if not (isinstance(msgs, list) and msgs and all(isinstance(m, dict) for m in msgs[:5])):
        return None

    def flat(t: Any) -> str:
        if isinstance(t, str):
            return t
        if isinstance(t, list):
            return "".join(x if isinstance(x, str) else str(x.get("text", "")) for x in t if isinstance(x, (str, dict)))
        return str(t or "")

    lines = []
    for m in msgs:
        when = str(m.get("date") or m.get("timestamp") or m.get("time") or "").replace("T", " ")[:19]
        who = m.get("from") or m.get("sender") or m.get("author") or m.get("sender_name") or ""
        text = " ".join(flat(m.get("text", m.get("body", m.get("content", "")))).split())
        if when and who and text and re.match(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", when):
            lines.append(f"{when} {who}: {text}")
    return "\n".join(lines) if lines else None


def _day_first(lines: List[str]) -> bool:
    """dd/mm or mm/dd? A number above 12 settles it. Default is day first (India, UK, most of the world)."""
    a_over, b_over = False, False
    for ln in lines:
        m = re.match(r"^\[?(\d{1,2})/(\d{1,2})/\d{2,4}", ln)
        if m:
            a_over |= int(m.group(1)) > 12
            b_over |= int(m.group(2)) > 12
    return not (b_over and not a_over)


def _parse_dt(date_s: str, time_s: str, day_first: bool) -> Optional[datetime]:
    d, mth, y = date_s.split("/")
    if not day_first:
        d, mth = mth, d
    y = int(y) + 2000 if len(y) == 2 else int(y)
    t = re.sub(r"\s+", " ", time_s.replace(".", ":", 2).replace("a.m.", "am").replace("p.m.", "pm").strip())
    for fmt in ("%I:%M:%S %p", "%I:%M %p", "%H:%M:%S", "%H:%M"):
        for tt in (t, t.upper()):
            try:
                tm = datetime.strptime(tt, fmt)
                return datetime(y, int(mth), int(d), tm.hour, tm.minute, tm.second)
            except ValueError:
                continue
    return None


def parse_chat_file(file_path: Path, evidence_id: str) -> Dict[str, Any]:
    """
    Parses WhatsApp / Telegram / plain chat exports. Chat exports carry no timezone, so each message gets a
    bounded interval (UTC-14 .. UTC+12 around the printed time) and the nominal time is kept for display.
    Continuation lines (a message with line breaks) are joined onto the message above. Lines whose date cannot be
    read are counted, never given an invented time.
    """
    lines_all = read_text(file_path).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines_all = [ln.translate(_STRIP).translate(_SPACES) for ln in lines_all]
    day_first = _day_first(lines_all)
    facts: List[Dict[str, Any]] = []
    skipped = 0
    last: Optional[Dict[str, Any]] = None

    for line_number, line in enumerate(lines_all, start=1):
        line_clean = line.strip()
        if not line_clean:
            continue
        dt = sender = text = None
        for pi, pattern in enumerate(CHAT_PATTERNS):
            m = pattern.match(line_clean)
            if not m:
                continue
            g = m.groups()
            if pi == 0:
                dt, sender, text = _parse_dt(g[0], g[1], day_first), g[2], g[3]
            else:
                try:
                    dt = datetime.strptime(g[0].replace("T", " "), "%Y-%m-%d %H:%M:%S" if g[0].count(":") == 2 else "%Y-%m-%d %H:%M")
                except ValueError:
                    dt = None
                sender, text = g[1], g[2]
            break
        if sender is None:  # not a message header: a wrapped line of the previous message, or noise
            if last is not None and not re.match(r"^\[?\d{1,2}/\d{1,2}/\d{2,4}", line_clean):
                last["raw_text"] += "\n" + line_clean
            continue
        if dt is None:
            skipped += 1
            last = None
            continue
        t_min = (dt - timedelta(hours=14)).replace(tzinfo=timezone.utc).isoformat()
        t_max = (dt + timedelta(hours=12)).replace(tzinfo=timezone.utc).isoformat()
        last = {"id": f"F-CHAT-{uuid.uuid4().hex[:8]}", "evidence_id": evidence_id, "fact_type": "CHAT_MESSAGE",
                "locator": f"Line {line_number}", "raw_text": line_clean, "actor": sender.strip(), "t_min": t_min, "t_max": t_max,
                "tz_basis": "assumed_local_no_offset", "time_reliability": "client_device_clock"}
        facts.append(last)

    return {"total_messages": len(facts), "skipped_unreadable_dates": skipped, "date_order": "day-first" if day_first else "month-first", "facts": facts}
