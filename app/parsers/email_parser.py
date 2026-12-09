import email
import re
from email import policy
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, Any, List
import uuid

def parse_eml_file(file_path: Path, evidence_id: str) -> Dict[str, Any]:
    """
    Parses an RFC 822 / MIME .eml email file.
    Extracts headers, body text, received hops, and creates interval timestamps.
    """
    with open(file_path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=policy.default)
        
    date_header = msg.get("Date")
    from_header = msg.get("From", "")
    to_header = msg.get("To", "")
    subject_header = msg.get("Subject", "")
    message_id = msg.get("Message-ID", "")
    
    # Process timestamp & determine interval
    tz_basis = "explicit_offset"
    reliability = "server_and_client_headers"
    
    if date_header:
        try:
            dt = parsedate_to_datetime(date_header)
            # Normalize to UTC
            utc_dt = dt.astimezone(timezone.utc)
            t_min = utc_dt.isoformat()
            t_max = utc_dt.isoformat()
        except Exception:
            # Fallback if unparseable date
            t_min = "1970-01-01T00:00:00Z"
            t_max = "9999-12-31T23:59:59Z"
            tz_basis = "unparseable_date"
    else:
        t_min = "1970-01-01T00:00:00Z"
        t_max = "9999-12-31T23:59:59Z"
        tz_basis = "missing_date"

    # Plain-text body (falls back to HTML text) and a list of attachments. Never crashes on odd MIME parts.
    body_text, attachments = "", []
    parts = list(msg.walk()) if msg.is_multipart() else [msg]
    for part in parts:
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        fname = part.get_filename()
        if fname or "attachment" in str(part.get("Content-Disposition")):
            try:
                size = len(part.get_payload(decode=True) or b"")
            except Exception:
                size = 0
            attachments.append(f"{fname or 'unnamed'} ({ctype}, {size} bytes)")
            continue
        if ctype in ("text/plain", "text/html"):
            try:
                payload = part.get_payload(decode=True) or b""
                txt = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
            except Exception:
                txt = ""
            if ctype == "text/html":
                txt = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", "", txt))
                if body_text.strip():
                    continue
            body_text += txt + "\n"

    # Received chain (vital for spoofing & skew detection)
    received_headers = msg.get_all("Received", [])
    
    facts = []
    # Primary email fact
    fact_id = f"F-EML-{uuid.uuid4().hex[:8]}"
    summary_text = f"Email from '{from_header}' to '{to_header}' | Subject: '{subject_header}' | Body: {body_text.strip()[:300]}"
    
    facts.append({
        "id": fact_id,
        "evidence_id": evidence_id,
        "fact_type": "EMAIL_MESSAGE",
        "locator": f"Message-ID: {message_id}",
        "raw_text": (f"From: {from_header}\nTo: {to_header}\n" + (f"Cc: {msg.get('Cc')}\n" if msg.get("Cc") else "") +
                     f"Subject: {subject_header}\nDate: {date_header}\n" +
                     (("Attachments: " + "; ".join(attachments) + "\n") if attachments else "") + f"\n{body_text.strip()}"),
        "actor": from_header,
        "t_min": t_min,
        "t_max": t_max,
        "tz_basis": tz_basis,
        "time_reliability": reliability
    })

    return {
        "headers": {
            "Date": date_header,
            "From": from_header,
            "To": to_header,
            "Subject": subject_header,
            "Message-ID": message_id,
            "Received_Count": len(received_headers)
        },
        "facts": facts,
        "raw_body": body_text
    }
