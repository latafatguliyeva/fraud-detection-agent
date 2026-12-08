"""Removes personal identifiers from user text before any model call.

The model receives the redacted message, the question catalog, and a draft whose
numbers are placeholders. It never receives ledger rows, account balances, or counts.
"""

import re

_PATTERNS = [
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("iban", re.compile(r"\bAZ\d{2}\s?[A-Z]{4}(?:\s?[A-Z0-9]){10,24}\b", re.I)),
    ("card", re.compile(r"\b(?:\d[ -]?){12,18}\d\b")),
    ("phone", re.compile(r"(?:\+?994|\b0)[\s-]?\(?\d{2}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}\b")),
    ("account", re.compile(r"\b[CM]\d{5,}\b")),
    ("id_number", re.compile(r"\b\d{7,}\b")),
]


def redact(text):
    """Return (clean_text, found_types). Each match becomes a placeholder such as [ACCOUNT]."""
    found = []
    out = text or ""
    for kind, rx in _PATTERNS:
        if rx.search(out):
            found.append(kind)
            out = rx.sub(f"[{kind.upper()}]", out)
    return out, found
