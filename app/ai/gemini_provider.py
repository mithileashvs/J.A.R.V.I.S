"""
Optional Google Gemini Cloud Fallback Provider for J.A.R.V.I.S.
Implemented using httpx with zero external SDK dependencies.

Privacy Safeguards:
- Disabled by default. Local Ollama is always the primary model.
- Strict Privacy Boundary: Refuses transmission if credentials, private paths,
  or sensitive secrets are detected in the prompt context.
- Offline Graceful Handling: Fails open to local Ollama on network or API errors.
"""

import logging
import os
import re
from typing import Optional
import httpx

from app.config import (
    GEMINI_ENABLED,
    GEMINI_API_KEY,
)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

logger = logging.getLogger("jarvis-gemini-provider")

# Patterns and signatures that MUST NEVER be sent to an external cloud API
_PRIVATE_CONTEXT_SIGNATURES = [
    # 1. Private Memories, Recalled Facts & User Profiles
    re.compile(r"#\s*Recalled Facts", re.IGNORECASE),
    re.compile(r"Recalled Memory", re.IGNORECASE),
    re.compile(r"\buser_profile\b", re.IGNORECASE),
    re.compile(r"\bjarvis_memory\b", re.IGNORECASE),
    re.compile(r"project_memory", re.IGNORECASE),

    # 2. Uploaded Documents & File Attachments
    re.compile(r"===\s*BEGIN UNTRUSTED DOCUMENT", re.IGNORECASE),
    re.compile(r"\[attached:\s*", re.IGNORECASE),
    re.compile(r"Attachment Content:", re.IGNORECASE),
    re.compile(r"\bdocument_intelligence\b", re.IGNORECASE),

    # 3. Terminal Output, Execution Traces & Subprocesses
    re.compile(r"CommandResult\b", re.IGNORECASE),
    re.compile(r"stdout:\s*", re.IGNORECASE),
    re.compile(r"stderr:\s*", re.IGNORECASE),
    re.compile(r"\bterminal_output\b", re.IGNORECASE),
    re.compile(r"===\s*BEGIN UNTRUSTED WEB EVIDENCE", re.IGNORECASE),

    # 4. Local Source Code & Project Trees
    re.compile(r"(?:app/|tests/|android_companion/)[a-zA-Z0-9_/\.-]+\.py", re.IGNORECASE),
    re.compile(r"def\s+[a-zA-Z0-9_]+\s*\([^)]*\)\s*->", re.IGNORECASE),

    # 5. Local Filesystem Paths
    re.compile(r"c:[\\/]+users[\\/]+", re.IGNORECASE),
    re.compile(r"(/home/|/root/|/etc/|/var/)[a-zA-Z0-9_\-]+", re.IGNORECASE),

    # 6. Credentials, Keys, Tokens & Database URLs
    re.compile(r"api[_-]?key", re.IGNORECASE),
    re.compile(r"app[_-]?password", re.IGNORECASE),
    re.compile(r"secret[_-]?key", re.IGNORECASE),
    re.compile(r"livekit[_-]api", re.IGNORECASE),
    re.compile(r"bearer\s+[a-z0-9_\-\.]{16,}", re.IGNORECASE),
    re.compile(r"\.env\b", re.IGNORECASE),
    re.compile(r"(ghp_[a-zA-Z0-9]{20,}|github_pat_[a-zA-Z0-9_]{22,})", re.IGNORECASE),
    re.compile(r"AKIA[0-9A-Z]{16}", re.IGNORECASE),
    re.compile(r"-----BEGIN (?:RSA|EC|DSA|OPENSSH|PGP)?\s*PRIVATE KEY", re.IGNORECASE),
    re.compile(r"\b(?:id_rsa|id_ed25519|id_ecdsa)\b", re.IGNORECASE),
    re.compile(r"(?:postgres|mysql|mongodb|sqlite)://", re.IGNORECASE),
]

_SENSITIVE_PATTERNS = _PRIVATE_CONTEXT_SIGNATURES


def check_cloud_transmission_authorization(
    combined_context: str,
    explicit_allow_private: bool = False,
) -> tuple[bool, Optional[str]]:
    """
    Centralized authorization policy governing all outbound cloud transmissions.
    Verifies that local-only mode is respected and private context (memories,
    documents, images, terminal output, tool results, source code, and credentials)
    is never transmitted to external cloud APIs without explicit authorization.
    """
    import app.config as cfg
    if not getattr(cfg, "CLOUD_USE_ENABLED", False):
        return False, "Cloud use is disabled (local-only mode active)."

    if not getattr(cfg, "GEMINI_ENABLED", False):
        return False, "Gemini cloud provider is disabled."

    if not explicit_allow_private:
        for pattern in _PRIVATE_CONTEXT_SIGNATURES:
            m = pattern.search(combined_context)
            if m:
                matched_snippet = m.group(0)[:30]
                return False, f"Privacy policy violation: Context contains private data ('{matched_snippet}'). Cloud transmission refused."

    return True, None


