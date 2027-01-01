"""Step template expansion ($list, $text, {var}, 1-based {i}, {n}) and JSON Pointer saves."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from percuss.models import MAX_PAYLOAD_BYTES_DEFAULT, Step
from percuss.safety import PayloadTooLargeError, check_payload_size, validate_relative_path

_WHOLE_PLACEHOLDER_RE = re.compile(r"^\{([A-Za-z_][A-Za-z0-9_]*(?:\[(?:j|[0-9]+)\])?)\}$")
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*(?:\[(?:j|[0-9]+)\])?)\}")
_INDEXED_VAR_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\[(j|[0-9]+)\]$")


class TemplateError(ValueError):
    """Raised when a step template placeholder or macro is invalid."""


class PointerError(TemplateError):
    """Raised when an RFC 6901 JSON Pointer cannot be resolved."""


@dataclass(frozen=True)
class RenderedRequest:
    method: str
    path: str
    query: dict[str, Any]
    body_bytes: bytes | None


def validate_json_pointer(pointer: str) -> None:
    """Verify basic RFC 6901 syntax (empty string or starts with '/')."""
    if not isinstance(pointer, str):
        raise PointerError(f"JSON Pointer must be a string, got {type(pointer).__name__}")
    if pointer != "" and not pointer.startswith("/"):
        raise PointerError(f"JSON Pointer must start with '/': got {pointer!r}")


def resolve_json_pointer(data: Any, pointer: str) -> Any:
    """Resolve an RFC 6901 JSON Pointer against parsed JSON data."""
    validate_json_pointer(pointer)
    if pointer == "":
        return data
    current = data
    for raw_token in pointer[1:].split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            if token not in current:
                raise PointerError(f"Pointer {pointer!r}: key {token!r} not found")
            current = current[token]
        elif isinstance(current, list):
            if not token.isdigit():
                raise PointerError(f"Pointer {pointer!r}: invalid list index {token!r}")
            idx = int(token)
            if idx < 0 or idx >= len(current):
                raise PointerError(f"Pointer {pointer!r}: index {idx} out of range")
            current = current[idx]
        else:
            raise PointerError(
                f"Pointer {pointer!r}: cannot descend into {type(current).__name__} at {token!r}"
            )
    return current


def _lookup_var(name: str, variables: dict[str, Any], send_index: int, ramp_size: int | None) -> Any:
    if name == "i":
        return send_index
    if name == "n":
        if ramp_size is None:
            raise TemplateError("Placeholder '{n}' used outside a ramp probe")
        return ramp_size
    if name == "j":
        if "j" not in variables:
            raise TemplateError("Placeholder '{j}' used outside a '$list' expansion")
        return variables["j"]
    indexed = _INDEXED_VAR_RE.match(name)
    if indexed:
        base_name, raw_idx = indexed.group(1), indexed.group(2)
        if base_name not in variables:
            raise TemplateError(f"Undefined template variable '{{{base_name}}}'")
        container = variables[base_name]
        if not isinstance(container, list):
            raise TemplateError(f"Template variable '{{{base_name}}}' is not a list")
        if raw_idx == "j":
            if "j" not in variables:
                raise TemplateError(f"Placeholder '{{{name}}}' used outside a '$list' expansion")
            idx = int(variables["j"])
        else:
            idx = int(raw_idx)
        if idx < 0 or idx >= len(container):
            raise TemplateError(
                f"Index {idx} out of range for list variable '{{{base_name}}}' (len={len(container)})"
            )
        return container[idx]
    if name in variables:
        return variables[name]
    raise TemplateError(f"Undefined template variable '{{{name}}}'")


def _render_string(
    template: str,
    variables: dict[str, Any],
    send_index: int,
    ramp_size: int | None,
) -> Any:
    whole = _WHOLE_PLACEHOLDER_RE.match(template)
    if whole:
        return _lookup_var(whole.group(1), variables, send_index, ramp_size)

    def replace(match: re.Match[str]) -> str:
        val = _lookup_var(match.group(1), variables, send_index, ramp_size)
        return str(val)

    return _PLACEHOLDER_RE.sub(replace, template)


def _render_count(
    raw_count: Any,
    variables: dict[str, Any],
    send_index: int,
    ramp_size: int | None,
) -> int:
    resolved = render_value(raw_count, variables, send_index, ramp_size)
    if isinstance(resolved, bool) or not isinstance(resolved, (int, float)):
        if isinstance(resolved, str) and resolved.isdigit():
            resolved = int(resolved)
        else:
            raise TemplateError(f"Macro count must be a non-negative integer, got {resolved!r}")
    count = int(resolved)
    if count < 0:
        raise TemplateError(f"Macro count must be non-negative, got {count}")
    return count


def render_value(
    value: Any,
    variables: dict[str, Any],
    send_index: int,
    ramp_size: int | None = None,
    max_payload_bytes: int = MAX_PAYLOAD_BYTES_DEFAULT,
) -> Any:
    """Recursively expand placeholders and ``$list``/``$text`` macros.

    Estimates serialized size for ``$list`` and ``$text`` before allocating huge
    objects so a single oversized macro cannot exhaust memory.
    """
    if isinstance(value, str):
        return _render_string(value, variables, send_index, ramp_size)
    if isinstance(value, list):
        return [
            render_value(item, variables, send_index, ramp_size, max_payload_bytes)
            for item in value
        ]
    if isinstance(value, dict):
        if list(value.keys()) == ["$list"]:
            spec = value["$list"]
            if not isinstance(spec, dict) or "of" not in spec or "count" not in spec:
                raise TemplateError("'$list' requires object with 'of' and 'count'")
            count = _render_count(spec["count"], variables, send_index, ramp_size)
            if count == 0:
                return []
            first_item = render_value(
                spec["of"], {**variables, "j": 0}, send_index, ramp_size, max_payload_bytes
            )
            last_item = (
                render_value(
                    spec["of"], {**variables, "j": count - 1}, send_index, ramp_size, max_payload_bytes
                )
                if count > 1
                else first_item
            )
            first_bytes = len(json.dumps(first_item, separators=(",", ":")).encode("utf-8"))
            last_bytes = len(json.dumps(last_item, separators=(",", ":")).encode("utf-8"))
            sample_bytes = max(first_bytes, last_bytes)
            estimated = count * (sample_bytes + 1)
            if estimated > max_payload_bytes:
                raise PayloadTooLargeError(
                    f"Estimated '$list' payload ({estimated} bytes) exceeds cap of {max_payload_bytes} bytes"
                )
            return [
                render_value(
                    spec["of"], {**variables, "j": j}, send_index, ramp_size, max_payload_bytes
                )
                for j in range(count)
            ]

        if list(value.keys()) == ["$text"]:
            spec = value["$text"]
            if not isinstance(spec, dict) or "of" not in spec or "count" not in spec:
                raise TemplateError("'$text' requires object with 'of' and 'count'")
            unit = render_value(spec["of"], variables, send_index, ramp_size, max_payload_bytes)
            if not isinstance(unit, str):
                raise TemplateError("'$text.of' must be a string")
            count = _render_count(spec["count"], variables, send_index, ramp_size)
            if "prefix" in spec and spec["prefix"] is not None:
                prefix = render_value(spec["prefix"], variables, send_index, ramp_size, max_payload_bytes)
                if not isinstance(prefix, str):
                    prefix = str(prefix)
                rem = max(0, count - len(prefix))
                estimated = len(prefix.encode("utf-8")) + len(unit.encode("utf-8")) * rem
                if estimated > max_payload_bytes:
                    raise PayloadTooLargeError(
                        f"Estimated '$text' payload ({estimated} bytes) exceeds cap of {max_payload_bytes} bytes"
                    )
                if not unit:
                    return prefix[:count]
                repeats = rem if len(unit) == 1 else (rem + len(unit) - 1) // len(unit)
                return (prefix + unit * repeats)[:count]
            estimated = len(unit.encode("utf-8")) * count
            if estimated > max_payload_bytes:
                raise PayloadTooLargeError(
                    f"Estimated '$text' payload ({estimated} bytes) exceeds cap of {max_payload_bytes} bytes"
                )
            return unit * count

        if list(value.keys()) == ["$seq"]:
            spec = value["$seq"]
            if not isinstance(spec, dict) or "start" not in spec or "step" not in spec:
                raise TemplateError("'$seq' requires object with 'start' and 'step'")
            start = spec["start"]
            step = spec["step"]
            if isinstance(start, bool) or not isinstance(start, (int, float)):
                raise TemplateError(f"'$seq.start' must be numeric, got {start!r}")
            if isinstance(step, bool) or not isinstance(step, (int, float)):
                raise TemplateError(f"'$seq.step' must be numeric, got {step!r}")
            mod = spec.get("mod")
            if mod is not None:
                if isinstance(mod, bool) or not isinstance(mod, int) or mod <= 0:
                    raise TemplateError(f"'$seq.mod' must be a positive integer, got {mod!r}")
            idx = max(0, send_index - 1)
            if mod is not None:
                idx = idx % mod
            if isinstance(start, int) and isinstance(step, int):
                return int(start + idx * step)
            return round(float(start) + idx * float(step), 6)

        return {
            str(k): render_value(v, variables, send_index, ramp_size, max_payload_bytes)
            for k, v in value.items()
        }
    return value


def render_step(
    step: Step,
    variables: dict[str, Any],
    send_index: int,
    ramp_size: int | None = None,
    max_payload_bytes: int = MAX_PAYLOAD_BYTES_DEFAULT,
) -> RenderedRequest:
    """Render one step into a concrete validated HTTP request description."""
    rendered_path = _render_string(step.path, variables, send_index, ramp_size)
    if not isinstance(rendered_path, str):
        rendered_path = str(rendered_path)
    validated_path = validate_relative_path(rendered_path)

    rendered_query = render_value(step.query, variables, send_index, ramp_size, max_payload_bytes)
    if not isinstance(rendered_query, dict):
        raise TemplateError("Step 'query' must render to a JSON object")

    method = step.method.upper()
    has_body = method in {"POST", "PUT", "PATCH"} or (step.json is not None and step.json != {})
    body_bytes: bytes | None = None
    if has_body:
        rendered_json = render_value(step.json, variables, send_index, ramp_size, max_payload_bytes)
        body_bytes = json.dumps(rendered_json, separators=(",", ":")).encode("utf-8")
        check_payload_size(body_bytes, max_payload_bytes)

    return RenderedRequest(
        method=method,
        path=validated_path,
        query=rendered_query,
        body_bytes=body_bytes,
    )


def _replace_ramp_token(value: Any, ramp_size: int) -> Any:
    if isinstance(value, str):
        if value == "{n}":
            return ramp_size
        return value.replace("{n}", str(ramp_size))
    if isinstance(value, list):
        return [_replace_ramp_token(item, ramp_size) for item in value]
    if isinstance(value, dict):
        return {k: _replace_ramp_token(v, ramp_size) for k, v in value.items()}
    return value


def substitute_ramp_size(step: Step, ramp_size: int) -> Step:
    """Replace only ``{n}`` in a step, keeping ``$list``/``$text``/``{i}``/``{var}`` compact."""
    return Step(
        method=step.method,
        path=_replace_ramp_token(step.path, ramp_size),
        query=_replace_ramp_token(step.query, ramp_size),
        json=_replace_ramp_token(step.json, ramp_size),
        repeat=step.repeat,
        parallel=step.parallel,
        save=dict(step.save),
        save_collect=dict(step.save_collect),
        expected_statuses=list(step.expected_statuses),
    )


def _extract_placeholders(value: Any, found: list[str]) -> None:
    if isinstance(value, str):
        for match in _PLACEHOLDER_RE.finditer(value):
            raw_name = match.group(1)
            base_name = raw_name.split("[", 1)[0]
            if base_name not in {"i", "j", "n"}:
                found.append(base_name)
    elif isinstance(value, list):
        for item in value:
            _extract_placeholders(item, found)
    elif isinstance(value, dict):
        for v in value.values():
            _extract_placeholders(v, found)


def find_undefined_variables(
    setup: list[Step],
    steps: list[Step],
    *,
    kind: str,
) -> list[str]:
    """Return deduplicated ``{var}`` base names referenced before being saved (RB-1 / ADR 0015)."""
    defined: set[str] = set()
    missing: list[str] = []
    seen_missing: set[str] = set()

    def _check_step(step: Step) -> None:
        refs: list[str] = []
        _extract_placeholders(step.path, refs)
        _extract_placeholders(step.query, refs)
        _extract_placeholders(step.json, refs)
        for name in refs:
            if name not in defined and name not in seen_missing:
                seen_missing.add(name)
                missing.append(name)

    for step in setup:
        _check_step(step)
        defined.update(step.save.keys())
        defined.update(step.save_collect.keys())

    if kind in {"mixed", "workload", "soak"}:
        for step in steps:
            _check_step(step)
    else:
        for step in steps:
            _check_step(step)
            defined.update(step.save.keys())
            defined.update(step.save_collect.keys())

    return missing


def validate_macro_syntax(value: Any) -> None:
    """Check that ``$list`` / ``$text`` / JSON structure is well-formed (without allocating)."""
    if isinstance(value, list):
        for item in value:
            validate_macro_syntax(item)
        return
    if isinstance(value, dict):
        if "$list" in value:
            if list(value.keys()) != ["$list"]:
                raise TemplateError("'$list' macro object must not contain sibling keys")
            spec = value["$list"]
            if not isinstance(spec, dict) or "of" not in spec or "count" not in spec:
                raise TemplateError("'$list' requires object with 'of' and 'count'")
            cnt = spec["count"]
            if not (isinstance(cnt, int) and not isinstance(cnt, bool) and cnt >= 0) and cnt != "{n}":
                raise TemplateError(f"'$list.count' must be a non-negative int or '{{n}}', got {cnt!r}")
            validate_macro_syntax(spec["of"])
            return
        if "$text" in value:
            if list(value.keys()) != ["$text"]:
                raise TemplateError("'$text' macro object must not contain sibling keys")
            spec = value["$text"]
            if not isinstance(spec, dict) or "of" not in spec or "count" not in spec:
                raise TemplateError("'$text' requires object with 'of' and 'count'")
            if not isinstance(spec["of"], str):
                raise TemplateError("'$text.of' must be a string")
            if "prefix" in spec and spec["prefix"] is not None and not isinstance(spec["prefix"], str):
                raise TemplateError("'$text.prefix' must be a string")
            cnt = spec["count"]
            if not (isinstance(cnt, int) and not isinstance(cnt, bool) and cnt >= 0) and cnt != "{n}":
                raise TemplateError(f"'$text.count' must be a non-negative int or '{{n}}', got {cnt!r}")
            return
        if "$seq" in value:
            if list(value.keys()) != ["$seq"]:
                raise TemplateError("'$seq' macro object must not contain sibling keys")
            spec = value["$seq"]
            if not isinstance(spec, dict) or "start" not in spec or "step" not in spec:
                raise TemplateError("'$seq' requires object with 'start' and 'step'")
            start, step = spec["start"], spec["step"]
            if isinstance(start, bool) or not isinstance(start, (int, float)):
                raise TemplateError(f"'$seq.start' must be numeric, got {start!r}")
            if isinstance(step, bool) or not isinstance(step, (int, float)):
                raise TemplateError(f"'$seq.step' must be numeric, got {step!r}")
            mod = spec.get("mod")
            if mod is not None and (isinstance(mod, bool) or not isinstance(mod, int) or mod <= 0):
                raise TemplateError(f"'$seq.mod' must be a positive integer, got {mod!r}")
            return
        for v in value.values():
            validate_macro_syntax(v)
