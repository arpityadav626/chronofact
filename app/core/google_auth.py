"""
Google Sign-In (OpenID Connect) - server-side verification of the Google ID token.

The browser obtains an ID token from Google Identity Services and POSTs it to /api/auth/google. We:
  1. verify the RS256 signature against Google's published keys (PyJWKClient, cached),
  2. check audience == our GOOGLE_CLIENT_ID, issuer is Google, token not expired, email_verified == true,
  3. authorise the e-mail against an explicit allow-list (CHRONOFACT_ALLOWED_EMAILS / _ALLOWED_EMAIL_DOMAINS /
     CHRONOFACT_ADMIN_EMAILS). With no allow-list configured NOBODY can sign in (secure default),
  4. issue our own short-lived JWT. The allow-list is re-checked on every request, so removing an address
     revokes access immediately.
"""
import logging
from typing import Any, Dict, Optional

import jwt

from . import config

logger = logging.getLogger("chronofact.google")

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
_jwk_client: Optional[jwt.PyJWKClient] = None


class GoogleAuthError(Exception):
    """Safe-to-show authentication failure."""


def enabled() -> bool:
    return bool(config.GOOGLE_CLIENT_ID)


def _get_jwk_client() -> jwt.PyJWKClient:
    global _jwk_client
    if _jwk_client is None:
        _jwk_client = jwt.PyJWKClient(GOOGLE_JWKS_URL, cache_keys=True, lifespan=3600)
    return _jwk_client


def role_for_email(email: str) -> Optional[str]:
    """'examiner' (admin) / 'analyst' / None (not allowed)."""
    email = (email or "").strip().lower()
    if "@" not in email:
        return None
    if email in config.ADMIN_EMAILS:
        return "examiner"
    if email in config.ALLOWED_EMAILS or email.rsplit("@", 1)[1] in config.ALLOWED_EMAIL_DOMAINS:
        return "analyst"
    return None


def verify_id_token(credential: str) -> Dict[str, Any]:
    """Return {'email','name','picture','role'} or raise GoogleAuthError."""
    if not enabled():
        raise GoogleAuthError("Google sign-in is not configured on this server.")
    if not credential or len(credential) > 8192:
        raise GoogleAuthError("Missing credential.")
    try:
        key = _get_jwk_client().get_signing_key_from_jwt(credential)
        claims = jwt.decode(
            credential, key.key, algorithms=["RS256"], audience=config.GOOGLE_CLIENT_ID,
            options={"require": ["exp", "iat", "aud", "iss", "sub"]}, leeway=10,
        )
    except jwt.PyJWTError as exc:
        logger.info("Google token rejected: %s", type(exc).__name__)
        raise GoogleAuthError("Google sign-in could not be verified.") from None
    except Exception:  # network failure fetching keys, etc.
        logger.warning("Could not verify Google token (key fetch failed?)", exc_info=True)
        raise GoogleAuthError("Could not reach Google to verify the sign-in. Try again.") from None
    if claims.get("iss") not in GOOGLE_ISSUERS:
        raise GoogleAuthError("Token issuer is not Google.")
    if claims.get("email_verified") is not True:
        raise GoogleAuthError("Your Google e-mail address is not verified.")
    email = str(claims.get("email", "")).strip().lower()
    role = role_for_email(email)
    if not role:
        logger.warning("Google sign-in refused for %s (not on allow-list)", email)
        raise GoogleAuthError("This Google account is not authorised for CHRONOFACT. Ask your lead examiner to add it.")
    return {"email": email, "name": str(claims.get("name", ""))[:100], "picture": str(claims.get("picture", ""))[:300], "role": role}
