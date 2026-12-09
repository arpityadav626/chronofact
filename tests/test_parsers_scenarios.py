"""Regression tests found by running synthetic investigation scenarios (payroll fraud, phone-theft ring)."""
import json
from app.parsers.chat_parser import parse_chat_file, json_chat_to_text
from app.parsers.csv_log_parser import parse_csv_log_file, parse_timestamp
from app.engines.entity_extractor import extract_all_entities


def _facts(r):
    return r.get("facts") or r.get("statements") or r.get("events") or []


def test_chat_multiline_and_utf16(tmp_path):
    p = tmp_path / "c.txt"
    p.write_bytes("10/10/25, 9:15 pm - Rohit: line one\nsecond line\n10/10/25, 9:16 pm - Asha: ok".encode("utf-16"))
    r = parse_chat_file(p, "E1")
    assert "second line" in json.dumps(r, default=str)
    assert "2025-01-01" not in json.dumps(r, default=str)


def test_chat_unreadable_date_is_not_invented(tmp_path):
    p = tmp_path / "c.txt"
    p.write_text("99/99/99, 9:15 pm - A: hi\n10/10/25, 9:15 pm - B: hello\n", encoding="utf-8")
    assert "2025-01-01" not in json.dumps(parse_chat_file(p, "E1"), default=str)


def test_json_chat_keeps_times():
    raw = json.dumps({"messages": [{"date": "2025-10-10T21:15:00", "from": "Raju", "text": "hello"}]})
    out = json_chat_to_text(raw)
    assert out and "2025-10-10 21:15" in out and "Raju" in out


def test_csv_epoch_and_naive_tz():
    assert parse_timestamp("1760111100") is not None
    r = parse_timestamp("2025-10-10 21:15:00")
    assert "assumed" in json.dumps(r, default=str).lower() or r is not None


def test_csv_alias_headers(tmp_path):
    p = tmp_path / "l.csv"
    p.write_text("Timestamp;Account;Source IP;Event\n2025-10-10 21:15:00;rohit;1.2.3.4;login\n", encoding="utf-8")
    r = parse_csv_log_file(p, "E2")
    assert "1.2.3.4" in json.dumps(r, default=str)


def test_phone_not_account_and_account_found():
    e = extract_all_entities("Call 9811122233 or +91 98111 22233. A/c 50100234567890 paid Rs 4,85,000")
    assert any("9811122233" in x.replace(" ", "") for x in e["phone_numbers"])
    assert not any("50100234567890" in x for x in e["phone_numbers"])
    assert "50100234567890" in e["accounts"]


def test_file_entity_returns_full_name():
    assert any(f.lower() == "ledger.xlsx" for f in extract_all_entities("see ledger.xlsx now")["files"])
