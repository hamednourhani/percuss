"""Tests for safety.py hard guardrails."""

from __future__ import annotations

import pytest

from percuss.models import BreakLimits, Budget
from percuss.safety import (
    HARD_LIMITS,
    PayloadTooLargeError,
    SafetyError,
    check_payload_size,
    clamp_budget,
    validate_base_url,
    validate_relative_path,
)


@pytest.mark.parametrize(
    "url,expected",
    [
        ("http://localhost:8000", "http://localhost:8000"),
        ("http://127.0.0.1:9000/", "http://127.0.0.1:9000"),
        ("https://localhost", "https://localhost"),
    ],
)
def test_validate_base_url_allows_local(url: str, expected: str) -> None:
    assert validate_base_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://example.com",
        "http://localhost.evil.com:8000",
        "http://127.0.0.1.nip.io",
        "ftp://localhost:21",
        "http://0.0.0.0:8000",
        "http://192.168.1.10:8000",
        "http://localhost:8000\r\nInjected: 1",
    ],
)
def test_validate_base_url_refuses_non_local(url: str) -> None:
    with pytest.raises(SafetyError):
        validate_base_url(url)


@pytest.mark.parametrize(
    "path",
    [
        "",
        "items",
        "//evil.com/items",
        "http://evil.com/items",
        "/items\r\nX: y",
    ],
)
def test_validate_relative_path_rejects_unsafe(path: str) -> None:
    with pytest.raises(SafetyError):
        validate_relative_path(path)


def test_clamp_budget_caps_to_hard_limits() -> None:
    huge = Budget(
        max_requests=999_999,
        max_parallel=500,
        max_payload_bytes=500 * 1024 * 1024,
        timeout_s=999.0,
    )
    clamped = clamp_budget(huge, HARD_LIMITS, BreakLimits(hang_timeout_s=10.0))
    assert clamped.max_requests == 2000
    assert clamped.max_parallel == 50
    assert clamped.max_payload_bytes == 5 * 1024 * 1024
    assert clamped.timeout_s == 10.0

    smaller = Budget(max_requests=5, max_parallel=2, max_payload_bytes=1024, timeout_s=1.5)
    assert clamp_budget(smaller, HARD_LIMITS, BreakLimits(hang_timeout_s=10.0)) == smaller


def test_check_payload_size() -> None:
    check_payload_size(b"abc", 3)
    with pytest.raises(PayloadTooLargeError):
        check_payload_size(b"abcd", 3)
