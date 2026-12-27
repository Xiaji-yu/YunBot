"""Persona revision and confirmation-binding helpers for the Web API."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def persona_revision(persona: Any | None) -> str | None:
    """Return a stable content revision, or ``None`` when the file is unreadable."""
    if persona is None or not persona.file:
        return None
    try:
        return hashlib.sha256(Path(persona.file).read_bytes()).hexdigest()
    except OSError:
        return None


def persona_state_text(pm: Any, name: str = "") -> str:
    """Describe the target and effective default for optimistic confirmation.

    Callers refresh ``pm`` before taking the snapshot.  The effective default is
    always read through ``PersonaManager.default()`` so ``PERSONAS_DEFAULT`` and
    fallback semantics match the runtime rather than frontmatter guesswork.
    """
    target = pm.get(name) if name else None
    default = pm.default()
    state = {
        "target": {
            "name": name,
            "revision": persona_revision(target),
        },
        "default": (
            {
                "name": default.name,
                "revision": persona_revision(default),
            }
            if default is not None
            else None
        ),
    }
    return json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def persona_confirm_value(base_text: str, next_text: str) -> str:
    """Bind both the observed persona state and the requested next value."""
    return json.dumps(
        {"base": base_text, "next": next_text},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def remember_persona_confirm_base(
    bases: dict[str, tuple[int, str]],
    nonce: str,
    key: str,
    base_text: str,
    now: int,
) -> None:
    """Remember the state observed when a challenge was issued."""
    bases[nonce] = (
        now,
        json.dumps(
            {"key": key, "base": base_text},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
    )
    for stale in [n for n, (at, _value) in bases.items() if at < now - 600]:
        bases.pop(stale, None)


def observed_persona_confirm_base(
    bases: dict[str, tuple[int, str]],
    nonce: str,
    key: str,
    current_base: str,
) -> str:
    """Return the challenge's original base, or the current base if unavailable."""
    entry = bases.get(nonce)
    if entry is None:
        return current_base
    try:
        stored = json.loads(entry[1])
    except (TypeError, ValueError):
        return current_base
    if not isinstance(stored, dict) or stored.get("key") != key:
        return current_base
    base_text = stored.get("base")
    return base_text if isinstance(base_text, str) else current_base
