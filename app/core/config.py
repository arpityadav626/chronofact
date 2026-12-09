"""CHRONOFACT runtime configuration (environment driven)."""
import os
from pathlib import Path

try:  # optional: .env support
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = Path(os.getenv("CHRONOFACT_DATA_DIR", str(BASE_DIR / "data"))).resolve()
VAULT_DIR = DATA_DIR / "vault"
EXPORTS_DIR = DATA_DIR / "exports"
DB_PATH = DATA_DIR / "chronofact.db"

for _d in (DATA_DIR, VAULT_DIR, EXPORTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

APP_NAME = "CHRONOFACT"
APP_VERSION = "3.0.0"
LEGAL_FRAMEWORK = "Bharatiya Sakshya Adhiniyam, 2023 (BSA) Section 63(4)"

ENV = os.getenv("CHRONOFACT_ENV", "development").strip().lower()
IS_PRODUCTION = ENV == "production"
# Demo mode ONLY: seeds well-known demo accounts. Refused in production (see auth.py).
DEMO_MODE = os.getenv("CHRONOFACT_DEMO_MODE", "false").strip().lower() in ("1", "true", "yes")

MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "50")) * 1024 * 1024
ALLOW_RESET = os.getenv("CHRONOFACT_ALLOW_RESET", "false" if IS_PRODUCTION else "true").strip().lower() in ("1", "true", "yes")
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]


# ----------------------------------------------------------------------------- identity (Google Sign-In)
def _csv(name: str) -> list:
    return [x.strip().lower() for x in os.getenv(name, "").split(",") if x.strip()]


GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
# Who may sign in with Google. Secure default = nobody until at least one of these is set.
ALLOWED_EMAILS = _csv("CHRONOFACT_ALLOWED_EMAILS")
ALLOWED_EMAIL_DOMAINS = _csv("CHRONOFACT_ALLOWED_EMAIL_DOMAINS")
ADMIN_EMAILS = _csv("CHRONOFACT_ADMIN_EMAILS")          # lead examiners (can reset case, change AI provider)
PASSWORD_LOGIN_ENABLED = os.getenv("CHRONOFACT_PASSWORD_LOGIN", "true").strip().lower() in ("1", "true", "yes")

# ----------------------------------------------------------------------------- AI analyst (LLM)
# provider: none | ollama | anthropic | openai | gemini     (openai = any OpenAI-compatible server)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "none").strip().lower()
LLM_MODEL = os.getenv("LLM_MODEL", "").strip()
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").strip()     # ollama default http://localhost:11434 ; openai default api.openai.com
LLM_TIMEOUT_SEC = int(os.getenv("LLM_TIMEOUT_SEC", "120"))
LLM_MAX_CONTEXT_CHARS = int(os.getenv("LLM_MAX_CONTEXT_CHARS", "24000"))
# Evidence is sensitive. Sending it to a third-party API must be an explicit, conscious opt-in.
LLM_ALLOW_CLOUD = os.getenv("LLM_ALLOW_CLOUD", "false").strip().lower() in ("1", "true", "yes")
# Set true ONLY if your OpenAI-compatible server (vLLM, LM Studio, llama.cpp...) really runs the model on your own hardware.
# Leave false for relays such as web2api proxies, which forward evidence to a cloud service.
LLM_OPENAI_IS_LOCAL = os.getenv("LLM_OPENAI_IS_LOCAL", "false").strip().lower() in ("1", "true", "yes")
