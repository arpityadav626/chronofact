"""
Three more conflict rules. Like the first five they only raise LEADS for a human to review; each carries innocent explanations.

RULE_CHAT_ACTIVITY_AFTER_OFFLINE_CLAIM   a person says they are offline / asleep, then keeps messaging (chat vs chat).
RULE_SAME_ACCOUNT_CONCURRENT_IPS         one account is active from two different IP addresses within minutes.
RULE_TOWER_IMPOSSIBLE_TRAVEL             one phone is handled by towers too far apart for the time between them.
"""
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List

from .geo import build_geo
from .timeline_engine import parse_iso_datetime

_OFFLINE = re.compile(r"\b(asleep|sleeping|going to sleep|so raha|soya|offline|going offline|airplane mode|flight mode|switched off|phone off|switching off)\b", re.I)
_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_ACTIVE = ("LOGIN", "DOWNLOAD", "EXPORT", "SSH", "SESSION", "TRANSFER", "UPLOAD", "ACCESS")
MIN_AFTER_SEC = 120          # a reply 2 minutes after "going offline" is normal; later than that is worth a look
MAX_AFTER_SEC = 90 * 60
CONCURRENT_IP_WINDOW_SEC = 300


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _inc(prefix: str, rule: str, category: str, severity: str, title: str, desc: str, fact_ids: List[str], benign: List[str]) -> Dict[str, Any]:
    return {"id": f"INC-{prefix}-{uuid.uuid4().hex[:6].upper()}", "rule_id": rule, "category": category, "severity": severity,
            "title": title, "description": desc, "fact_ids": fact_ids, "benign_explanations": benign, "detected_at": _now()}


def detect_chat_activity_after_offline_claim(chat_facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    msgs = []
    for f in chat_facts:
        dt = parse_iso_datetime(f.get("t_min") or "")
        who = (f.get("actor") or "").strip()
        if dt and who and who.lower() not in ("unknown", "system"):
            msgs.append((dt, who, f))
    msgs.sort(key=lambda x: x[0])
    seen = set()
    for i, (dt, who, f) in enumerate(msgs):
        text = f.get("raw_text") or ""
        # only the person's own words, not the "[date] Name:" prefix
        body = re.sub(r"^\[[^\]]*\]\s*[^:]{1,60}:\s*", "", text)
        if not _OFFLINE.search(body):
            continue
        for dt2, who2, f2 in msgs[i + 1:]:
            gap = (dt2 - dt).total_seconds()
            if gap > MAX_AFTER_SEC:
                break
            if who2 != who or gap < MIN_AFTER_SEC or _OFFLINE.search(f2.get("raw_text") or ""):
                continue
            if f["id"] in seen:
                break
            seen.add(f["id"])
            out.append(_inc("CHT", "RULE_CHAT_ACTIVITY_AFTER_OFFLINE_CLAIM", "Statement vs own activity", "MEDIUM",
                            "Person said they were offline, then kept messaging",
                            f"{who} wrote ({f.get('locator', 'chat')}): \"{body.strip()[:140]}\". "
                            f"{int(gap // 60)} minutes later the same person sent another message ({f2.get('locator', 'chat')}).",
                            [f["id"], f2["id"]],
                            ["The first message was a future plan (for example, going offline after finishing a task).",
                             "The phone was switched back on, or the person used another device.",
                             "Someone else used the same account or phone."]))
            break
    return out


def detect_concurrent_ips(log_facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    ev = []
    for f in log_facts:
        if f.get("fact_type") not in ("SERVER_LOG_EVENT", "SERVER_LOG", "AUTH_EVENT"):
            continue
        text = f.get("raw_text") or ""
        ip = _IP.search(text)
        dt = parse_iso_datetime(f.get("t_min") or "")
        user = (f.get("actor") or "").strip()
        if not user or user.lower() in ("system", "unknown"):
            parts = [p.strip() for p in text.split(",")]
            user = parts[1] if len(parts) > 1 else ""
        if ip and dt and user and any(a in text.upper() for a in _ACTIVE):
            ev.append((user, dt, ip.group(0), f))
    ev.sort(key=lambda x: (x[0], x[1]))
    done = set()
    for (u1, t1, ip1, f1), (u2, t2, ip2, f2) in zip(ev, ev[1:]):
        if u1 == u2 and ip1 != ip2 and (t2 - t1).total_seconds() <= CONCURRENT_IP_WINDOW_SEC and (u1, ip1, ip2) not in done:
            done.add((u1, ip1, ip2))
            out.append(_inc("IPS", "RULE_SAME_ACCOUNT_CONCURRENT_IPS", "Account sharing or compromise", "MEDIUM",
                            "One account active from two IP addresses within minutes",
                            f"Account '{u1}' was active from {ip1} ({f1.get('locator', 'log')}) and from {ip2} "
                            f"({f2.get('locator', 'log')}) {int((t2 - t1).total_seconds())} seconds apart.",
                            [f1["id"], f2["id"]],
                            ["A VPN, proxy or mobile network changed the visible address.",
                             "Phone and laptop of the same person on different networks.",
                             "Shared credentials, or someone else using the account."]))
    return out


def detect_tower_impossible_travel(facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for leg in build_geo([f for f in facts if f.get("fact_type") == "TELECOM_CDR"]).get("legs", []):
        if not leg.get("implausible"):
            continue
        speed = f"{leg['speed_kmh']:.0f} km/h" if leg.get("speed_kmh") else "no time gap"
        out.append(_inc("TWR", "RULE_TOWER_IMPOSSIBLE_TRAVEL", "Location impossibility", "HIGH",
                        "Phone handled by towers too far apart for the time between",
                        f"Number {leg['msisdn']} moved from tower {leg['from_tower']} ({leg['from_time_ist']}) to tower {leg['to_tower']} "
                        f"({leg['to_time_ist']}): {leg['distance_km']} km in {leg['minutes']} minutes, about {speed}.",
                        [x for x in leg.get("fact_ids", []) if x],
                        ["A tower far away handled the call because of load or a coverage quirk.",
                         "A wrong or stale latitude/longitude in the call-record file.",
                         "Two different SIMs or devices were recorded under one number.",
                         "The clocks of two records are not in the same time zone."]))
    return out
