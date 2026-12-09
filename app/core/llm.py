"""
CHRONOFACT LLM provider layer (stdlib only - no SDK dependency).

Providers
---------
ollama     local model server (default http://localhost:11434)          -> evidence never leaves the machine
anthropic  Claude API   (ANTHROPIC_API_KEY)                              -> cloud, needs LLM_ALLOW_CLOUD=true
openai     OpenAI or ANY OpenAI-compatible server (OPENAI_API_KEY, LLM_BASE_URL)
gemini     Google Gemini API (GEMINI_API_KEY)                            -> cloud, needs LLM_ALLOW_CLOUD=true

Design rules
------------
* API keys come from the environment (or are held IN MEMORY after an admin sets them); they are never
  written to disk, never logged and never returned by any endpoint.
* The model is an untrusted narrator: nothing it says is accepted until the mechanical citation gate
  (engines/verifier.py) has proven each quoted string exists byte-for-byte in a vault exhibit.
* Cloud providers are refused unless LLM_ALLOW_CLOUD=true, because exhibits are sensitive.
"""
import json
import logging
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, replace
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from . import config

logger = logging.getLogger("chronofact.llm")

PROVIDERS = ("none", "ollama", "anthropic", "openai", "gemini")
DEFAULT_MODELS = {
    "ollama": "llama3.1:8b",
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-4o-mini",
    "gemini": "gemini-2.5-flash",
}
_KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "ollama", "host.docker.internal"}


class LLMError(Exception):
    """Raised for every provider problem; the message is safe to show to users (never contains keys)."""


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    model: str
    base_url: str
    api_key: str
    timeout: int

    @property
    def is_local(self) -> bool:
        """Only Ollama is trusted to keep evidence on this machine.
        An OpenAI-compatible URL on localhost may be a relay to a cloud service (e.g. a web2api proxy), so it counts
        as local only if the operator says so explicitly with LLM_OPENAI_IS_LOCAL=true."""
        if self.provider == "ollama":
            return True
        if self.provider == "openai" and config.LLM_OPENAI_IS_LOCAL:
            host = (urlparse(self.base_url).hostname or "") if self.base_url else ""
            return host in _LOCAL_HOSTS or host.startswith("192.168.") or host.startswith("10.")
        return False

    def public(self) -> Dict[str, Any]:
        """Safe-to-show description. The key itself is never included."""
        return {
            "provider": self.provider,
            "model": self.model,
            "is_local": self.is_local,
            "api_key_configured": bool(self.api_key) or self.provider in ("none", "ollama"),
            "cloud_allowed": config.LLM_ALLOW_CLOUD,
            "ready": self.readiness()[0],
            "not_ready_reason": self.readiness()[1],
        }

    def readiness(self):
        if self.provider == "none":
            return False, "No AI provider selected. Set LLM_PROVIDER (ollama / anthropic / openai / gemini)."
        if self.provider not in PROVIDERS:
            return False, f"Unknown provider '{self.provider}'."
        if not self.is_local and not config.LLM_ALLOW_CLOUD:
            return False, ("This provider sends evidence to a third party. Set LLM_ALLOW_CLOUD=true to allow it "
                           "(or use ollama for fully local analysis).")
        if self.provider in _KEY_ENV and not self.api_key and not self.is_local:
            return False, f"{_KEY_ENV[self.provider]} is not set."
        return True, ""


_lock = threading.Lock()
_runtime: Dict[str, str] = {}   # admin overrides, memory only


def _env_key(provider: str) -> str:
    import os
    return os.getenv(_KEY_ENV.get(provider, ""), "").strip() if provider in _KEY_ENV else ""


def get_config() -> LLMConfig:
    with _lock:
        provider = _runtime.get("provider", config.LLM_PROVIDER)
        model = _runtime.get("model") or (config.LLM_MODEL if not _runtime.get("provider") else "") or DEFAULT_MODELS.get(provider, "")
        key = _runtime.get("api_key") or _env_key(provider)
    base = config.LLM_BASE_URL
    if provider == "ollama" and not base:
        base = "http://localhost:11434"
    if provider == "openai" and not base:
        base = "https://api.openai.com/v1"
    return LLMConfig(provider=provider, model=model, base_url=base.rstrip("/"), api_key=key, timeout=config.LLM_TIMEOUT_SEC)


