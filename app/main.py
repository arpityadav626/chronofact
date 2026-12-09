"""
CHRONOFACT 2.0 - FastAPI backend.

Security model (v2):
  * Every /api/* route except /api/health and /api/auth/* requires a valid bearer token.
  * Evidence is written to the vault only after filename sanitisation + path confinement.
  * Audit entries are appended inside the same DB transaction as the action they describe.
  * Nothing in this module fabricates evidence: a missing exhibit is reported as an integrity problem.
"""
import csv
import hashlib
import html as _html
import io
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .core.config import (
    ALLOW_RESET, APP_NAME, APP_VERSION, BASE_DIR, CORS_ORIGINS, IS_PRODUCTION, MAX_UPLOAD_BYTES, VAULT_DIR,
)
from .core.auth import (
    authenticate_user, create_access_token, login_ip_limiter, login_throttle, user_from_token,
)
from .core import google_auth, llm
from .core.config import DEMO_MODE, GOOGLE_CLIENT_ID, PASSWORD_LOGIN_ENABLED
from .engines import ai_analyst
from .core.crypto import append_audit_entry, verify_audit_chain
from .core.database import get_db, init_db
from .core.forensic_hasher import (
    ForensicHashEngine, ForensicIntegrityViolationError, MerkleTreeEngine, verify_case_integrity,
)
from .core import vault
from .core.safety import build_fts_query, resolve_inside, sanitize_filename
from .core.security import add_security_headers, rate_limit_middleware
from .engines.entity_extractor import extract_all_entities
from .parsers.doc_text import extract_text_ex, ocr_engine
from .parsers.chat_parser import json_chat_to_text, read_text
from .engines.inconsistency import detect_inconsistencies
from .engines.ml_anomaly import ForensicLogAnomalyModel
from .engines.ml_engine import global_ml_engine
from .engines.rag_engine import RAGEngine
from .engines.timeline_engine import build_interval_timeline
from .engines.training_pipeline import TrainingPipeline
from .engines.verifier import MechanicalCitationVerifier
from .legal.bsa_certificate import generate_bsa_section_63_certificate
from .parsers.chat_parser import parse_chat_file
from .parsers.csv_log_parser import parse_csv_log_file
from .parsers.doc_text import extract_text
from .engines.geo import build_geo
from .parsers.email_parser import parse_eml_file

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("chronofact")

LOG_FACT_TYPES = ("SERVER_LOG_EVENT", "SERVER_LOG", "AUTH_EVENT", "FILE_TRANSFER")
_LOG_FACT_SQL = "SELECT * FROM extracted_facts WHERE fact_type IN ({})".format(",".join("?" * len(LOG_FACT_TYPES)))


# --------------------------------------------------------------------------- app + middleware
def _validate_production_config() -> None:
    """Fail fast in production instead of running half-configured."""
    if not IS_PRODUCTION:
        return
    problems = []
    if not vault.encryption_enabled():
        problems.append("CHRONOFACT_VAULT_KEY_B64 is not set (evidence would be stored unencrypted)")
    from .core.auth import examiners_db
    from .core import config as _cfg
    google_ok = bool(_cfg.GOOGLE_CLIENT_ID and (_cfg.ALLOWED_EMAILS or _cfg.ALLOWED_EMAIL_DOMAINS or _cfg.ADMIN_EMAILS))
    if not google_ok and not examiners_db:
        problems.append("no sign-in method: set GOOGLE_CLIENT_ID plus an allow-list, or CHRONOFACT_USER/CHRONOFACT_PASSWORD")
    if problems:
        raise RuntimeError("Refusing to start in production: " + "; ".join(problems))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _validate_production_config()
    init_db()
    logger.info("%s %s started (env=%s)", APP_NAME, APP_VERSION, "production" if IS_PRODUCTION else "development")
    yield


app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url=None if IS_PRODUCTION else "/api/docs",
    redoc_url=None if IS_PRODUCTION else "/api/redoc",
    openapi_url=None if IS_PRODUCTION else "/api/openapi.json",
)

# Same-origin by default. Cross-origin access must be opted into explicitly (CORS_ORIGINS=https://a,https://b).
# Bearer tokens travel in the Authorization header (no cookies) so credentials are not allowed cross-site.
if CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )
app.middleware("http")(rate_limit_middleware)
app.middleware("http")(add_security_headers)


# --------------------------------------------------------------------------- auth
bearer = HTTPBearer(auto_error=False)


class Token(BaseModel):
    access_token: str
    token_type: str


