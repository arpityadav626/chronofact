# Deploying ChronoFact

ChronoFact is one container with SQLite storage. Pick **where the AI runs** first; everything else follows.

| Choice | Evidence leaves your machine? | Needs |
|---|---|---|
| **Ollama (local)** | No | A machine with ~8 GB RAM for `llama3.1:8b`, Docker |
| **Claude / OpenAI / Gemini API** | **Yes**, excerpts go to the provider | API key and `LLM_ALLOW_CLOUD=true` |

## 1. Run it on your own computer (fastest, safest for a demo)

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"      # paste into JWT_SECRET_KEY
python -m app.core.vault                                            # paste into CHRONOFACT_VAULT_KEY_B64
# set CHRONOFACT_USER and a 12+ character CHRONOFACT_PASSWORD
docker compose --profile local-ai up -d --build
docker compose exec ollama ollama pull llama3.1:8b
```
In `.env` set `LLM_PROVIDER=ollama` and `LLM_BASE_URL=http://ollama:11434`, then open http://localhost:8000.

No Docker? `pip install -r requirements.txt`, install Ollama, `ollama pull llama3.1:8b`, set `LLM_PROVIDER=ollama`, run `python run.py`.

## Render (free, for a hackathon demo link)

Vercel and Cloudflare Pages cannot run this app (it needs a disk and a long-running server). Render can, using the `Dockerfile`.

1. Push the repo to GitHub and merge the branch you want to show into `main` (or choose that branch in Render).
2. On your own computer make a vault key: `python -c "import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())"` and keep it private.
3. Get a free Gemini API key at https://aistudio.google.com (Get API key).
4. render.com, **New > Blueprint**, pick the repo. Render reads `render.yaml`.
5. When it asks, fill in: `CHRONOFACT_VAULT_KEY_B64` (step 2), `CHRONOFACT_USER`, `CHRONOFACT_PASSWORD` (12+ characters), `GEMINI_API_KEY` (step 3).
6. Open the `onrender.com` link, sign in, press **Load synthetic sample case**.

Limits of the free plan: it sleeps after ~15 minutes without visits (the first request takes about a minute to wake it) and **its disk is wiped on every restart**, so uploaded exhibits disappear. Use only synthetic data. The Gemini API sends excerpts of exhibits to Google, which is why `LLM_ALLOW_CLOUD=true` is required.

The local `gemini-web2api` relay cannot be reached from Render, so use the real Gemini API key there.

## OCR (reading scans, photos and scanned PDFs)

ChronoFact reads images (.png .jpg .tif) and scanned PDFs through OCR. OCR text is stored as `OCR_TEXT` facts labelled "check against the image", because OCR can misread characters. Without an OCR engine the file is still vaulted and hashed, and the upload screen says it could not be read.

- **Docker / Render:** nothing to do. The Dockerfile installs Tesseract (English and Hindi).
- **Your own Windows laptop, easiest:** `pip install rapidocr-onnxruntime pypdfium2` (no extra program needed; `pypdfium2` is only for scanned PDFs). Restart the app.
- **Alternative:** install Tesseract for Windows and add it to PATH. Set `CHRONOFACT_OCR_LANG=eng+hin` for Hindi.

## 2. Google sign-in

1. Google Cloud Console, APIs and Services, Credentials, **Create OAuth client ID**, type *Web application*.
2. Add your site URL under *Authorised JavaScript origins* (and `http://localhost:8000` while testing).
3. Put the client ID in `GOOGLE_CLIENT_ID`.
4. Decide who may enter: `CHRONOFACT_ADMIN_EMAILS` (lead examiners), `CHRONOFACT_ALLOWED_EMAILS`, or `CHRONOFACT_ALLOWED_EMAIL_DOMAINS`. **With none of these set, nobody can sign in.** The list is re-checked on every request, so removing an address cuts that person off immediately.
5. For a Google-only site, set `CHRONOFACT_PASSWORD_LOGIN=false`.

## 3. Using an AI API instead of Ollama

```
LLM_PROVIDER=anthropic        # or openai / gemini
ANTHROPIC_API_KEY=...
LLM_ALLOW_CLOUD=true
```
A lead examiner can also switch provider and paste a key under **AI settings** in the app. A key set there lives in server memory only and is lost on restart.

### Using `gemini-web2api` (unofficial Gemini web relay)

`gemini-web2api` runs on your machine and exposes an OpenAI-style API at `http://localhost:8081/v1`, but it forwards every prompt to Google's Gemini web app. So it is a **cloud** provider for privacy purposes. Use it with synthetic or demo data only, never real case evidence. It is unofficial and may break or be rate-limited; if you give it Google cookies, treat `cookie.txt` like a password.

```
LLM_PROVIDER=openai
LLM_BASE_URL=http://127.0.0.1:8081/v1
OPENAI_API_KEY=<one of the api_keys in its config.json>
LLM_MODEL=gemini-3.5-flash
LLM_ALLOW_CLOUD=true
```
Prefer the official Gemini API (`LLM_PROVIDER=gemini`) or Ollama for anything beyond a demo.

## 4. Put it on the internet

Use any host that runs a Docker image (Render, Railway, Fly.io, a VPS). Requirements:
- HTTPS (the platform's, or Caddy/nginx in front). Google sign-in will not work without it.
- A persistent volume mounted at `/app/data` (database, encrypted vault, audit log).
- Environment variables from `.env.example`. In production the server **refuses to start** without a strong `JWT_SECRET_KEY`, `CHRONOFACT_VAULT_KEY_B64` and at least one sign-in method.
- Run a single instance. Login throttling and rate limits are in memory.
- Keep `CHRONOFACT_DEMO_MODE=false` and `CHRONOFACT_ALLOW_RESET=false`.
- Back up the vault key separately. Without it, encrypted exhibits cannot be opened.

## 5. How the AI stays honest

The model never gets the last word. It must answer in claims that each quote an exhibit. The server then looks for every quote, character for character, in the stored file. Quotes it cannot find, quotes under 8 characters, quotes from the wrong exhibit and quotes with different capitalisation are rejected and shown struck through. Every AI question is also written to the tamper-evident audit log.

Limits to be upfront about: a small local model may miss things or make fewer claims; a verified quote proves the words exist, not that the model's interpretation is right. The examiner decides what it means.
