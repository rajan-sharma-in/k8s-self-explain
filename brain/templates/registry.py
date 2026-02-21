from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field


class TemplateSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    description: str
    examples: List[str] = Field(default_factory=list)
    required_primitives: List[str] = Field(default_factory=list)
    param_schema: Dict[str, Any] = Field(default_factory=dict)


class TemplateValidationError(ValueError):
    pass


def _schema_path() -> Path:
    return Path(__file__).with_name("templates.json")


@lru_cache(maxsize=1)
def load_templates() -> Dict[str, TemplateSpec]:
    raw = json.loads(_schema_path().read_text())
    specs = [TemplateSpec.model_validate(row) for row in raw]
    return {spec.id: spec for spec in specs}


def template_ids() -> List[str]:
    return sorted(load_templates().keys())


def get_template(template_id: str) -> Optional[TemplateSpec]:
    if not template_id:
        return None
    return load_templates().get(str(template_id).strip().upper())


def templates_summary(limit_examples: int = 1) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for spec in load_templates().values():
        props = sorted(((spec.param_schema or {}).get("properties") or {}).keys())
        required = list(((spec.param_schema or {}).get("required") or []))
        rows.append(
            {
                "id": spec.id,
                "description": spec.description,
                "examples": list(spec.examples[:limit_examples]),
                "required_params": required,
                "param_hints": props[:8],
            }
        )
    return sorted(rows, key=lambda r: r["id"])


def _type_ok(value: Any, type_name: str) -> bool:
    if type_name == "null":
        return value is None
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    return False


def _check_type(value: Any, expected: Any) -> bool:
    if isinstance(expected, str):
        return _type_ok(value, expected)
    if isinstance(expected, list):
        return any(_type_ok(value, token) for token in expected)
    return True


def validate_against_schema(data: Dict[str, Any], schema: Dict[str, Any], prefix: str = "") -> List[str]:
    errors: List[str] = []
    expected_type = schema.get("type")
    if expected_type and not _check_type(data, expected_type):
        return [f"{prefix or 'value'} has wrong type; expected {expected_type}"]

    if not isinstance(data, dict):
        return [f"{prefix or 'value'} must be an object"]

    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    additional = schema.get("additionalProperties", True)

    for key in required:
        if key not in data:
            errors.append(f"missing required field: {prefix + key if prefix else key}")

    if additional is False:
        for key in data.keys():
            if key not in properties:
                errors.append(f"unexpected field: {prefix + key if prefix else key}")

    for key, value in data.items():
        prop = properties.get(key)
        if not isinstance(prop, dict):
            continue
        pfx = f"{prefix}{key}." if prefix else f"{key}."
        if "type" in prop and not _check_type(value, prop.get("type")):
            errors.append(f"{prefix + key if prefix else key} has wrong type")
            continue
        enum_vals = prop.get("enum")
        if enum_vals and value not in enum_vals:
            errors.append(f"{prefix + key if prefix else key} must be one of {enum_vals}")
            continue
        if isinstance(value, dict) and prop.get("type") in ("object", ["object", "null"], ["null", "object"]):
            nested_props = prop.get("properties")
            if nested_props is not None:
                nested_schema = {
                    "type": "object",
                    "properties": nested_props,
                    "required": prop.get("required") or [],
                    "additionalProperties": prop.get("additionalProperties", True),
                }
                errors.extend(validate_against_schema(value, nested_schema, prefix=pfx))
    return errors


def validate_template_params(template_id: str, params: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[str]]:
    spec = get_template(template_id)
    if spec is None:
        return {}, [f"unknown template_id: {template_id}"]
    payload = dict(params or {})
    schema = spec.param_schema or {"type": "object"}
    errs = validate_against_schema(payload, schema)
    return payload, errs
