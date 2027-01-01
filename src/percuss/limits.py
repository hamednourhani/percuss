"""Parse LIMITS.md into deterministic BreakLimits with Stage 1 defaults."""

from __future__ import annotations

import re
from pathlib import Path

from percuss.models import BreakLimits

_HANG_RE = re.compile(
    r"\bhang\b[^0-9\n]{0,30}(\d+(?:\.\d+)?)\s*(ms|milliseconds?|s|sec|seconds?)\b",
    re.IGNORECASE,
)
_TIMEOUT_RE = re.compile(
    r"\btimeout\b[^0-9\n]{0,20}(\d+(?:\.\d+)?)\s*(ms|milliseconds?|s|sec|seconds?)\b",
    re.IGNORECASE,
)
_SLOW_MEDIAN_RE = re.compile(
    r"\bmedian\s+of\s+(\d+)\s*(?:sends?|requests?|samples?)?\b[^0-9\n]{0,30}(\d+(?:\.\d+)?)\s*(ms|milliseconds?|s|sec|seconds?)\b",
    re.IGNORECASE,
)
_SLOW_RE = re.compile(
    r"\bslow\b[^0-9\n]{0,40}(\d+(?:\.\d+)?)\s*(ms|milliseconds?|s|sec|seconds?)\b",
    re.IGNORECASE,
)
_NO_5XX_RE = re.compile(r"\b(?:no|disable|ignore)\s+5xx\b", re.IGNORECASE)
_NO_CRASH_RE = re.compile(r"\b(?:no|disable|ignore)\s+crash\b", re.IGNORECASE)


def _to_seconds(value_str: str, unit: str) -> float:
    val = float(value_str)
    if unit.lower().startswith("ms") or unit.lower().startswith("millisecond"):
        return val / 1000.0
    return val


def parse_limits_text(text: str) -> BreakLimits:
    """Extract failure thresholds from free-form LIMITS.md text.

    Falls back to Stage 1 defaults for any value not explicitly matched:
    hang=10.0s, slow=1.0s (median of 5 sends), error_on_5xx=True, crash_on_conn_error=True.
    """
    hang_timeout_s = 10.0
    slow_threshold_s = 1.0
    slow_samples = 5
    error_on_5xx = True
    crash_on_conn_error = True

    hang_match = _HANG_RE.search(text) or _TIMEOUT_RE.search(text)
    if hang_match:
        parsed_hang = _to_seconds(hang_match.group(1), hang_match.group(2))
        if parsed_hang > 0:
            hang_timeout_s = parsed_hang

    slow_med_match = _SLOW_MEDIAN_RE.search(text)
    if slow_med_match:
        samples = int(slow_med_match.group(1))
        threshold = _to_seconds(slow_med_match.group(2), slow_med_match.group(3))
        if samples > 0:
            slow_samples = samples
        if threshold > 0:
            slow_threshold_s = threshold
    else:
        slow_match = _SLOW_RE.search(text)
        if slow_match:
            threshold = _to_seconds(slow_match.group(1), slow_match.group(2))
            if threshold > 0:
                slow_threshold_s = threshold

    if _NO_5XX_RE.search(text):
        error_on_5xx = False
    if _NO_CRASH_RE.search(text):
        crash_on_conn_error = False

    return BreakLimits(
        hang_timeout_s=hang_timeout_s,
        slow_threshold_s=slow_threshold_s,
        slow_samples=slow_samples,
        error_on_5xx=error_on_5xx,
        crash_on_conn_error=crash_on_conn_error,
    )


def parse_limits_file(path: str | Path) -> BreakLimits:
    """Read and parse a LIMITS.md file."""
    return parse_limits_text(Path(path).read_text(encoding="utf-8"))
