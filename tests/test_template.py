"""Tests for template.py placeholders, macros, and RFC 6901 JSON Pointers."""

from __future__ import annotations

import json

import pytest

from percuss.models import Step
from percuss.safety import PayloadTooLargeError
from percuss.template import (
    PointerError,
    TemplateError,
    render_step,
    resolve_json_pointer,
    substitute_ramp_size,
    validate_macro_syntax,
)


def test_json_pointer_resolution() -> None:
    data = {"id": 42, "items": [{"a/b": "slash", "c~d": "tilde"}]}
    assert resolve_json_pointer(data, "/id") == 42
    assert resolve_json_pointer(data, "/items/0/a~1b") == "slash"
    assert resolve_json_pointer(data, "/items/0/c~0d") == "tilde"
    with pytest.raises(PointerError):
        resolve_json_pointer(data, "/missing")
    with pytest.raises(PointerError):
        resolve_json_pointer(data, "no-leading-slash")


def test_render_step_preserves_types_and_uses_1_based_i() -> None:
    step = Step(
        method="POST",
        path="/records/{tid}",
        query={"idx": "{i}"},
        json={"id": "{tid}", "name": "item-{i}", "items": {"$list": {"of": {"sku": "x"}, "count": "{n}"}}},
    )
    rendered = render_step(step, variables={"tid": 42}, send_index=1, ramp_size=3)
    assert rendered.path == "/records/42"
    assert rendered.query == {"idx": 1}
    assert rendered.body_bytes is not None
    body = json.loads(rendered.body_bytes.decode("utf-8"))
    assert body == {
        "id": 42,
        "name": "item-1",
        "items": [{"sku": "x"}, {"sku": "x"}, {"sku": "x"}],
    }


def test_render_text_and_payload_guard_before_allocation() -> None:
    step = Step(method="POST", path="/x", json={"text": {"$text": {"of": "a", "count": 5}}})
    rendered = render_step(step, variables={}, send_index=1)
    assert json.loads(rendered.body_bytes.decode("utf-8")) == {"text": "aaaaa"}

    huge = Step(method="POST", path="/x", json={"text": {"$text": {"of": "a", "count": 100_000_000}}})
    with pytest.raises(PayloadTooLargeError):
        render_step(huge, variables={}, send_index=1, max_payload_bytes=1024)


def test_substitute_ramp_size_keeps_macros_compact() -> None:
    step = Step(
        method="POST",
        path="/items",
        json={"items": {"$list": {"of": {"sku": "x"}, "count": "{n}"}}},
    )
    concrete = substitute_ramp_size(step, 1000)
    assert concrete.json == {"items": {"$list": {"of": {"sku": "x"}, "count": 1000}}}


def test_undefined_variable_and_invalid_macro() -> None:
    step = Step(method="GET", path="/items/{missing}")
    with pytest.raises(TemplateError):
        render_step(step, variables={}, send_index=1)

    with pytest.raises(TemplateError):
        validate_macro_syntax({"$list": {"of": "x", "count": -1}})
    with pytest.raises(TemplateError):
        validate_macro_syntax({"$text": {"of": 123, "count": 5}})
    with pytest.raises(TemplateError):
        validate_macro_syntax({"$list": {"of": "x", "count": 2}, "extra": True})


def test_text_prefix_and_seq_macro() -> None:
    step = Step(
        method="POST",
        path="/x",
        json={
            "note": {"$text": {"of": "a", "count": 10, "prefix": "u-{i}-"}},
            "short": {"$text": {"of": "a", "count": 3, "prefix": "u-{i}-"}},
            "int_seq": {"$seq": {"start": 10, "step": 2, "mod": 3}},
            "flt_seq": {"$seq": {"start": 0.5, "step": 0.25}},
        },
    )
    b1 = json.loads(render_step(step, variables={}, send_index=1).body_bytes.decode("utf-8"))
    b4 = json.loads(render_step(step, variables={}, send_index=4).body_bytes.decode("utf-8"))
    assert b1 == {"note": "u-1-aaaaaa", "short": "u-1", "int_seq": 10, "flt_seq": 0.5}
    assert len(b1["note"]) == 10
    assert b4 == {"note": "u-4-aaaaaa", "short": "u-4", "int_seq": 10, "flt_seq": 1.25}

    huge_prefixed = Step(
        method="POST",
        path="/x",
        json={"text": {"$text": {"of": "a", "count": 100_000_000, "prefix": "u-{i}-"}}},
    )
    with pytest.raises(PayloadTooLargeError):
        render_step(huge_prefixed, variables={}, send_index=1, max_payload_bytes=1024)

    validate_macro_syntax({"$text": {"of": "a", "count": 20, "prefix": "u-{i}-"}})
    validate_macro_syntax({"$seq": {"start": 1, "step": 1, "mod": 50}})
    with pytest.raises(TemplateError):
        validate_macro_syntax({"$seq": {"start": "1", "step": 1}})
    with pytest.raises(TemplateError):
        validate_macro_syntax({"$seq": {"start": 1, "step": 1, "mod": 0}})
    with pytest.raises(TemplateError):
        validate_macro_syntax({"$text": {"of": "a", "count": 5, "prefix": 123}})
