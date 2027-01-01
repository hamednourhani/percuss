"""Hard safety caps enforced strictly in code (never only in prompts)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from percuss.models import BreakLimits, Budget

ALLOWED_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WHITESPACE_RE = re.compile(r"\s+")


class SafetyError(ValueError):
    """Raised when a URL, path, or probe violates a hard safety rule."""


class PayloadTooLargeError(SafetyError):
    """Raised when a serialized (or estimated) request body exceeds the payload cap."""


@dataclass(frozen=True)
class SafetyLimits:
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1")
    allowed_schemes: tuple[str, ...] = ("http", "https")
    follow_redirects: bool = False
    max_payload_bytes: int = 5 * 1024 * 1024
    max_requests_per_hypothesis: int = 2000
    max_parallel: int = 50
    max_sequence_steps: int = 5
    max_run_seconds: float = 1800.0
    max_rounds: int = 3
    max_response_snippet_chars: int = 200
    max_soak_seconds: float = 60.0


HARD_LIMITS = SafetyLimits()


def validate_base_url(url: str, limits: SafetyLimits = HARD_LIMITS) -> str:
    """Validate that ``url`` targets an allowed local host and scheme."""
    if not isinstance(url, str) or not url.strip():
        raise SafetyError("Target URL must be a non-empty string")
    raw = url.strip()
    if any(ch in raw for ch in ("\r", "\n")):
        raise SafetyError("Target URL must not contain control characters")
    parsed = urlparse(raw)
    if parsed.scheme not in limits.allowed_schemes:
        raise SafetyError(
            f"Unsupported URL scheme {parsed.scheme!r}; allowed: {limits.allowed_schemes}"
        )
    hostname = parsed.hostname
    if not hostname or hostname.lower() not in limits.allowed_hosts:
        raise SafetyError(
            f"Refusing non-local target host {hostname!r}; allowed: {limits.allowed_hosts}"
        )
    return raw.rstrip("/")


def validate_relative_path(path: str) -> str:
    """Validate that a step path is strictly relative to the target base URL."""
    if not isinstance(path, str) or not path:
        raise SafetyError("Step path must be a non-empty string")
    if any(ch in path for ch in ("\r", "\n")):
        raise SafetyError("Step path must not contain control characters")
    if not path.startswith("/"):
        raise SafetyError(f"Step path must start with '/': got {path!r}")
    if path.startswith("//"):
        raise SafetyError(f"Protocol-relative step path is forbidden: {path!r}")
    if "://" in path:
        raise SafetyError(f"Absolute URL inside step path is forbidden: {path!r}")
    return path


def clamp_budget(
    budget: Budget,
    safety: SafetyLimits = HARD_LIMITS,
    break_limits: BreakLimits | None = None,
) -> Budget:
    """Clamp a requested budget down to ``safety`` and ``break_limits`` ceilings."""
    max_timeout = safety.max_run_seconds
    if break_limits is not None:
        max_timeout = min(max_timeout, max(0.01, break_limits.hang_timeout_s))
    return Budget(
        max_requests=max(1, min(int(budget.max_requests), safety.max_requests_per_hypothesis)),
        max_parallel=max(1, min(int(budget.max_parallel), safety.max_parallel)),
        max_payload_bytes=max(1, min(int(budget.max_payload_bytes), safety.max_payload_bytes)),
        timeout_s=max(0.01, min(float(budget.timeout_s), max_timeout)),
    )


def check_payload_size(body_bytes: bytes, max_payload_bytes: int) -> None:
    """Raise ``PayloadTooLargeError`` if serialized body exceeds ``max_payload_bytes``."""
    if len(body_bytes) > max_payload_bytes:
        raise PayloadTooLargeError(
            f"Serialized payload is {len(body_bytes)} bytes, exceeding cap of {max_payload_bytes} bytes"
        )


def sanitize_response_snippet(
    raw_bytes: bytes,
    max_chars: int = HARD_LIMITS.max_response_snippet_chars,
) -> str:
    """Decode and strip control characters from an untrusted HTTP response body."""
    if not raw_bytes or max_chars <= 0:
        return ""
    text = raw_bytes[: max_chars * 4].decode("utf-8", errors="replace")
    text = _CONTROL_CHARS_RE.sub(" ", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if len(text) > max_chars:
        return text[:max_chars]
    return text
