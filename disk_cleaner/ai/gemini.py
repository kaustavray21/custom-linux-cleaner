"""Minimal Gemini REST client (urllib only, no SDK).

Every generateContent attempt takes one request from the daily budget first.
The key travels only in the ``x-goog-api-key`` header and never appears in
error messages.
"""

from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

from . import guard
from .budget import Budget

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


class GeminiError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class QuotaError(GeminiError):
    pass


def base_url() -> str:
    """Google, or a stand-in on this computer (tests). The API key is never sent anywhere else."""
    url = os.environ.get("DISK_CLEANER_GEMINI_URL", BASE_URL).rstrip("/")
    host = urllib.parse.urlsplit(url).hostname
    return url if url == BASE_URL or host in ("127.0.0.1", "localhost", "::1") else BASE_URL


def _scrub(text: str, key: str) -> str:
    return text.replace(key, "***") if key else text


def _api_message(body: bytes) -> str:
    try:
        return json.loads(body)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return body[:300].decode("utf-8", "replace")


class Gemini:
    def __init__(self, key: str, model: str, budget: Budget, timeout: float = 120):
        if not key:
            raise GeminiError("No Gemini API key. Put GEMINI_API_KEY=... in the .env file.")
        self.key = key
        self.model = model.removeprefix("models/")
        self.budget = budget
        self.timeout = timeout
        self.requests = 0

    def _http(self, method: str, url: str, payload: dict | None = None) -> dict:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "x-goog-api-key": self.key, "Content-Type": "application/json", "User-Agent": "disk-cleaner"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as res:
                return json.load(res)
        except urllib.error.HTTPError as exc:
            msg = _scrub(_api_message(exc.read()), self.key)
            if exc.code == 429:
                raise QuotaError(f"Gemini quota used up: {msg}", 429) from None
            raise GeminiError(f"Gemini error {exc.code}: {msg}", exc.code) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as exc:
            reason = getattr(exc, "reason", exc)
            raise GeminiError(f"Could not reach Gemini: {_scrub(str(reason), self.key)}", 0) from None
        except ValueError:
            raise GeminiError("Gemini sent a response that is not JSON.", 0) from None

    def check_model(self) -> bool:
        """True if the model id exists (models.get is not a generateContent call)."""
        try:
            self._http("GET", f"{base_url()}/models/{self.model}")
            return True
        except GeminiError as exc:
            if exc.status == 404:
                return False
            raise

    def generate_json(self, system: str, contents: list[dict], schema: dict) -> tuple[dict, str]:
        """One structured call. Returns (parsed JSON, raw text). Retries once on 5xx/network errors."""
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": guard.redact_contents(contents),  # secrets never leave this computer
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema,
                                 "temperature": 0.2},
        }
        url = f"{base_url()}/models/{self.model}:generateContent"
        last: GeminiError | None = None
        for _ in range(2):
            if not self.budget.reserve():
                st = self.budget.status()
                raise QuotaError(f"Daily AI budget used ({st['used']}/{st['cap']} requests). "
                                 "It resets at midnight Pacific time.", 429)
            self.requests += 1
            try:
                res = self._http("POST", url, payload)
            except QuotaError:
                self.budget.mark_exhausted()
                raise
            except GeminiError as exc:
                if exc.status == 0 or exc.status >= 500:
                    last = exc
                    continue
                if exc.status == 404:
                    raise GeminiError(f"Model '{self.model}' not found. Change it in Settings → AI Advisor.", 404)
                raise
            return self._parse(res)
        raise last or GeminiError("Gemini request failed.")

    @staticmethod
    def _parse(res: dict) -> tuple[dict, str]:
        cands = res.get("candidates") or []
        if not cands:
            reason = (res.get("promptFeedback") or {}).get("blockReason", "no answer")
            raise GeminiError(f"Gemini returned no answer ({reason}).")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts).strip()
        if not text:
            raise GeminiError(f"Gemini returned an empty answer ({cands[0].get('finishReason', '?')}).")
        try:
            return json.loads(text), text
        except ValueError:
            raise GeminiError("Gemini's answer was not valid JSON.") from None
