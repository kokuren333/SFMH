"""The deliberately small output-schema subset required by M1."""
import math

from harness.errors import SchemaError


def validate(value, schema, path="$"):
    if schema is True:
        return
    if schema is False:
        raise SchemaError(f"{path}: forbidden value")
    types = {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "integer": lambda v: type(v) is int,
        "number": lambda v: type(v) in (int, float) and math.isfinite(v),
        "boolean": lambda v: type(v) is bool,
        "null": lambda v: v is None,
    }
    expected = schema.get("type")
    if expected:
        expected = [expected] if isinstance(expected, str) else expected
        if not any(types[t](value) for t in expected):
            raise SchemaError(f"{path}: wrong type")
    if "enum" in schema and not any(value == x and (type(value) is type(x) or
            type(value) in (int, float) and type(x) in (int, float)) for x in schema["enum"]):
        raise SchemaError(f"{path}: outside enum")
    if isinstance(value, dict):
        if any(k not in value for k in schema.get("required", [])):
            raise SchemaError(f"{path}: missing required property")
        properties = schema.get("properties", {})
        for key, child in value.items():
            if key in properties:
                validate(child, properties[key], path + "." + key)
            elif schema.get("additionalProperties") is False:
                raise SchemaError(f"{path}: additional property")
            elif isinstance(schema.get("additionalProperties"), dict):
                validate(child, schema["additionalProperties"], path + ".*")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            raise SchemaError(f"{path}: too few items")
        for index, child in enumerate(value):
            validate(child, schema.get("items", {}), f"{path}[{index}]")
