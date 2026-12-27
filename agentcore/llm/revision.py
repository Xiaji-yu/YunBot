"""Keyed revision fingerprints for provider configuration (H4).

Provider / search-provider revisions are exposed to the authenticated web UI and
recorded in audit events.  A plain unkeyed hash of the full configuration lets
anyone holding the revision brute-force a low-entropy API key offline.  Use a
keyed HMAC with a server-side secret instead; the key comes from an explicit
revision secret or the web login token, falling back to a process-random secret
so the digest is never computable offline from the public configuration alone.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from typing import Any

_FALLBACK_SECRET = secrets.token_bytes(32)
_SECRET_ENVS = (
    "AGENT_PROVIDER_REVISION_KEY",
    "AGENT_LLM_PROVIDERS_REVISION_KEY",
    "AGENT_SEARCH_PROVIDERS_REVISION_KEY",
    "AGENT_WEB_TOKEN",
)


def revision_key() -> bytes:
    """Return the active server-side revision key.

    Read the environment on every call (rather than caching at import time) so
    rotating the configured secret changes every revision immediately.
    """
    for name in _SECRET_ENVS:
        value = (os.getenv(name) or "").strip()
        if value:
            return value.encode("utf-8")
    return _FALLBACK_SECRET


def revision_hmac(payload: Any) -> str:
    """Return a 64-char hex keyed HMAC fingerprint for *payload*."""
    text = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hmac.new(revision_key(), text.encode("utf-8"), hashlib.sha256).hexdigest()
