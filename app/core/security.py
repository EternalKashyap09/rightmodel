"""API key creation and keyed hashing."""

import hashlib
import hmac
import secrets

KEY_PREFIX = "rm_"


def new_api_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def keyed_hash(secret: str, purpose: str, value: str) -> str:
    """HMAC-SHA256. `purpose` keeps API key hashes and text hashes from ever matching.

    API keys carry 256 random bits, so a slow password hash would add delay and no safety.
    """
    return hmac.new(secret.encode(), f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()
