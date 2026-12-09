# Changelog

## 3.0.0
- New workbench UI (`/workbench`) and sign-in page: evidence-tent markers for proven claims, dual-pane claim/exhibit view. The previous UI stays available at `/legacy`.
- AI analyst: Ollama (local) or Claude / OpenAI-compatible / Gemini APIs. Every claim must quote an exhibit; quotes are checked mechanically against the stored file (min. length, exact case, correct exhibit). Rejected claims are shown struck through. AI queries are written to the audit log.
- Cloud AI is refused unless `LLM_ALLOW_CLOUD=true`; API keys are never logged or returned; admin can switch provider at runtime (memory only).
- Google Sign-In (ID token verified server-side, explicit e-mail/domain allow-list, re-checked on every request). Google-only mode via `CHRONOFACT_PASSWORD_LOGIN=false`.
- Production start-up validation (vault key + a sign-in method required). Dockerfile/compose rewritten (optional Ollama service), `DEPLOY.md` added.

## 2.1.0
- AES-256-GCM vault is now actually used (exhibits encrypted at rest, ledger hashes taken over plaintext, tampered ciphertext -> 409). Key mandatory in production.
- CDR tower coordinates feed the geographic-impossibility rule.
- Demo cases: real hashes/roots for the Vikram case; other 3 cases labelled SYNTHETIC ILLUSTRATION; hard-coded roots and admissibility claims removed from scripted answers.
- README walkthrough and speaker notes now match the shipped sample data; unsourced statistics replaced by placeholders.

## 2.0.0 (this hardening release)
- Auth enforced on every API route; removed hard-coded accounts/JWT secret; scrypt hashes; login lockout; PyJWT.
- Security headers + rate limiting actually registered; CORS no longer `*` with credentials.
- Upload: filename sanitisation, path confinement, size limit, no orphan files, authenticated uploader recorded.
- Audit log: genesis hash bug fixed (SQL `'0'*64` was numeric), transactional appends, append-only triggers, `/api/audit/verify`.
- Merkle tree: domain separation + odd-node promotion (RFC 6962 style); inclusion proofs re-verified for n=1..40.
- Alibi rule: assumed-timezone reference instant, forward-looking window (was missing the sample contradiction entirely).
- CDR parser keeps telecom fields; RAG endpoints share one engine and verify hits verbatim; FTS input escaped.
- Removed fabricated fallback bytes in `/inspect`; offline UI hashes with real SHA-256; login no longer trusts client-side passwords.
- Fixed ml_model <-> training_pipeline circular import; one consolidated requirements.txt; hardened Docker.
