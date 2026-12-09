import csv
import io
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .chat_parser import read_text

# What the same column is called in different systems. Matching is case-insensitive and ignores spaces, - and _.
ALIASES = {
    "time": ("timestamp", "time", "datetime", "date", "ts", "eventtime", "eventdate", "loggedat", "createdat", "@timestamp", "calldate", "starttime"),
    "user": ("user", "username", "account", "accountname", "actor", "userid", "uid", "login", "subject", "msisdn", "mobile", "mobileno", "phone", "phonenumber", "anumber", "caller", "callingnumber", "imsi"),
    "ip": ("ipaddress", "ip", "sourceip", "srcip", "src", "clientip", "remoteaddr", "remoteip", "sourceaddress", "ipaddr", "host"),
    "action": ("action", "event", "eventtype", "activity", "operation", "description", "message", "method", "request"),
    "tower": ("celltowerid", "towerid", "cellid", "tower", "cgi", "siteid"),
    "azimuth": ("azimuth", "sector", "bearing"),
    "lat": ("latitude", "lat", "towerlat"),
    "lon": ("longitude", "lon", "lng", "long", "towerlon"),
    "duration": ("duration", "durationsec", "callduration", "seconds"),
    "status": ("status", "result", "outcome", "responsecode", "code"),
}
ASSUMED_LOG_TZ = os.getenv("CHRONOFACT_ASSUMED_LOG_TZ", "+05:30")


def _offset_minutes(text: str) -> int:
    m = re.match(r"^([+-])(\d{1,2}):?(\d{2})?$", (text or "").strip())
    return 330 if not m else (1 if m.group(1) == "+" else -1) * (int(m.group(2)) * 60 + int(m.group(3) or 0))


_NAIVE_TZ = timezone(timedelta(minutes=_offset_minutes(ASSUMED_LOG_TZ)))
_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M",
            "%m/%d/%Y %H:%M:%S", "%d/%b/%Y:%H:%M:%S", "%d %b %Y %H:%M:%S", "%b %d %Y %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y%m%d%H%M%S")


def _norm(name: str) -> str:
    return re.sub(r"[\s_\-]", "", (name or "").lower())


def pick(row: Dict[str, Any], field: str) -> str:
    cols = {_norm(k): k for k in row if k}
    for a in ALIASES[field]:
        k = cols.get(_norm(a))
        if k and row.get(k) not in (None, ""):
            return str(row[k]).strip()
    return ""


def parse_timestamp(value: str):
    """(utc_datetime or None, basis). Explicit offsets and epoch seconds/ms are exact; a bare local time is assumed."""
    v = (value or "").strip()
    if not v:
        return None, "missing_timestamp"
    if re.fullmatch(r"\d{9,13}(\.\d+)?", v):
        n = float(v)
        n = n / 1000.0 if n > 1e11 else n
        try:
            return datetime.fromtimestamp(n, tz=timezone.utc), "server_log_epoch_utc"
        except (OverflowError, OSError, ValueError):
            return None, "unparsed_timestamp"
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return (dt.astimezone(timezone.utc), "server_log_explicit_offset") if dt.tzinfo else (dt.replace(tzinfo=_NAIVE_TZ).astimezone(timezone.utc), "assumed_local_no_offset")
    except ValueError:
        pass
    m = re.match(r"^(.*\S)\s+([+-]\d{4})$", v)
    zone = None
    if m:
        v, zone = m.group(1), m.group(2)
    for fmt in _FORMATS:
        try:
            dt = datetime.strptime(v, fmt)
        except ValueError:
            continue
        if zone:
            off = timezone(timedelta(minutes=(1 if zone[0] == "+" else -1) * (int(zone[1:3]) * 60 + int(zone[3:5]))))
            return dt.replace(tzinfo=off).astimezone(timezone.utc), "server_log_explicit_offset"
        return dt.replace(tzinfo=_NAIVE_TZ).astimezone(timezone.utc), "assumed_local_no_offset"
    return None, "unparsed_timestamp"


def parse_csv_log_file(file_path: Path, evidence_id: str) -> Dict[str, Any]:
    """
    Server logs and call records (CSV). Column names are matched by meaning, so `time/account/src/event` works as well as
    `timestamp/user/ip_address/action`. Each fact keeps the verbatim row. A time with no offset is assumed to be
    CHRONOFACT_ASSUMED_LOG_TZ (default +05:30) and labelled so; rows whose time cannot be read are kept, labelled, and counted.
    """
    text = read_text(file_path)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows = [r for r in reader if any(c.strip() for c in r)]
    facts: List[Dict[str, Any]] = []
    if not rows:
        return {"total_rows": 0, "unreadable_times": 0, "facts": facts}
    header = [h.strip() for h in rows[0]]
    unreadable = 0
    for n, cells in enumerate(rows[1:], start=1):
        row = dict(zip(header, [c.strip() for c in cells]))
        raw_line = ",".join(c.strip() for c in cells)
        is_cdr = bool(pick(row, "tower"))
        dt, basis = parse_timestamp(pick(row, "time"))
        if dt is None:
            unreadable += 1
            t_min, t_max = "1970-01-01T00:00:00+00:00", "1970-01-01T00:00:00+00:00"
        else:
            t_min = t_max = dt.isoformat()
        actor = pick(row, "user") or "Unknown"
        if is_cdr:  # same column order whatever the carrier's header order was, so the Locations map can read every file
            raw_line = ",".join([pick(row, "time"), actor, pick(row, "tower"), pick(row, "azimuth"), pick(row, "lat"), pick(row, "lon"), pick(row, "duration")])
        facts.append({
            "id": f"F-{'CDR' if is_cdr else 'LOG'}-{uuid.uuid4().hex[:8]}", "evidence_id": evidence_id,
            "fact_type": "TELECOM_CDR" if is_cdr else "SERVER_LOG_EVENT",
            "locator": f"CSV row {n}", "raw_text": raw_line, "actor": actor, "t_min": t_min, "t_max": t_max,
            "tz_basis": basis, "time_reliability": "unknown_time" if dt is None else "server_system_clock",
        })
    return {"total_rows": len(facts), "unreadable_times": unreadable, "facts": facts}