def require_user(credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer)) -> Dict[str, Any]:
    if not credentials:
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    user = user_from_token(credentials.credentials)
    if not user:
        raise HTTPException(401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
    return user


def require_admin(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    if not user.get("is_superuser"):
        raise HTTPException(403, "Administrator (lead examiner) role required")
    return user


@app.post("/api/auth/login", response_model=Token)
def login(request: Request, username: str = Form(...), password: str = Form(...)):
    if not PASSWORD_LOGIN_ENABLED:
        raise HTTPException(403, "Password sign-in is disabled on this server. Use Google sign-in.")
    client = request.client.host if request.client else "unknown"
    if not login_ip_limiter.is_allowed(client):
        raise HTTPException(429, "Too many login attempts. Slow down.")
    wait = login_throttle.seconds_locked(client, username)
    if wait:
        raise HTTPException(429, f"Too many failed attempts. Try again in {wait} s.", headers={"Retry-After": str(wait)})
    user = authenticate_user(username, password)
    if not user:
        login_throttle.record_failure(client, username)
        raise HTTPException(401, "Incorrect username or password", headers={"WWW-Authenticate": "Bearer"})
    login_throttle.record_success(client, username)
    return Token(access_token=create_access_token({"sub": user["username"], "role": user["role"]}), token_type="bearer")


class GoogleLoginRequest(BaseModel):
    credential: str = Field(..., min_length=20, max_length=8192)


@app.get("/api/auth/config")
def auth_config():
    """Public: tells the login screen which sign-in methods exist. Contains no secrets."""
    return {
        "google_client_id": GOOGLE_CLIENT_ID or None,
        "password_login": PASSWORD_LOGIN_ENABLED,
        "demo_mode": DEMO_MODE,
        "app": APP_NAME, "version": APP_VERSION,
    }


@app.post("/api/auth/google", response_model=Token)
def login_with_google(request: Request, body: GoogleLoginRequest):
    client = request.client.host if request.client else "unknown"
    if not login_ip_limiter.is_allowed(client):
        raise HTTPException(429, "Too many login attempts. Slow down.")
    try:
        ident = google_auth.verify_id_token(body.credential)
    except google_auth.GoogleAuthError as exc:
        raise HTTPException(401, str(exc))
    token = create_access_token({"sub": f"google:{ident['email']}", "email": ident["email"], "name": ident["name"],
                                 "role": ident["role"], "idp": "google"})
    return Token(access_token=token, token_type="bearer")


@app.post("/api/auth/verify")
def verify_token(credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer)):
    user = user_from_token(credentials.credentials) if credentials else None
    return {"valid": bool(user), "user": {"username": user["username"], "role": user["role"], "name": user.get("name", ""), "idp": user.get("idp", "password")} if user else None}


@app.get("/api/health")
def health_check():
    return {"status": "ONLINE", "app": APP_NAME, "version": APP_VERSION}


# --------------------------------------------------------------------------- static UI
STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
ASSETS_DIR = STATIC_DIR / "assets"
if ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")


@app.get("/", response_class=HTMLResponse)
@app.get("/login", response_class=HTMLResponse)
@app.get("/login.html", response_class=HTMLResponse)
def serve_login():
    path = STATIC_DIR / "login.html"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return HTMLResponse("<h1>Login page not found</h1>", status_code=404)


@app.get("/workbench", response_class=HTMLResponse)
def serve_workbench():
    path = STATIC_DIR / "workbench.html"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return HTMLResponse("<h1>Workbench page not found</h1>", status_code=404)


@app.get("/index.html", response_class=HTMLResponse)
@app.get("/legacy", response_class=HTMLResponse)
def serve_legacy_index():
    """The original (v2) single-page UI, kept as a fallback."""
    path = STATIC_DIR / "index.html"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return HTMLResponse("<h1>CHRONOFACT is running.</h1>")


@app.get("/styles.css")
def serve_styles():
    return FileResponse(STATIC_DIR / "styles.css", media_type="text/css")


@app.get("/app.js")
def serve_app_js():
    return FileResponse(STATIC_DIR / "app.js", media_type="application/javascript")


# --------------------------------------------------------------------------- protected API
protected = APIRouter(dependencies=[Depends(require_user)])


def _type_from_extension(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in (".eml", ".msg"):
        return "EMAIL"
    if ext in (".txt", ".chat"):
        return "CHAT_EXPORT"
    if ext in (".csv", ".log"):
        return "SERVER_LOG"
    return "GENERIC_DOCUMENT"


def process_evidence_ingestion(
    filename: str,
    file_bytes: bytes,
    source_description: str = "Lawfully seized evidence exhibit",
    uploaded_by: str = "examiner",
) -> Dict[str, Any]:
    original_name = "".join(ch for ch in str(filename) if ch.isprintable())[:255]
    safe_name = sanitize_filename(filename)
    evidence_id = f"EV-{uuid.uuid4().hex[:8].upper()}"
    file_path = resolve_inside(VAULT_DIR, f"{evidence_id}_{safe_name}")
    now_utc = datetime.now(timezone.utc).isoformat()
    ftype = _type_from_extension(safe_name)
    text_warning = ""

    encrypted = vault.store(file_path, evidence_id, file_bytes)  # exclusive create; AES-256-GCM when a key is set
    parse_dir = tempfile.mkdtemp(prefix="cf_parse_")
    parse_path = Path(parse_dir) / safe_name
    parse_path.write_bytes(file_bytes)  # short-lived plaintext copy for the parsers only
    if safe_name.lower().endswith(".json"):  # Telegram-style chat export: parse it as a chat so messages keep their times
        converted = json_chat_to_text(read_text(parse_path))
        if converted:
            ftype = "CHAT_EXPORT"
            parse_path = Path(parse_dir) / (Path(safe_name).stem + ".txt")
            parse_path.write_text(converted, encoding="utf-8")

    try:
        digest = ForensicHashEngine.compute_dual_hash_bytes(file_bytes, evidence_id=evidence_id, filename=safe_name)
        sha256_hash, sha3_256_hash, file_size = digest.sha256, digest.sha3_256, digest.size_bytes

        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")  # serialise writers so the audit chain cannot fork
            cursor = conn.cursor()
            cursor.execute("SELECT id, filename FROM evidence_items WHERE sha256 = ?", (sha256_hash,))
            existing = cursor.fetchone()
            if existing:
                append_audit_entry(cursor, uploaded_by, "EVIDENCE_DUPLICATE_REJECTED", existing["id"], sha256_hash,
                                   {"attempted_filename": original_name})
                result = {
                    "status": "ALREADY_INGESTED",
                    "evidence_id": existing["id"],
                    "filename": existing["filename"],
                    "sha256": sha256_hash,
                    "sha3_256": sha3_256_hash,
                    "message": f"Exhibit already exists in vault with identical SHA-256 (ID: {existing['id']})",
                }
                duplicate = True
            else:
                duplicate = False
                cursor.execute(
                    """INSERT INTO evidence_items
                       (id, filename, file_type, sha256, sha3_256, size_bytes, storage_path, source_description, uploaded_by, uploaded_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (evidence_id, safe_name, ftype, sha256_hash, sha3_256_hash, file_size, str(file_path),
                     str(source_description)[:500], str(uploaded_by), now_utc),
                )
                append_audit_entry(cursor, uploaded_by, "EVIDENCE_INGESTION_DUAL_HASH", evidence_id, sha256_hash,
                                   {"filename": safe_name, "original_filename": original_name, "file_type": ftype,
                                    "size_bytes": file_size, "sha3_256": sha3_256_hash,
                                     "source": str(source_description)[:200]})

                if ftype == "EMAIL":
                    extracted_facts = parse_eml_file(parse_path, evidence_id)["facts"]
                elif ftype == "CHAT_EXPORT":
                    extracted_facts = parse_chat_file(parse_path, evidence_id)["facts"]
                elif ftype == "SERVER_LOG":
                    extracted_facts = parse_csv_log_file(parse_path, evidence_id)["facts"]
                else:
                    raw_txt, method = extract_text_ex(safe_name, file_bytes)
                    extracted_facts = _document_facts(evidence_id, raw_txt, method, str(uploaded_by), now_utc)
                    if not extracted_facts:
                        text_warning = ("No readable text. This looks like a scan or photo and no OCR engine is installed. "
                                        "The file is stored and hashed, but ChronoFact cannot read or quote it. See DEPLOY.md, section OCR."
                                        if Path(safe_name).suffix.lower() in IMAGE_OR_PDF else "No readable text was found in this file.")

                for f in extracted_facts:
                    cursor.execute(
                        """INSERT INTO extracted_facts
                           (id, evidence_id, fact_type, locator, raw_text, actor, t_min, t_max, tz_basis, time_reliability)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (f["id"], f["evidence_id"], f["fact_type"], f["locator"], f["raw_text"], f.get("actor", ""),
                         f["t_min"], f["t_max"], f["tz_basis"], f["time_reliability"]),
                    )
                    cursor.execute(
                        "INSERT INTO facts_fts (fact_id, evidence_id, raw_text, locator) VALUES (?, ?, ?, ?)",
                        (f["id"], f["evidence_id"], f["raw_text"], f["locator"]),
                    )
                _index_entities(cursor, extracted_facts)
                result = {
                    "status": "SUCCESS",
                    "evidence_id": evidence_id,
                    "filename": safe_name,
                    "sha256": sha256_hash,
                    "sha3_256": sha3_256_hash,
                    "facts_extracted": len(extracted_facts),
                    "encrypted_at_rest": encrypted,
                    "warning": text_warning,
                }
    except BaseException:
        file_path.unlink(missing_ok=True)  # transaction rolled back -> do not leave an orphan exhibit
        raise
    finally:
        shutil.rmtree(parse_dir, ignore_errors=True)

    if duplicate:
        file_path.unlink(missing_ok=True)  # the identical exhibit is already vaulted
    else:
        recheck_inconsistencies()
    return result


IMAGE_OR_PDF = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
DOC_FACT_CAP = 3000


def _document_facts(evidence_id: str, text: str, method: str, uploader: str, now_utc: str) -> List[Dict[str, Any]]:
    """One fact per non-empty line, so search, quotes and entities point at the exact line (the old code kept 2000 characters)."""
    if not text.strip():
        return []
    ftype = "OCR_TEXT" if method == "ocr" else "DOCUMENT_ARTIFACT"
    label = "OCR line (check against the image)" if method == "ocr" else "Line"
    facts: List[Dict[str, Any]] = []
    for n, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if len(line) < 2:
            continue
        facts.append({"id": f"F-DOC-{uuid.uuid4().hex[:8]}", "evidence_id": evidence_id, "fact_type": ftype,
                      "locator": f"{label} {n}", "raw_text": line[:2000], "actor": uploader, "t_min": now_utc, "t_max": now_utc,
                      "tz_basis": "ingest_timestamp", "time_reliability": "ingest_clock"})
        if len(facts) >= DOC_FACT_CAP:
            break
    return facts


_ENT_KEYS = {"ips": "IP", "emails": "EMAIL", "urls": "URL", "files": "FILE", "phone_numbers": "PHONE", "accounts": "ACCOUNT"}


def _norm_entity(kind: str, v: str) -> str:
    v = v.strip()
    if kind == "PHONE":
        d = "".join(ch for ch in v if ch.isdigit())
        if len(d) == 12 and d.startswith("91"):
            d = d[2:]  # +91 98765 01234 and 9876501234 are the same Indian mobile number
        elif len(d) == 11 and d.startswith("0"):
            d = d[1:]
        return d
    return v.lower() if kind in ("EMAIL", "URL", "FILE") else v


def _index_entities(cursor, facts: List[Dict[str, Any]]) -> None:
    """Fill the entities tables from fact text. People come from the sender/actor of each fact."""
    for f in facts:
        found: List[tuple] = []
        ents = extract_all_entities(f.get("raw_text") or "")
        for key, kind in _ENT_KEYS.items():
            for v in ents.get(key, []):
                if isinstance(v, tuple):
                    v = v[0]
                found.append((kind, str(v)))
        actor = (f.get("actor") or "").strip()
        if actor and actor.lower() not in ("unknown", "system", "investigator", "examiner") and f.get("fact_type") in ("CHAT_MESSAGE", "CHAT_EXPORT", "EMAIL_MESSAGE", "EMAIL"):
            found.append(("PERSON", actor))
        for kind, raw in found:
            norm = _norm_entity(kind, raw)
            if not norm or len(norm) > 200:
                continue
            eid = "ENT-" + hashlib.sha1(f"{kind}|{norm}".encode()).hexdigest()[:12]
            cursor.execute("INSERT OR IGNORE INTO entities (id, entity_type, raw_value, normalized_value, first_seen_fact_id) VALUES (?,?,?,?,?)",
                           (eid, kind, raw[:200], norm, f["id"]))
            cursor.execute("INSERT INTO entity_mentions (entity_id, fact_id) VALUES (?, ?)", (eid, f["id"]))


def _backfill_entities() -> None:
    """Exhibits uploaded before entity indexing existed: build the entity tables once from stored facts."""
    with get_db() as conn:
        if conn.execute("SELECT COUNT(*) AS c FROM entities").fetchone()["c"] or not conn.execute("SELECT 1 FROM extracted_facts LIMIT 1").fetchone():
            return
        conn.execute("BEGIN IMMEDIATE")
        _index_entities(conn.cursor(), [dict(r) for r in conn.execute("SELECT * FROM extracted_facts").fetchall()])


def _compose_source(source_description: str, device_type: str, owner: str, acquisition_tool: str, notes: str) -> str:
    parts = []
    for label, val in (("device", device_type), ("owner", owner), ("tool", acquisition_tool), ("notes", notes)):
        v = " ".join(str(val or "").split())[:120]
        if v:
            parts.append(f"{label}: {v}")
    base = " ".join(str(source_description or "").split())[:100] or "Lawfully seized evidence exhibit"
    return (base + (" | " + "; ".join(parts) if parts else ""))[:500]


@protected.post("/api/upload")
async def upload_evidence(
    file: UploadFile = File(...),
    source_description: str = Form("Lawfully seized evidence exhibit"),
    device_type: str = Form(""),
    owner: str = Form(""),
    acquisition_tool: str = Form(""),
    notes: str = Form(""),
    user: Dict[str, Any] = Depends(require_user),
):
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"File exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit")
    if not content:
        raise HTTPException(400, "Empty file")
    # actor is the authenticated account - never a client-supplied name
    return await run_in_threadpool(
        process_evidence_ingestion, file.filename or "unnamed_exhibit.bin", content,
        _compose_source(source_description, device_type, owner, acquisition_tool, notes), user["username"]
    )


def recheck_inconsistencies():
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM extracted_facts")
        facts = [dict(r) for r in cursor.fetchall()]
        cursor.execute("SELECT * FROM evidence_items")
        evidence = [dict(r) for r in cursor.fetchall()]
        detected = detect_inconsistencies(facts, evidence)
        cursor.execute("DELETE FROM inconsistencies")
        for inc in detected:
            cursor.execute(
                """INSERT INTO inconsistencies (id, rule_id, category, title, description, fact_ids, benign_explanations, detected_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (inc["id"], inc["rule_id"], inc["category"], inc["title"], inc["description"],
                 json.dumps(inc["fact_ids"]), json.dumps(inc["benign_explanations"]), inc["detected_at"]),
            )


@protected.get("/api/evidence")
def list_evidence():
    with get_db() as conn:
        items = [dict(r) for r in conn.execute("SELECT * FROM evidence_items ORDER BY uploaded_at DESC").fetchall()]
    return {"evidence_items": items}


@protected.get("/api/evidence/{evidence_id}/inspect")
def inspect_evidence_file(evidence_id: str):
    with get_db() as conn:
        item = conn.execute("SELECT * FROM evidence_items WHERE id = ?", (evidence_id,)).fetchone()
    if not item:
        raise HTTPException(404, "Evidence exhibit not found")
    item = dict(item)

    file_path = Path(item["storage_path"])
    if not file_path.is_file():
        # Never substitute made-up bytes: a missing exhibit is itself a chain-of-custody failure.
        raise HTTPException(410, "Exhibit file is missing from the vault - treat as an integrity violation and escalate.")
    try:
        raw_bytes = vault.load(file_path)
    except vault.VaultError as exc:
        raise HTTPException(409, f"Exhibit cannot be decrypted/authenticated: {exc}. Treat as an integrity violation.")

    magic_hex = " ".join(f"{b:02X}" for b in raw_bytes[:8])
    anomalies: List[Dict[str, Any]] = []
    ext = Path(item["filename"]).suffix.lower().lstrip(".")
    magic_status, magic_desc = "MATCH", "Valid Plain Text (ASCII/UTF-8)"

    actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    if actual_sha256 != item["sha256"]:
        anomalies.append({
            "rule_id": "TAMPER-HASH-00", "title": "Vault file no longer matches ledger SHA-256", "severity": "CRITICAL",
            "start_byte": 0, "end_byte": max(0, len(raw_bytes) - 1),
            "explanation": f"Ledger SHA-256 {item['sha256']} != recomputed {actual_sha256}.",
        })

    if ext in ("csv", "txt", "log", "json", "eml"):
        if raw_bytes[:4] == b"PK\x03\x04":
            magic_status, magic_desc = "MISMATCH", "PK ZIP / Office OpenXML Container (50 4B 03 04)"
            anomalies.append({"rule_id": "TAMPER-MAGIC-03", "title": "Magic Byte Spoofing (ZIP Container)", "severity": "CRITICAL",
                              "start_byte": 0, "end_byte": 3,
                              "explanation": f"Exhibit extension is .{ext} but initial magic bytes match a PK ZIP container."})
        elif raw_bytes[:2] == b"MZ":
            magic_status, magic_desc = "MISMATCH", "Windows Portable Executable (4D 5A)"
            anomalies.append({"rule_id": "TAMPER-MAGIC-03", "title": "Executable Masquerading (PE Header)", "severity": "CRITICAL",
                              "start_byte": 0, "end_byte": 1, "explanation": "Exhibit header matches Windows Portable Executable (MZ)."})

    crlf = lf = cr = 0
    newline_records = []
    line_num, i, n = 1, 0, len(raw_bytes)
    while i < n:
        b = raw_bytes[i]
        if b == 0x0D:
            if i + 1 < n and raw_bytes[i + 1] == 0x0A:
                crlf += 1
                newline_records.append((i, "CRLF", line_num))
                i += 1
            else:
                cr += 1
                newline_records.append((i, "CR", line_num))
            line_num += 1
        elif b == 0x0A:
            lf += 1
            newline_records.append((i, "LF", line_num))
            line_num += 1
        i += 1

    dominant = "LF" if lf >= crlf else "CRLF"
    if lf > 0 and crlf > 0:
        for offset, nl_type, l_num in newline_records:
            if nl_type != dominant:
                anomalies.append({
                    "rule_id": "TAMPER-NEWLINE-01",
                    "title": f"Mixed Line Ending ({nl_type} vs Dominant {dominant})", "severity": "MEDIUM",
                    "start_byte": offset, "end_byte": offset + (2 if nl_type == "CRLF" else 1) - 1, "line_number": l_num,
                    "explanation": f"Non-standard newline sequence detected at Byte 0x{offset:04X} (Line {l_num}).",
                })

    pos = raw_bytes.find(b"\xE2\x80\x8B")
    while pos != -1:
        anomalies.append({"rule_id": "TAMPER-UNICODE-02", "title": "Hidden Zero-Width Space (U+200B)", "severity": "HIGH",
                          "start_byte": pos, "end_byte": pos + 2,
                          "explanation": f"Invisible Unicode Zero-Width Space (U+200B, bytes E2 80 8B) detected at Byte 0x{pos:04X}."})
        pos = raw_bytes.find(b"\xE2\x80\x8B", pos + 3)

    deduction = sum(35 if a["severity"] == "CRITICAL" else 25 if a["severity"] == "HIGH" else 15 for a in anomalies)
    total_anomalies = len(anomalies)
    return {
        "evidence_id": item["id"],
        "filename": item["filename"],
        "sha256": item["sha256"],
        "sha256_recomputed": actual_sha256,
        "hash_matches_ledger": actual_sha256 == item["sha256"],
        "size_bytes": len(raw_bytes),
        "file_type": item["file_type"],
        "magic_bytes_hex": magic_hex,
        "magic_status": magic_status,
        "magic_description": magic_desc,
        "dominant_newline": dominant,
        "newline_breakdown": {"lf": lf, "crlf": crlf, "cr": cr},
        "anomalies": anomalies[:200],
        "total_anomalies": total_anomalies,
        "integrity_score": max(0, 100 - deduction),
    }


@protected.get("/api/integrity/verify")
def api_verify_case_integrity():
    """Re-reads every vault file, recomputes both digests and the Merkle root."""
    try:
        return verify_case_integrity()
    except ForensicIntegrityViolationError as exc:
        return JSONResponse(status_code=409, content={"status": "FORENSIC_INTEGRITY_VIOLATION", "error": exc.to_dict()})


@protected.get("/api/audit/verify")
def api_verify_audit_chain():
    """Recomputes the whole hash chain of the audit log."""
    with get_db() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY seq ASC").fetchall()]
    return verify_audit_chain(rows)


@protected.get("/api/merkle")
def api_get_case_merkle_tree():
    with get_db() as conn:
        exhibits = [dict(r) for r in conn.execute(
            "SELECT id, filename, file_type, sha256, size_bytes FROM evidence_items ORDER BY uploaded_at ASC").fetchall()]
    return MerkleTreeEngine.build_merkle_tree(exhibits)


@protected.get("/api/timeline")
def get_timeline():
    with get_db() as conn:
        facts = [dict(r) for r in conn.execute("SELECT * FROM extracted_facts").fetchall()]
    return {"timeline_events": build_interval_timeline(facts)}


@protected.get("/api/inconsistencies")
def get_inconsistencies():
    recheck_inconsistencies()
    with get_db() as conn:
        raw_items = [dict(r) for r in conn.execute("SELECT * FROM inconsistencies ORDER BY detected_at DESC").fetchall()]
    with get_db() as conn:
        _ensure_case_tables(conn)
        reviews = {r["sig"]: dict(r) for r in conn.execute("SELECT * FROM conflict_reviews").fetchall()}
    for item in raw_items:
        item["fact_ids"] = json.loads(item["fact_ids"])
        item["benign_explanations"] = json.loads(item["benign_explanations"])
        item["sig"] = _conflict_sig(item)
        item["review"] = reviews.get(item["sig"])
    return {"inconsistencies": raw_items}


class QueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)


def _safe_text(p: Path, filename: str = "") -> str:
    """Readable text of an exhibit (PDF/DOCX/JSON/HTML are converted). Used by the AI AND by the citation gate."""
    try:
        data = vault.load(p)
    except vault.VaultError:
        return ""
    return extract_text(filename, data)


def _vault_text_map(with_filename: bool = False) -> Dict[str, str]:
    with get_db() as conn:
        items = [dict(r) for r in conn.execute("SELECT id, storage_path, filename FROM evidence_items").fetchall()]
    vault_map: Dict[str, str] = {}
    for ev in items:
        p = Path(ev["storage_path"])
        vault_map[ev["id"]] = _safe_text(p, ev["filename"]) if p.is_file() else ""
    return vault_map


@protected.post("/api/query")
def query_case_evidence(req: QueryRequest):
    retrieved_facts: List[Dict[str, Any]] = []
    fts_expr = build_fts_query(req.query)
    with get_db() as conn:
        if fts_expr:
            try:
                rows = conn.execute(
                    """SELECT f.* FROM facts_fts s JOIN extracted_facts f ON s.fact_id = f.id
                       WHERE facts_fts MATCH ? LIMIT 10""", (fts_expr,)).fetchall()
                retrieved_facts = [dict(r) for r in rows]
            except sqlite3.Error as exc:
                logger.warning("FTS query failed (%s) for expression %r", exc, fts_expr)
        if not retrieved_facts:
            retrieved_facts = [dict(r) for r in conn.execute(
                "SELECT * FROM extracted_facts ORDER BY t_min DESC LIMIT 6").fetchall()]
    return MechanicalCitationVerifier.answer_and_verify_query(
        query=req.query,
        evidence_vault_map=_vault_text_map(),
        stored_facts_map={f["id"]: f for f in retrieved_facts},
    )


# One shared engine: the previous code built a fresh, empty RAGEngine on every request, so
# /api/rag/index indexed a throw-away object and /api/rag/query always searched nothing.
_rag_engine = RAGEngine()


def _rebuild_rag_index() -> Dict[str, int]:
    with get_db() as conn:
        items = [dict(r) for r in conn.execute("SELECT id, storage_path, filename FROM evidence_items").fetchall()]
    documents, counter = [], 0
    for ev in items:
        p = Path(ev["storage_path"])
        if not p.is_file():
            continue
        for line_no, line in enumerate(_safe_text(p, ev["filename"]).splitlines(), start=1):
            if line.strip():
                documents.append({"id": f"CHUNK-{counter}", "text": line,
                                  "metadata": {"evidence_id": ev["id"], "filename": ev.get("filename"), "line": line_no}})
                counter += 1
    _rag_engine.indexed_docs = []
    _rag_engine.index_documents(documents)
    return {"chunks_indexed": len(documents), "exhibits": len(items)}


@protected.post("/api/rag/index")
def rag_index():
    stats = _rebuild_rag_index()
    return {"status": "SUCCESS", **stats, "method": "sentence-transformers" if _rag_engine.model is not None else "keyword-fallback"}


@protected.post("/api/rag/query")
def rag_query(req: QueryRequest):
    if not _rag_engine.indexed_docs:
        _rebuild_rag_index()
    vault_map = _vault_text_map()
    results = []
    for hit in _rag_engine.search(req.query, top_k=5):
        meta = hit.get("metadata", {})
        text = hit.get("text", "")
        results.append({
            "id": hit.get("id"),
            "text": text,
            "evidence_id": meta.get("evidence_id"),
            "line": meta.get("line"),
            "similarity": round(float(hit.get("similarity", 0)), 4),
            "verbatim_in_exhibit": bool(text) and text in vault_map.get(meta.get("evidence_id"), ""),
        })
    entities: Dict[str, List[str]] = {}
    for r in results:
        for k, v in extract_all_entities(r["text"]).items():
            entities.setdefault(k, []).extend(v)
    return {
        "query": req.query,
        "status": "SUCCESS",
        "method": "sentence-transformers" if _rag_engine.model is not None else "keyword-fallback",
        "rag_results": results,
        "entities": {k: sorted(set(v)) for k, v in entities.items()},
    }


# --------------------------------------------------------------------------- AI analyst (Ollama / API keys)
class AIRequest(BaseModel):
    evidence_ids: Optional[List[str]] = Field(default=None, max_length=200)
    question: str = Field(..., min_length=3, max_length=1000)


class AIConfigRequest(BaseModel):
    provider: str = Field(..., max_length=20)
    model: Optional[str] = Field(None, max_length=100)
    api_key: Optional[str] = Field(None, max_length=300)


def _filenames() -> Dict[str, str]:
    with get_db() as conn:
        return {r["id"]: r["filename"] for r in conn.execute("SELECT id, filename FROM evidence_items").fetchall()}


def _engine_findings() -> List[Dict[str, Any]]:
    with get_db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM inconsistencies ORDER BY detected_at DESC").fetchall()]


def _audit_ai(user: Dict[str, Any], action: str, question: str, result: Dict[str, Any]) -> None:
    try:
        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            append_audit_entry(conn.cursor(), user["username"], action,
                               hashlib.sha256(question.encode("utf-8")).hexdigest()[:16],
                               hashlib.sha256(question.encode("utf-8")).hexdigest(),
                               {"question": question[:200], "provider": result.get("provider", {}).get("provider"),
                                "model": result.get("provider", {}).get("model"),
                                "verified": result.get("verified_count"), "total": result.get("total_claims")})
    except Exception:  # auditing must never break the answer, but failures are logged loudly
        logger.exception("could not audit AI query")


def _run_ai(user: Dict[str, Any], question: str, action: str,
            evidence_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    vault_map = _vault_text_map()
    if evidence_ids:
        wanted = set(evidence_ids)
        vault_map = {k: v for k, v in vault_map.items() if k in wanted}
        if not vault_map:
            raise HTTPException(404, "None of the selected exhibits exist in this case.")
    findings = _engine_findings()
    if evidence_ids:
        # keep only rule findings whose every source fact sits in a selected exhibit (no leakage of other exhibits)
        with get_db() as conn:
            fact_ev = {r["id"]: r["evidence_id"] for r in conn.execute("SELECT id, evidence_id FROM extracted_facts").fetchall()}

        def _inside(f):
            try:
                ids = json.loads(f.get("fact_ids") or "[]")
            except (ValueError, TypeError):
                return False
            return bool(ids) and all(fact_ev.get(i) in vault_map for i in ids)
        findings = [f for f in findings if _inside(f)]
    try:
        result = ai_analyst.analyze(question, vault_map, _filenames(), findings)
    except llm.LLMError as exc:
        # Graceful degradation: keep the demo alive with the deterministic engine.
        fallback = MechanicalCitationVerifier.answer_and_verify_query(
            query=question, evidence_vault_map=vault_map, stored_facts_map={})
        return {"status": "LLM_UNAVAILABLE", "error": str(exc), "provider": llm.get_config().public(),
                "fallback": fallback, "verified_claims": [], "rejected_claims": [], "total_claims": 0,
                "verified_count": 0, "grounding_fidelity_pct": 0.0, "overall_status": "UNVERIFIED_OR_EMPTY"}
    _audit_ai(user, action, question, result)
    return result


@protected.get("/api/ai/status")
def ai_status():
    return llm.get_config().public()


@protected.post("/api/ai/ask")
def ai_ask(req: AIRequest, user: Dict[str, Any] = Depends(require_user)):
    return _run_ai(user, req.question, "AI_QUERY", req.evidence_ids)


class AISolveRequest(BaseModel):
    evidence_ids: Optional[List[str]] = Field(default=None, max_length=200)


@protected.post("/api/ai/solve")
def ai_solve(req: Optional[AISolveRequest] = None, user: Dict[str, Any] = Depends(require_user)):
    return _run_ai(user, ai_analyst.SOLVE_QUESTION, "AI_CASE_BRIEF", req.evidence_ids if req else None)


@protected.post("/api/ai/ping")
def ai_ping(user: Dict[str, Any] = Depends(require_admin)):
    return llm.ping()


@protected.post("/api/ai/config")
def ai_set_config(req: AIConfigRequest, user: Dict[str, Any] = Depends(require_admin)):
    try:
        cfg = llm.set_runtime(req.provider, req.model, req.api_key)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        append_audit_entry(conn.cursor(), user["username"], "AI_PROVIDER_CHANGED", cfg.provider, "0" * 64,
                           {"provider": cfg.provider, "model": cfg.model, "key_supplied": bool(req.api_key)})
    return cfg.public()  # the key is never echoed back


@protected.get("/api/ml/anomalies")
def get_ml_log_anomalies(contamination: float = 0.2):
    if not 0.01 <= contamination <= 0.5:
        raise HTTPException(422, "contamination must be between 0.01 and 0.5")
    with get_db() as conn:
        log_facts = [dict(r) for r in conn.execute(_LOG_FACT_SQL, LOG_FACT_TYPES).fetchall()]
        if not log_facts:
            log_facts = [dict(r) for r in conn.execute("SELECT * FROM extracted_facts").fetchall()]
    anomalies = ForensicLogAnomalyModel(contamination=contamination).fit_and_predict(log_facts)
    return {
        "status": "SUCCESS",
        "total_analyzed": len(log_facts),
        "anomalies_detected": sum(1 for a in anomalies if a["is_anomaly"]),
        "contamination": contamination,
        "note": "IsolationForest flags roughly the `contamination` fraction of ANY dataset by construction. "
                "Treat results as ranked review leads, not findings.",
        "anomalies": anomalies,
    }


@protected.get("/api/ml/status")
def get_ml_status():
    vault_map = _vault_text_map()
    global_ml_engine.index_vault(vault_map)
    vocab = len(global_ml_engine.vectorizer.vocabulary_) if global_ml_engine.vectorizer else 0
    return {
        "status": "READY",
        "algorithm": "Hybrid TF-IDF Vector Space + IsolationForest",
        "indexed_chunks": len(global_ml_engine.indexed_chunks),
        "vocabulary_features": vocab,
        "exhibits_in_vault": len(vault_map),
        "citation_gate": "ACTIVE (verbatim byte-span verification)",
        "supported_models": ["TF-IDF retrieval", "IsolationForest outlier detector", "Persistable anomaly model (ml_model.py)"],
    }


def get_log_facts_from_db() -> List[Dict[str, Any]]:
    with get_db() as conn:
        return [dict(r) for r in conn.execute(_LOG_FACT_SQL, LOG_FACT_TYPES).fetchall()]


@protected.post("/api/ml/train")
def train_anomaly_model(contamination: float = 0.15, use_synthetic_labels: bool = True):
    """Train a persistable anomaly model on ingested log facts (synthetic labels => smoke-test metrics only)."""
    if not 0.01 <= contamination <= 0.5:
        raise HTTPException(422, "contamination must be between 0.01 and 0.5")
    log_facts = get_log_facts_from_db()
    if not log_facts:
        return {"status": "INSUFFICIENT_DATA", "message": "No server log facts available for training. Upload server logs first."}
    pipeline = TrainingPipeline()
    report = (pipeline.train_with_synthetic_labels(log_facts, contamination=contamination)
              if use_synthetic_labels else pipeline.train(log_facts, contamination=contamination))
    return {
        "status": "TRAINING_COMPLETE",
        "model_id": report["model_id"],
        "n_training_samples": report["n_training_samples"],
        "evaluation_metrics": report.get("evaluation_metrics", {}),
        "evaluation_note": "Metrics computed against synthetic labels are NOT real-world accuracy." if use_synthetic_labels else "",
        "artifacts": report["artifacts"],
    }


@protected.get("/api/ml/models")
def list_trained_models():
    return {"models": TrainingPipeline().list_models(), "status": "SUCCESS"}


@protected.post("/api/ml/retrain-on-demand")
def retrain_on_demand():
    if len(get_log_facts_from_db()) < 4:
        return {"status": "INSUFFICIENT_DATA", "min_facts_needed": 4}
    return train_anomaly_model()


def _load_model_by_id(model_id: str):
    from .engines.ml_model import ForensicAnomalyModel
    pipeline = TrainingPipeline()
    target = next((m for m in pipeline.list_models() if m["model_id"] == model_id), None)
    if not target:
        return None, None
    return ForensicAnomalyModel(model_path=str(Path(pipeline.models_dir) / target["manifest_path"])), target


@protected.get("/api/ml/model/{model_id}/predict")
def predict_with_model(model_id: str, evidence_id: Optional[str] = None):
    model, _ = _load_model_by_id(model_id)
    if model is None:
        return {"status": "MODEL_NOT_FOUND", "model_id": model_id}
    anomalies = model.predict(get_log_facts_from_db())
    return {"status": "SUCCESS", "model_id": model_id,
            "anomalies_detected": sum(1 for a in anomalies if a["is_anomaly"]), "anomalies": anomalies[:20]}


@protected.get("/api/ml/model/{model_id}")
def get_model_status(model_id: str):
    try:
        model, target = _load_model_by_id(model_id)
        if model is None:
            return {"status": "MODEL_NOT_FOUND", "model_id": model_id}
        return {"status": "READY", "model_status": model.get_status(), "artifacts": target}
    except Exception as exc:
        logger.exception("model load failed")
        return {"status": "MODEL_LOAD_ERROR", "model_id": model_id, "error": str(exc)}


@protected.get("/api/certificate/bsa63")
def get_bsa_certificate(
    case_no: Optional[str] = None,
    investigator: Optional[str] = None,
    designation: Optional[str] = None,
    agency: Optional[str] = None,
    user: Dict[str, Any] = Depends(require_user),
):
    """Generates an UNSIGNED DRAFT. Part A and Part B must be signed by the named human persons."""
    with get_db() as conn:
        evidence = [dict(r) for r in conn.execute("SELECT * FROM evidence_items").fetchall()]
        audit_chain = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY seq ASC").fetchall()]
        ci = _case_info(conn)
    cert = generate_bsa_section_63_certificate(
        case_number=case_no or ci["case_number"] or "[CASE NUMBER - TO BE FILLED]",
        investigator_name=investigator or ci["investigator"] or "[NAME OF CERTIFYING OFFICER]",
        investigator_designation=designation or ci["designation"] or "[DESIGNATION]",
        organization=agency or ci["agency"] or "[AGENCY / LABORATORY]",
        evidence_items=evidence, audit_chain=audit_chain,
        seizure_location=ci["place_of_examination"] or None,
    )
    cert["status"] = "DRAFT_UNSIGNED - not valid until signed by the certifying officer (Part A) and expert (Part B)"
    cert["generated_by_account"] = user["username"]
    cert["audit_chain_check"] = verify_audit_chain(audit_chain)["status"]
    return cert


SAMPLE_FILES = {
    "confidential_leak.eml": (
        "From: vikram.malhotra@techcorp.in\n"
        "To: external.contact@protonmail.com\n"
        "Subject: Leaked Q3 Financial Model and Database Credentials\n"
        "Date: Fri, 12 Sep 2025 15:30:00 +0530\n"
        "Message-ID: <leak-8921-techcorp@corp>\n\n"
        "Attached is the unreleased patent draft and SQL credentials for production.\n"
        "Please confirm receipt and deposit the agreed consultation fee.\n"
    ),
    "whatsapp_chat.txt": (
        "[12/09/2025, 15:20:10] Team Lead: Vikram are you available on Slack for urgent sync?\n"
        "[12/09/2025, 15:25:40] Vikram Malhotra: Sir I am suffering from high fever, I am asleep in bed and completely offline till tomorrow morning.\n"
        "[12/09/2025, 15:26:00] Team Lead: Ok take rest.\n"
    ),
    "server_access.csv": (
        "timestamp,user,ip_address,action,status\n"
        "2025-09-12T15:24:10+05:30,vikram.malhotra,192.168.1.105,LOGIN,OK\n"
        "2025-09-12T15:28:45+05:30,vikram.malhotra,192.168.1.105,DOWNLOAD_FILE,CONFIDENTIAL_Q3_FINANCIALS.XLSX\n"
        "2025-09-12T15:31:00+05:30,vikram.malhotra,192.168.1.105,EXPORT_PATENT_DRAFT,OK\n"
    ),
    "telecom_cdr_tower.csv": (
        "timestamp,msisdn,cell_tower_id,azimuth,latitude,longitude,duration_sec\n"
        "2025-09-12T14:10:05+05:30,+91-9876543210,GGN-C-112,240,28.4595,77.0266,120\n"
        "2025-09-12T15:27:12+05:30,+91-9876543210,DEL-S-041,120,28.5355,77.2732,45\n"
        "2025-09-12T16:02:40+05:30,+91-9876543210,DEL-S-041,120,28.5355,77.2732,30\n"
    ),
}


@protected.post("/api/load-sample")
def load_sample_case(user: Dict[str, Any] = Depends(require_user)):
    sample_dir = BASE_DIR / "sample_evidence" / "case_01"
    sample_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for name, content in SAMPLE_FILES.items():
        path = sample_dir / name
        if not path.exists():  # never overwrite the repository's own sample files
            path.write_text(content, encoding="utf-8")
        results.append(process_evidence_ingestion(
            filename=name, file_bytes=path.read_bytes(),
            source_description=f"Synthetic sample exhibit ({name})", uploaded_by=user["username"]))
    return {"status": "SAMPLE_CASE_LOADED", "synthetic": True, "ingested": results}


@protected.get("/api/evidence/{evidence_id}/hex")
def evidence_hex(evidence_id: str, offset: int = 0, length: int = 512):
    """Hex dump window of the ORIGINAL bytes (decrypted from the vault, read-only)."""
    length = max(16, min(length, 4096))
    offset = max(0, offset)
    with get_db() as conn:
        item = conn.execute("SELECT storage_path, size_bytes FROM evidence_items WHERE id = ?", (evidence_id,)).fetchone()
    if not item:
        raise HTTPException(404, "Evidence exhibit not found")
    path = Path(item["storage_path"])
    if not path.is_file():
        raise HTTPException(410, "Exhibit file is missing from the vault - treat as an integrity violation.")
    try:
        raw = vault.load(path)
    except vault.VaultError as exc:
        raise HTTPException(500, f"Vault read failed: {exc}")
    chunk = raw[offset:offset + length]
    rows = []
    for i in range(0, len(chunk), 16):
        part = chunk[i:i + 16]
        rows.append({"offset": offset + i, "hex": " ".join(f"{b:02x}" for b in part),
                     "ascii": "".join(chr(b) if 32 <= b < 127 else "." for b in part)})
    return {"evidence_id": evidence_id, "total_bytes": len(raw), "offset": offset, "rows": rows}


@protected.get("/api/geo")
def geo_points():
    with get_db() as conn:
        facts = [dict(r) for r in conn.execute("SELECT * FROM extracted_facts WHERE fact_type = 'TELECOM_CDR'").fetchall()]
    return build_geo(facts)


@protected.get("/api/ocr/status")
def ocr_status():
    return {"engine": ocr_engine()}


@protected.get("/api/graph")
def link_graph():
    """Which entities appear in which exhibits (bipartite), and which entities share a fact with each other."""
    _backfill_entities()
    with get_db() as conn:
        ex = {r["id"]: r["filename"] for r in conn.execute("SELECT id, filename FROM evidence_items").fetchall()}
        rows = [dict(r) for r in conn.execute(
            """SELECT e.id AS eid, e.entity_type AS kind, e.raw_value AS label, f.evidence_id AS xid, f.id AS fid
               FROM entity_mentions m JOIN entities e ON e.id = m.entity_id JOIN extracted_facts f ON f.id = m.fact_id""").fetchall()]
    ents: Dict[str, Dict[str, Any]] = {}
    pair: Dict[tuple, int] = {}
    by_fact: Dict[str, set] = {}
    for r in rows:
        e = ents.setdefault(r["eid"], {"id": r["eid"], "kind": r["kind"], "label": r["label"], "exhibits": {}, "mentions": 0})
        e["exhibits"][r["xid"]] = e["exhibits"].get(r["xid"], 0) + 1
        e["mentions"] += 1
        by_fact.setdefault(r["fid"], set()).add(r["eid"])
    for s in by_fact.values():
        s = sorted(s)
        for i in range(len(s)):
            for j in range(i + 1, len(s)):
                pair[(s[i], s[j])] = pair.get((s[i], s[j]), 0) + 1
    nodes = sorted(ents.values(), key=lambda e: (-len(e["exhibits"]), -e["mentions"]))[:60]
    keep = {n["id"] for n in nodes}
    links = [{"a": a, "b": b, "weight": w, "a_label": ents[a]["label"], "b_label": ents[b]["label"]}
             for (a, b), w in sorted(pair.items(), key=lambda kv: -kv[1]) if a in keep and b in keep][:80]
    return {"exhibits": [{"id": k, "filename": v} for k, v in ex.items()],
            "entities": [{**n, "exhibit_count": len(n["exhibits"])} for n in nodes], "links": links,
            "note": "A shared value only means the same address, number or name appears in both places. It does not show who used it."}


@protected.get("/api/entities")
def list_entities():
    _backfill_entities()
    with get_db() as conn:
        rows = [dict(r) for r in conn.execute(
            """SELECT e.id, e.entity_type, e.raw_value, e.normalized_value, COUNT(m.id) AS mentions
               FROM entities e LEFT JOIN entity_mentions m ON m.entity_id = e.id
               GROUP BY e.id ORDER BY mentions DESC, e.entity_type LIMIT 500""").fetchall()]
    return {"entities": rows}


def _csv_bytes(header: List[str], rows: List[List[Any]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        # neutralise spreadsheet formula injection in exported cells
        w.writerow([("'" + c) if isinstance(c, str) and c[:1] in ("=", "+", "-", "@") else c for c in r])
    return buf.getvalue().encode("utf-8-sig")


@protected.get("/api/dossier")
def court_dossier(user: Dict[str, Any] = Depends(require_user)):
    """One ZIP for the court file: manifest, timeline, conflicts briefing, audit log, UNSIGNED BSA s.63 draft, Merkle root."""
    with get_db() as conn:
        evidence = [dict(r) for r in conn.execute("SELECT * FROM evidence_items ORDER BY uploaded_at ASC").fetchall()]
        facts = [dict(r) for r in conn.execute("SELECT * FROM extracted_facts").fetchall()]
        audit = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY seq ASC").fetchall()]
        conflicts = [dict(r) for r in conn.execute("SELECT * FROM inconsistencies ORDER BY detected_at DESC").fetchall()]
        _ensure_case_tables(conn)
        ci = _case_info(conn)
        reviews = {r["sig"]: dict(r) for r in conn.execute("SELECT * FROM conflict_reviews").fetchall()}
    timeline = build_interval_timeline(facts)
    merkle = MerkleTreeEngine.build_merkle_tree(
        [{k: e[k] for k in ("id", "filename", "file_type", "sha256", "size_bytes")} for e in evidence])
    cert = generate_bsa_section_63_certificate(
        case_number=ci["case_number"] or "[CASE NUMBER - TO BE FILLED]",
        investigator_name=ci["investigator"] or "[NAME OF CERTIFYING OFFICER]",
        investigator_designation=ci["designation"] or "[DESIGNATION]",
        organization=ci["agency"] or "[AGENCY / LABORATORY]",
        evidence_items=evidence, audit_chain=audit, seizure_location=ci["place_of_examination"] or None)
    cert["status"] = "DRAFT_UNSIGNED - not valid until signed by the certifying officer and expert"
    chain = verify_audit_chain(audit)
    briefing = ["CHRONOFACT - CONFLICTS BRIEFING (leads for human review, not findings)", ""]
    for c in conflicts:
        briefing.append(f"[{c.get('category') or c.get('rule_id')}] {c.get('title')}")
        briefing.append(f"  {c.get('description')}")
        rv = reviews.get(_conflict_sig(c))
        briefing.append(f"  EXAMINER REVIEW: {rv['status'].upper()} by {rv['reviewer']} - {rv['note']}" if rv
                        else "  EXAMINER REVIEW: not yet reviewed")
        try:
            for b in json.loads(c.get("benign_explanations") or "[]"):
                briefing.append(f"  - possible innocent explanation: {b}")
        except (ValueError, TypeError):
            pass
        briefing.append("")
    if not conflicts:
        briefing.append("No conflicts detected.")
    readme = (
        "ChronoFact court dossier\n"
        f"Case: {ci['case_number'] or '[not set]'} {ci['case_title']}\n"
        f"Generated by account: {user['username']}\n"
        f"Exhibits: {len(evidence)}   Merkle root: {merkle.get('case_merkle_root')}\n"
        f"Audit chain: {chain.get('status')} ({len(audit)} entries)\n\n"
        "The BSA s.63 certificate is an UNSIGNED DRAFT. Part A/B must be signed by the named human persons.\n"
        "Verify exhibits by recomputing SHA-256 / SHA3-256 of the original files against manifest.csv.\n")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", readme)
        z.writestr("manifest.csv", _csv_bytes(
            ["id", "filename", "type", "size_bytes", "sha256", "sha3_256", "source", "uploaded_by", "uploaded_at"],
            [[e["id"], e["filename"], e["file_type"], e["size_bytes"], e["sha256"], e.get("sha3_256", ""),
              e.get("source_description", ""), e["uploaded_by"], e["uploaded_at"]] for e in evidence]))
        z.writestr("timeline.csv", _csv_bytes(
            ["time_ist", "actor", "type", "evidence_id", "content", "uncertainty"],
            [[t.get("t_min_display_ist", ""), t.get("actor", ""), t.get("fact_type", ""), t.get("evidence_id", ""),
              t.get("content", ""), t.get("uncertainty_label", "")] for t in timeline]))
        z.writestr("conflicts_briefing.txt", "\n".join(briefing))
        z.writestr("audit_log.csv", _csv_bytes(
            ["seq", "timestamp", "actor", "action", "target_id", "prev_hash", "entry_hash"],
            [[a["seq"], a["timestamp"], a["actor"], a["action"], a["target_id"], a["prev_hash"], a["entry_hash"]]
             for a in audit]))
        z.writestr("bsa63_certificate_DRAFT.json", json.dumps(cert, indent=2, default=str))
        z.writestr("merkle.json", json.dumps(merkle, indent=2, default=str))
        z.writestr("case_details.json", json.dumps(ci, indent=2))
    return Response(out.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="chronofact-dossier.zip"'})


@protected.post("/api/reset")
def reset_case_vault(confirm: str = "", user: Dict[str, Any] = Depends(require_admin)):
    """Demo helper. Clears case data but KEEPS the append-only audit log and records the reset in it."""
    if not ALLOW_RESET:
        raise HTTPException(403, "Reset is disabled in this environment (CHRONOFACT_ALLOW_RESET=false).")
    if confirm != "RESET":
        raise HTTPException(400, "Pass confirm=RESET to proceed. This deletes all exhibits from the vault.")
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        rows = [dict(r) for r in cur.execute("SELECT id, storage_path FROM evidence_items").fetchall()]
        _ensure_case_tables(conn)
        for table in ("case_info", "conflict_reviews", "entity_mentions", "entities", "extracted_facts", "facts_fts", "inconsistencies", "evidence_items"):
            cur.execute(f"DELETE FROM {table}")
        append_audit_entry(cur, user["username"], "CASE_RESET", "CASE", "0" * 64, {"exhibits_removed": len(rows)})
    for r in rows:
        p = Path(r["storage_path"]).resolve()
        if p.parent == VAULT_DIR.resolve():
            p.unlink(missing_ok=True)
    return {"status": "SUCCESS", "message": "Case vault reset. Audit log preserved.", "exhibits_removed": len(rows)}


# --------------------------------------------------------------------------- case details, search, review, report
CASE_FIELDS = ("case_number", "case_title", "investigator", "designation", "agency", "place_of_examination")


def _ensure_case_tables(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS case_info (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
    conn.execute("""CREATE TABLE IF NOT EXISTS conflict_reviews (
        sig TEXT PRIMARY KEY, status TEXT NOT NULL, note TEXT NOT NULL, reviewer TEXT NOT NULL, reviewed_at TEXT NOT NULL)""")


def _case_info(conn) -> Dict[str, str]:
    _ensure_case_tables(conn)
    got = {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM case_info").fetchall()}
    return {k: got.get(k, "") for k in CASE_FIELDS}


def _conflict_sig(c: Dict[str, Any]) -> str:
    """Stable id of a conflict across re-detections (the row id is random each time rules re-run)."""
    ids = c.get("fact_ids") or []
    if isinstance(ids, str):
        try:
            ids = json.loads(ids)
        except ValueError:
            ids = []
    return hashlib.sha256((str(c.get("rule_id")) + "|" + ",".join(sorted(map(str, ids))) + "|" + str(c.get("description") or "")).encode()).hexdigest()[:20]


class CaseInfoIn(BaseModel):
    case_number: str = Field("", max_length=120)
    case_title: str = Field("", max_length=200)
    investigator: str = Field("", max_length=120)
    designation: str = Field("", max_length=160)
    agency: str = Field("", max_length=200)
    place_of_examination: str = Field("", max_length=200)


@protected.get("/api/case")
def get_case_info():
    with get_db() as conn:
        return _case_info(conn)


@protected.put("/api/case")
def put_case_info(body: CaseInfoIn, user: Dict[str, Any] = Depends(require_admin)):
    vals = {k: getattr(body, k).strip() for k in CASE_FIELDS}
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_case_tables(conn)
        cur = conn.cursor()
        for k, v in vals.items():
            cur.execute("INSERT INTO case_info (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, v))
        append_audit_entry(cur, user["username"], "CASE_INFO_UPDATED", "CASE",
                           hashlib.sha256(json.dumps(vals, sort_keys=True).encode()).hexdigest(), {"fields": list(vals)})
    return vals


@protected.get("/api/search")
def search_case(q: str = "", user: Dict[str, Any] = Depends(require_user)):
    q = q.strip()[:200]
    if len(q) < 2:
        return {"query": q, "hits": []}
    expr = build_fts_query(q)
    hits: List[Dict[str, Any]] = []
    with get_db() as conn:
        if expr:
            try:
                rows = conn.execute(
                    """SELECT f.id, f.evidence_id, f.locator, f.raw_text, f.actor, f.t_min, e.filename
                       FROM facts_fts s JOIN extracted_facts f ON s.fact_id = f.id
                       LEFT JOIN evidence_items e ON e.id = f.evidence_id
                       WHERE facts_fts MATCH ? LIMIT 60""", (expr,)).fetchall()
                hits = [dict(r) for r in rows]
            except sqlite3.Error as exc:
                logger.warning("search failed (%s) for %r", exc, expr)
    return {"query": q, "hits": hits}


class ReviewIn(BaseModel):
    sig: str = Field(..., min_length=8, max_length=64)
    status: str = Field(..., pattern="^(confirmed|dismissed|follow_up)$")
    note: str = Field("", max_length=500)


@protected.post("/api/conflicts/review")
def review_conflict(body: ReviewIn, user: Dict[str, Any] = Depends(require_user)):
    if body.status in ("confirmed", "dismissed") and len(body.note.strip()) < 5:
        raise HTTPException(400, "Write a short reason (at least 5 characters) so the review can be explained later.")
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_case_tables(conn)
        cur = conn.cursor()
        cur.execute("""INSERT INTO conflict_reviews (sig, status, note, reviewer, reviewed_at) VALUES (?,?,?,?,?)
                       ON CONFLICT(sig) DO UPDATE SET status=excluded.status, note=excluded.note,
                       reviewer=excluded.reviewer, reviewed_at=excluded.reviewed_at""",
                    (body.sig, body.status, body.note.strip(), user["username"], now))
        append_audit_entry(cur, user["username"], "CONFLICT_REVIEWED", body.sig,
                           hashlib.sha256(body.note.encode()).hexdigest(), {"status": body.status})
    return {"sig": body.sig, "status": body.status, "note": body.note.strip(), "reviewer": user["username"], "reviewed_at": now}


@protected.get("/api/report", response_class=HTMLResponse)
def printable_report(user: Dict[str, Any] = Depends(require_user)):
    """A single self-contained HTML page. Open it, then Print > Save as PDF."""
    e = _html.escape
    with get_db() as conn:
        evidence = [dict(r) for r in conn.execute("SELECT * FROM evidence_items ORDER BY uploaded_at ASC").fetchall()]
        facts = [dict(r) for r in conn.execute("SELECT * FROM extracted_facts").fetchall()]
        audit = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY seq ASC").fetchall()]
        _ensure_case_tables(conn)
        ci = _case_info(conn)
        reviews = {r["sig"]: dict(r) for r in conn.execute("SELECT * FROM conflict_reviews").fetchall()}
    recheck_inconsistencies()
    with get_db() as conn:
        conflicts = [dict(r) for r in conn.execute("SELECT * FROM inconsistencies ORDER BY detected_at DESC").fetchall()]
    names = {x["id"]: x["filename"] for x in evidence}
    timeline = sorted(build_interval_timeline(facts), key=lambda t: str(t.get("t_min")))
    merkle = MerkleTreeEngine.build_merkle_tree(
        [{k: x[k] for k in ("id", "filename", "file_type", "sha256", "size_bytes")} for x in evidence])
    chain = verify_audit_chain(audit)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    def row(*cells, th=False):
        t = "th" if th else "td"
        return "<tr>" + "".join(f"<{t}>{c}</{t}>" for c in cells) + "</tr>"
    ex = "".join(row(e(x["filename"]), e(x["file_type"]), x["size_bytes"], f"<code>{e(x['sha256'])}</code>",
                     e(x.get("source_description") or ""), e(x["uploaded_at"][:19])) for x in evidence)
    cf = ""
    for c in conflicts:
        rv = reviews.get(_conflict_sig(c))
        st = f"<b>{e(rv['status'].replace('_', ' '))}</b> by {e(rv['reviewer'])}: {e(rv['note'])}" if rv else "<i>not yet reviewed</i>"
        cf += f"<div class='c'><b>{e(c.get('title') or '')}</b><p>{e(c.get('description') or '')}</p><p class='r'>Examiner review: {st}</p></div>"
    tl = "".join(row(e(t.get("t_min_display_ist") or str(t.get("t_min"))), e(t.get("actor") or ""),
                     e(names.get(t.get("evidence_id"), "")), e((t.get("content") or t.get("raw_text") or "")[:240]))
                 for t in timeline[:300])
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>ChronoFact case report</title>
<style>body{{font:13px/1.5 'IBM Plex Sans',Segoe UI,Arial,sans-serif;color:#111827;max-width:900px;margin:2rem auto;padding:0 1rem}}
h1{{font-size:22px;margin:0}}h2{{font-size:15px;border-bottom:1px solid #DCE0E5;padding-bottom:4px;margin-top:1.6rem}}
table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #DCE0E5;padding:4px 6px;text-align:left;vertical-align:top;font-size:12px}}
th{{background:#F4F5F7}}code{{font-size:10.5px;word-break:break-all}}.c{{border:1px solid #DCE0E5;padding:6px 10px;margin:6px 0;border-radius:4px}}
.r{{color:#374151}}.sig{{margin-top:2.5rem;display:flex;gap:3rem}}.sig div{{flex:1;border-top:1px solid #111827;padding-top:4px}}
.note{{background:#FFFBEB;border:1px solid #92400E;padding:6px 10px;border-radius:4px}}@media print{{body{{margin:0}}}}</style></head><body>
<h1>{e(ci['case_title'] or 'Digital evidence examination report')}</h1>
<p>Case: <b>{e(ci['case_number'] or '[not set]')}</b> &middot; Examiner: {e(ci['investigator'] or '[not set]')} {e(ci['designation'])} &middot; {e(ci['agency'])}<br>
Place of examination: {e(ci['place_of_examination'] or '[not set]')} &middot; Generated {now} by {e(user['username'])} with ChronoFact</p>
<p class="note">Leads for human review. Conflicts and AI output are not findings of guilt. Time zones missing from a source are assumed to be IST (+05:30). Tower locations show signal coverage, not a person's exact position.</p>
<h2>1. Exhibits ({len(evidence)})</h2><table>{row('File','Type','Bytes','SHA-256','Source','Uploaded (UTC)',th=True)}{ex}</table>
<p>Merkle root of all exhibits: <code>{e(str(merkle.get('case_merkle_root')))}</code><br>Audit chain: <b>{e(str(chain.get('status')))}</b> ({len(audit)} entries)</p>
<h2>2. Conflicts between exhibits ({len(conflicts)})</h2>{cf or '<p>No conflicts were flagged by the rules.</p>'}
<h2>3. Timeline ({len(timeline)} events{', first 300 shown' if len(timeline) > 300 else ''})</h2><table>{row('Time (IST)','Person','Exhibit','Content',th=True)}{tl}</table>
<div class="sig"><div>Examiner signature, name and date</div><div>Reviewer signature, name and date</div></div></body></html>"""
    return HTMLResponse(page)


app.include_router(protected)
