"""Approval tokens (Plan 6.0_Final, Phase 3).

A token is a random, URL-safe ID (192 bits). Its signature is
HMAC-SHA256(finops/approval-signing-key, token), base64url without padding.
The link carries both: https://<function URL>/?t=<token>&s=<signature>.

The remediator signs (it creates the request); the approval handler verifies
before it touches anything. The key is generated once by the foundation stack
and never edited, so links already sent stay valid. A Slack secret change can't
affect it, because Slack has its own secret.
"""
import base64
import hashlib
import hmac
import secrets
import threading
from urllib.parse import urlencode

import boto3

TOKEN_BYTES = 24

_KEYS = {}
_LOCK = threading.Lock()


def new_token():
    return secrets.token_urlsafe(TOKEN_BYTES)


def sign(key, token):
    mac = hmac.new(key.encode(), token.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()


def verify(key, token, signature):
    """Constant-time check. Empty or malformed input is simply False."""
    if not key or not token or not signature:
        return False
    try:
        expected = sign(key, token)
    except (AttributeError, UnicodeError):
        return False
    return hmac.compare_digest(expected, str(signature))


def approval_link(base_url, token, signature):
    base = base_url if base_url.endswith("/") else base_url + "/"
    return f"{base}?{urlencode({'t': token, 's': signature})}"


def load_key(secret_id, client=None):
    """SecretString of the signing-key secret, cached for the life of the container."""
    with _LOCK:
        if secret_id not in _KEYS:
            sm = client or boto3.client("secretsmanager")
            _KEYS[secret_id] = sm.get_secret_value(SecretId=secret_id)["SecretString"]
        return _KEYS[secret_id]


def clear_key_cache():
    with _LOCK:
        _KEYS.clear()
