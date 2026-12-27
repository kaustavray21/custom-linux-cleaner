"""Guardrails for everything that leaves this computer for Gemini.

Two layers:

* ``is_private(path)``: files and folders that hold credentials are never
  listed to the model at all.
* ``redact(text)``: secret-looking values (API keys, tokens, private keys,
  passwords, e-mail addresses) are blanked in every outgoing request. It runs
  inside the Gemini client, so no caller can forget it.

Pattern matching cannot recognise every secret; it lowers the risk, it does
not remove it.
"""

from __future__ import annotations

import os
import re

from .config import env_file_paths, read_env_file

MASK = "[redacted]"

_PRIVATE_DIRS = {".ssh", ".gnupg", ".aws", ".azure", ".kube", ".password-store", "keyrings", ".docker"}
_PRIVATE_NAME = re.compile(
    r"""(^\.env($|\.)|\.env$|^\.netrc$|^\.pgpass$|^\.npmrc$|^\.pypirc$|^\.git-credentials$
        |^id_(rsa|dsa|ecdsa|ed25519)|\.(pem|key|p12|pfx|kdbx|keystore|jks|ppk|asc|gpg)$
        |secret|credential|password|passwd|private[-_ ]?key|api[-_ ]?key|recovery[-_ ]?code|seed[-_ ]?phrase)""",
    re.IGNORECASE | re.VERBOSE)

_PATTERNS = [re.compile(p, f) for p, f in (
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.DOTALL),
    (r"AIza[0-9A-Za-z_\-]{20,}", 0),                        # Google API keys
    (r"\bsk-[A-Za-z0-9_\-]{16,}", 0),                        # OpenAI / Anthropic style
    (r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}", 0),      # GitHub
    (r"\bgithub_pat_[A-Za-z0-9_]{20,}", 0),
    (r"\bhf_[A-Za-z0-9]{20,}", 0),                           # Hugging Face
    (r"\bAKIA[0-9A-Z]{16}\b", 0),                            # AWS
    (r"\bxox[abprs]-[A-Za-z0-9\-]{10,}", 0),                 # Slack
    (r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]+", 0),   # JWT
    (r"(?<=://)[^/\s:@\"]+:[^/\s@\"]+(?=@)", 0),             # user:password@host
    (r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", 0),  # e-mail addresses
)]
# "password = hunter2", "api_key: abc123": keep the label, blank the value.
_ASSIGNMENT = re.compile(
    r"""((?:password|passwd|pwd|secret|token|api[-_ ]?key|access[-_ ]?key)\b["']?\s*(?:=|:|\bis\b)\s*["']?)
        ([^\s"',;}\]]{4,})""", re.IGNORECASE | re.VERBOSE)


def is_private(path: str) -> bool:
    """True if the path is, or is inside, something that holds credentials."""
    parts = [p for p in path.split("/") if p]
    if not parts:
        return False
    return any(p in _PRIVATE_DIRS for p in parts) or any(_PRIVATE_NAME.search(p) for p in parts)


def _known_values() -> list[str]:
    """The literal values in our own .env files, so they can never be sent."""
    values = {v for path in env_file_paths() for v in read_env_file(path).values()}
    values.add(os.environ.get("GEMINI_API_KEY", ""))
    return sorted((v for v in values if len(v) >= 8 and not v.startswith("gemini-")), key=len, reverse=True)


def redact(text: str) -> tuple[str, int]:
    """(text with secrets blanked, how many were blanked)."""
    count = 0
    for value in _known_values():
        count += text.count(value)
        text = text.replace(value, MASK)
    for pattern in _PATTERNS:
        text, n = pattern.subn(MASK, text)
        count += n

    def blank(m: re.Match) -> str:
        nonlocal count
        if m.group(2).startswith("[redacted"):
            return m.group(0)
        count += 1
        return m.group(1) + MASK

    text = _ASSIGNMENT.sub(blank, text)
    user = os.path.basename(os.path.expanduser("~"))
    if user:
        text = text.replace(f"/home/{user}", "~")
    return text, count


def redact_contents(contents: list[dict]) -> list[dict]:
    """A redacted copy of Gemini ``contents``."""
    return [{**c, "parts": [{**p, "text": redact(p["text"])[0]} if "text" in p else p for p in c.get("parts", [])]}
            for c in contents]