def contains_sensitive_data(text: str) -> bool:
    """Check if the text contains sensitive or private data that violates cloud privacy boundaries."""
    if not text:
        return False
    return any(p.search(text) for p in _PRIVATE_CONTEXT_SIGNATURES)


class GeminiProvider:
    """Lightweight, REST-based Google Gemini client using httpx."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: float = 15.0,
    ):
        self.api_key = (api_key or GEMINI_API_KEY or "").strip()
        self.model = model or GEMINI_MODEL or "gemini-2.5-flash"
        self.timeout = timeout_seconds

    @property
    def is_available(self) -> bool:
        """True only if enabled, cloud use is enabled, and a valid API key is present."""
        import app.config as cfg
        if not getattr(cfg, "CLOUD_USE_ENABLED", False):
            return False
        return bool(GEMINI_ENABLED and self.api_key)

    def _build_payload(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        messages: Optional[list] = None,
    ) -> dict:
        if messages:
            contents = []
            for m in messages:
                role = m.get("role")
                if role == "system":
                    continue
                g_role = "model" if role in ("assistant", "model") else "user"
                contents.append({
                    "role": g_role,
                    "parts": [{"text": m.get("content", "")}],
                })
            if not contents:
                contents = [{"role": "user", "parts": [{"text": prompt}]}]
        else:
            contents = [
                {
                    "role": "user",
                    "parts": [{"text": prompt}],
                }
            ]
        payload: dict = {
            "contents": contents,
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 1024,
            },
        }
        if system_instruction:
            payload["systemInstruction"] = {
                "role": "system",
                "parts": [{"text": system_instruction}],
            }
        return payload

    def _endpoint_url(self) -> str:
        return f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"

    def generate_content(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        messages: Optional[list] = None,
    ) -> Optional[str]:
        """Synchronously query the Gemini REST API. Returns None on privacy violation or error."""
        if not self.is_available:
            logger.debug("[gemini] Provider is disabled or API key is not configured.")
            return None

        # Centralized cloud privacy authorization check
        texts = [system_instruction or '', prompt or '']
        if messages:
            texts.extend(m.get('content', '') for m in messages)
        combined = '\n'.join(texts)
        authorized, reason = check_cloud_transmission_authorization(combined)
        if not authorized:
            logger.warning(f"[gemini] {reason}")
            return None

        url = self._endpoint_url()
        payload = self._build_payload(prompt, system_instruction, messages=messages)
        headers = {"x-goog-api-key": self.api_key}

        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                candidates = data.get("candidates", [])
                if not candidates:
                    return None
                parts = candidates[0].get("content", {}).get("parts", [])
                if not parts:
                    return None
                from reasoning_sanitizer import strip_reasoning_traces
                return strip_reasoning_traces(parts[0].get("text", "")).strip()
        except Exception as e:
            logger.warning(f"[gemini] Request failed (fallback to local Ollama): {e}")
            return None

    async def async_generate_content(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        messages: Optional[list] = None,
    ) -> Optional[str]:
        """Asynchronously query the Gemini REST API. Returns None on privacy violation or error."""
        if not self.is_available:
            logger.debug("[gemini] Provider is disabled or API key is not configured.")
            return None

        # Centralized cloud privacy authorization check
        texts = [system_instruction or '', prompt or '']
        if messages:
            texts.extend(m.get('content', '') for m in messages)
        combined = '\n'.join(texts)
        authorized, reason = check_cloud_transmission_authorization(combined)
        if not authorized:
            logger.warning(f"[gemini] {reason}")
            return None

        url = self._endpoint_url()
        payload = self._build_payload(prompt, system_instruction, messages=messages)
        headers = {"x-goog-api-key": self.api_key}

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                candidates = data.get("candidates", [])
                if not candidates:
                    return None
                parts = candidates[0].get("content", {}).get("parts", [])
                if not parts:
                    return None
                from reasoning_sanitizer import strip_reasoning_traces
                return strip_reasoning_traces(parts[0].get("text", "")).strip()
        except Exception as e:
            logger.warning(f"[gemini] Request failed (fallback to local Ollama): {e}")
            return None


# Global singleton instance
gemini_provider = GeminiProvider()