def set_runtime(provider: str, model: Optional[str] = None, api_key: Optional[str] = None) -> LLMConfig:
    """Admin switch (kept in memory only). Raises ValueError on a bad provider."""
    provider = (provider or "").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError(f"provider must be one of {', '.join(PROVIDERS)}")
    with _lock:
        _runtime.clear()
        _runtime["provider"] = provider
        if model:
            _runtime["model"] = model.strip()[:100]
        if api_key:
            _runtime["api_key"] = api_key.strip()
    return get_config()


def clear_runtime() -> None:
    with _lock:
        _runtime.clear()


# ----------------------------------------------------------------------------- HTTP
def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str], timeout: int, secret: str = "") -> Dict[str, Any]:
    if urlparse(url).scheme not in ("http", "https"):
        raise LLMError("Provider URL must be http(s).")
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec - URL comes from env/admin config only
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            body = ""
        if secret:
            body = body.replace(secret, "***")
        raise LLMError(f"Provider returned HTTP {exc.code}. {body}".strip()) from None
    except urllib.error.URLError as exc:
        raise LLMError(f"Could not reach the AI provider ({exc.reason}). Is it running / reachable?") from None
    except TimeoutError:
        raise LLMError("The AI provider timed out. Try a smaller model or raise LLM_TIMEOUT_SEC.") from None
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise LLMError("The AI provider returned a non-JSON response.") from None


def _dig(obj: Any, *path: Any) -> Any:
    for p in path:
        try:
            obj = obj[p]
        except (KeyError, IndexError, TypeError):
            raise LLMError("Unexpected response shape from the AI provider.") from None
    return obj


def complete(system: str, user: str, max_tokens: int = 2048, cfg: Optional[LLMConfig] = None) -> str:
    """Return the model's text. Deterministic settings (temperature 0). Raises LLMError."""
    cfg = cfg or get_config()
    ok, why = cfg.readiness()
    if not ok:
        raise LLMError(why)
    t = cfg.timeout
    if cfg.provider == "ollama":
        data = _post_json(f"{cfg.base_url}/api/chat", {
            "model": cfg.model, "stream": False, "format": "json",
            "options": {"temperature": 0, "num_predict": max_tokens, "num_ctx": 8192},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }, {}, t)
        return _dig(data, "message", "content")
    if cfg.provider == "openai":
        headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
        data = _post_json(f"{cfg.base_url}/chat/completions", {
            "model": cfg.model, "temperature": 0, "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }, headers, t, cfg.api_key)
        return _dig(data, "choices", 0, "message", "content")
    if cfg.provider == "anthropic":
        data = _post_json("https://api.anthropic.com/v1/messages", {
            "model": cfg.model, "max_tokens": max_tokens, "temperature": 0, "system": system,
            "messages": [{"role": "user", "content": user}],
        }, {"x-api-key": cfg.api_key, "anthropic-version": "2023-06-01"}, t, cfg.api_key)
        return _dig(data, "content", 0, "text")
    if cfg.provider == "gemini":
        data = _post_json(
            f"https://generativelanguage.googleapis.com/v1beta/models/{cfg.model}:generateContent", {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0, "maxOutputTokens": max_tokens, "responseMimeType": "application/json"},
            }, {"x-goog-api-key": cfg.api_key}, t, cfg.api_key)
        return _dig(data, "candidates", 0, "content", "parts", 0, "text")
    raise LLMError(f"Unsupported provider '{cfg.provider}'.")


def ping(cfg: Optional[LLMConfig] = None) -> Dict[str, Any]:
    """Cheap health check used by the Settings screen (does not send any evidence)."""
    cfg = cfg or get_config()
    ok, why = cfg.readiness()
    if not ok:
        return {**cfg.public(), "reachable": False, "detail": why}
    try:
        out = complete('Reply with the JSON {"ok": true}.', "ping", max_tokens=20, cfg=cfg)
        return {**cfg.public(), "reachable": True, "detail": "Model responded.", "sample": out[:60]}
    except LLMError as exc:
        return {**cfg.public(), "reachable": False, "detail": str(exc)}
