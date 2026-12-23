"""Dependency-free JSON Schema (Draft 2020-12 subset) validator.

The project runtime ships without the third-party ``jsonschema`` package, while
the frozen contracts in ``contracts/`` are Draft 2020-12 JSON Schemas.  This
module implements the keyword subset those contracts actually use, so the graph
builder and offline tests can validate artifacts without network access or extra
dependencies:

    $ref (local only), $defs, type, const, enum, required, properties,
    patternProperties, additionalProperties, items, minItems, maxItems,
    uniqueItems, minProperties, maxProperties, minimum, maximum,
    exclusiveMinimum, exclusiveMaximum, minLength, maxLength, pattern,
    allOf, anyOf, oneOf, not, if/then/else, boolean schemas.

Annotations (``$schema``, ``$id``, ``title``, ``description``, ``format``,
``examples``, ``default``) are ignored.  When ``jsonschema`` is available in
another interpreter (for example the local Anaconda Python), it should still be
used for independent cross-checks; this module is the reproducible baseline for
the project runtime.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "SchemaError",
    "ValidationError",
    "validate_instance",
    "validate_jsonl_events",
    "is_valid",
]


class SchemaError(ValueError):
    """Raised when the schema itself cannot be interpreted (for example a bad $ref)."""


@dataclass(frozen=True)
class ValidationError:
    """One schema violation with a JSON-path-like location."""

    path: tuple[Any, ...]
    message: str
    keyword: str | None = None

    def pointer(self) -> str:
        if not self.path:
            return "$"
        rendered = "$"
        for part in self.path:
            if isinstance(part, int) and not isinstance(part, bool):
                rendered += f"[{part}]"
            elif isinstance(part, str) and part.isidentifier():
                rendered += f".{part}"
            else:
                rendered += f"[{part!r}]"
        return rendered

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.pointer(), "message": self.message, "keyword": self.keyword}

    def __str__(self) -> str:
        return f"{self.pointer()}: {self.message}"


def _is_integer(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and value.is_integer()


def _is_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return _is_integer(value)
    if expected == "number":
        return _is_number(value)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return False


def _json_equal(left: Any, right: Any) -> bool:
    """JSON-aware equality (True/False are not equal to 1/0)."""

    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if _is_number(left) and _is_number(right):
        return float(left) == float(right)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_json_equal(left[k], right[k]) for k in left)
    if type(left) is not type(right):
        return False
    return left == right


def _decode_pointer_token(token: str) -> str:
    return token.replace("~1", "/").replace("~0", "~")


def _resolve_ref(ref: Any, root: Mapping[str, Any]) -> Any:
    if not isinstance(ref, str) or not ref.startswith("#"):
        raise SchemaError(f"only local $ref values are supported, got {ref!r}")
    if ref == "#":
        return root
    if not ref.startswith("#/"):
        raise SchemaError(f"unsupported $ref {ref!r}")
    node: Any = root
    for raw in ref[2:].split("/"):
        token = _decode_pointer_token(raw)
        if isinstance(node, Mapping):
            if token not in node:
                raise SchemaError(f"unresolved $ref {ref!r} (missing key {token!r})")
            node = node[token]
        elif isinstance(node, Sequence) and not isinstance(node, (str, bytes)):
            try:
                node = node[int(token)]
            except (ValueError, IndexError) as exc:
                raise SchemaError(f"unresolved $ref {ref!r} (bad index {token!r})") from exc
        else:
            raise SchemaError(f"unresolved $ref {ref!r} (cannot descend into {type(node).__name__})")
    return node


def _check_schema_node(schema: Any) -> None:
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise SchemaError(f"schema node must be an object or boolean, got {type(schema).__name__}")


def validate_instance(
    instance: Any,
    schema: Any,
    *,
    root_schema: Mapping[str, Any] | None = None,
    path: tuple[Any, ...] = (),
    errors: list[ValidationError] | None = None,
) -> list[ValidationError]:
    """Validate ``instance`` against ``schema`` and return all violations.

    ``root_schema`` is required only for recursive calls; top-level callers pass
    the schema document itself so local ``$ref`` pointers resolve.
    """

    _check_schema_node(schema)
    if errors is None:
        errors = []
    if root_schema is None:
        root_schema = schema if isinstance(schema, Mapping) else {}
    elif not isinstance(root_schema, Mapping):
        raise SchemaError("root_schema must be a mapping")

    if schema is True:
        return errors
    if schema is False:
        errors.append(ValidationError(path, "schema is false and rejects every value", "false"))
        return errors

    assert isinstance(schema, dict)

    # $ref: in Draft 2020-12 sibling keywords still apply after resolving.
    if "$ref" in schema:
        try:
            target = _resolve_ref(schema["$ref"], root_schema)
        except SchemaError as exc:
            errors.append(ValidationError(path, str(exc), "$ref"))
            return errors
        validate_instance(instance, target, root_schema=root_schema, path=path, errors=errors)

    if "type" in schema:
        expected = schema["type"]
        expected_list = [expected] if isinstance(expected, str) else list(expected)
        unknown = [item for item in expected_list if item not in {"object", "array", "string", "integer", "number", "boolean", "null"}]
        if unknown:
            raise SchemaError(f"unknown type keyword value(s): {unknown!r}")
        if not any(_matches_type(instance, item) for item in expected_list):
            errors.append(
                ValidationError(
                    path,
                    f"{json.dumps(instance, ensure_ascii=False)[:80]} is not of type {expected!r}",
                    "type",
                )
            )
            # Further keywords are unreliable on the wrong type; stop this branch.
            return errors

    if "const" in schema and not _json_equal(instance, schema["const"]):
        errors.append(ValidationError(path, f"must equal const {schema['const']!r}", "const"))

    if "enum" in schema:
        allowed = schema["enum"]
        if not any(_json_equal(instance, item) for item in allowed):
            errors.append(ValidationError(path, f"must be one of {allowed!r}", "enum"))

    for keyword in ("allOf",):
        if keyword in schema:
            for subschema in schema[keyword]:
                validate_instance(instance, subschema, root_schema=root_schema, path=path, errors=errors)

    if "anyOf" in schema:
        branches = list(schema["anyOf"])
        branch_errors = [validate_instance(instance, sub, root_schema=root_schema, path=path, errors=[]) for sub in branches]
        if not any(not item for item in branch_errors):
            errors.append(ValidationError(path, "does not match any schema in anyOf", "anyOf"))

    if "oneOf" in schema:
        branches = list(schema["oneOf"])
        matches = sum(1 for sub in branches if not validate_instance(instance, sub, root_schema=root_schema, path=path, errors=[]))
        if matches != 1:
            errors.append(ValidationError(path, f"must match exactly one schema in oneOf (matched {matches})", "oneOf"))

    if "not" in schema:
        if not validate_instance(instance, schema["not"], root_schema=root_schema, path=path, errors=[]):
            errors.append(ValidationError(path, "must not match the schema in 'not'", "not"))

    if "if" in schema:
        condition_ok = not validate_instance(instance, schema["if"], root_schema=root_schema, path=path, errors=[])
        branch = schema.get("then") if condition_ok else schema.get("else")
        if branch is not None:
            validate_instance(instance, branch, root_schema=root_schema, path=path, errors=errors)

    if isinstance(instance, dict):
        for name in schema.get("required", []):
            if name not in instance:
                errors.append(ValidationError(path, f"missing required property {name!r}", "required"))

        properties = schema.get("properties", {})
        pattern_properties = schema.get("patternProperties", {})
        matched_keys: set[str] = set()
        for name, subschema in properties.items():
            if name in instance:
                matched_keys.add(name)
                validate_instance(instance[name], subschema, root_schema=root_schema, path=path + (name,), errors=errors)
        for pattern, subschema in pattern_properties.items():
            try:
                regex = re.compile(pattern)
            except re.error as exc:
                raise SchemaError(f"invalid patternProperties regex {pattern!r}: {exc}") from exc
            for name, value in instance.items():
                if regex.search(name):
                    matched_keys.add(name)
                    validate_instance(value, subschema, root_schema=root_schema, path=path + (name,), errors=errors)
        if "additionalProperties" in schema:
            additional = schema["additionalProperties"]
            extras = [name for name in instance if name not in matched_keys]
            if additional is False:
                for name in extras:
                    errors.append(ValidationError(path, f"additional property {name!r} is not allowed", "additionalProperties"))
            elif isinstance(additional, dict):
                for name in extras:
                    validate_instance(instance[name], additional, root_schema=root_schema, path=path + (name,), errors=errors)

        if "minProperties" in schema and len(instance) < schema["minProperties"]:
            errors.append(ValidationError(path, f"must have at least {schema['minProperties']} properties", "minProperties"))
        if "maxProperties" in schema and len(instance) > schema["maxProperties"]:
            errors.append(ValidationError(path, f"must have at most {schema['maxProperties']} properties", "maxProperties"))

    if isinstance(instance, list):
        items = schema.get("items")
        if isinstance(items, dict) or isinstance(items, bool):
            for index, value in enumerate(instance):
                validate_instance(value, items, root_schema=root_schema, path=path + (index,), errors=errors)
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(ValidationError(path, f"must have at least {schema['minItems']} items", "minItems"))
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(ValidationError(path, f"must have at most {schema['maxItems']} items", "maxItems"))
        if schema.get("uniqueItems") is True:
            for i in range(len(instance)):
                for j in range(i + 1, len(instance)):
                    if _json_equal(instance[i], instance[j]):
                        errors.append(ValidationError(path, f"items {i} and {j} are equal (uniqueItems)", "uniqueItems"))
                        break
                else:
                    continue
                break

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(ValidationError(path, f"string is shorter than minLength {schema['minLength']}", "minLength"))
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(ValidationError(path, f"string is longer than maxLength {schema['maxLength']}", "maxLength"))
        if "pattern" in schema:
            try:
                regex = re.compile(schema["pattern"])
            except re.error as exc:
                raise SchemaError(f"invalid pattern regex {schema['pattern']!r}: {exc}") from exc
            if regex.search(instance) is None:
                errors.append(ValidationError(path, f"does not match pattern {schema['pattern']!r}", "pattern"))

    if _is_number(instance):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(ValidationError(path, f"{instance!r} is less than minimum {schema['minimum']!r}", "minimum"))
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(ValidationError(path, f"{instance!r} is greater than maximum {schema['maximum']!r}", "maximum"))
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            errors.append(ValidationError(path, f"{instance!r} is not greater than exclusiveMinimum {schema['exclusiveMinimum']!r}", "exclusiveMinimum"))
        if "exclusiveMaximum" in schema and instance >= schema["exclusiveMaximum"]:
            errors.append(ValidationError(path, f"{instance!r} is not less than exclusiveMaximum {schema['exclusiveMaximum']!r}", "exclusiveMaximum"))

    return errors


def is_valid(instance: Any, schema: Any) -> bool:
    return not validate_instance(instance, schema)


def validate_jsonl_events(events: Iterable[Mapping[str, Any]], schema: Any) -> list[ValidationError]:
    """Validate each JSONL event object; paths are prefixed with the 0-based line index."""

    errors: list[ValidationError] = []
    for index, event in enumerate(events):
        for error in validate_instance(event, schema, root_schema=schema):
            errors.append(ValidationError((index, *error.path), error.message, error.keyword))
    return errors
