import json
from typing import Any

MAX_METADATA_KEYS = 50
MAX_METADATA_DEPTH = 3
MAX_METADATA_STRING_LENGTH = 1024
ALLOWED_METADATA_TYPES = (str, int, float, bool, type(None))


def validate_json_safe_metadata(value: Any, *, depth: int = 0) -> Any:
    if depth > MAX_METADATA_DEPTH:
        raise ValueError("metadata exceeds maximum nesting depth")

    if isinstance(value, dict):
        if len(value) > MAX_METADATA_KEYS:
            raise ValueError("metadata exceeds maximum number of keys")
        return {
            str(key): validate_json_safe_metadata(item, depth=depth + 1)
            for key, item in value.items()
        }

    if isinstance(value, list):
        return [validate_json_safe_metadata(item, depth=depth + 1) for item in value]

    if isinstance(value, str):
        if len(value) > MAX_METADATA_STRING_LENGTH:
            raise ValueError("metadata string value exceeds maximum length")
        return value

    if isinstance(value, ALLOWED_METADATA_TYPES):
        return value

    raise ValueError("metadata contains unsupported value types")


def ensure_metadata_json_serializable(metadata: dict[str, Any]) -> dict[str, Any]:
    validated = validate_json_safe_metadata(metadata)
    if not isinstance(validated, dict):
        raise ValueError("metadata must be a dictionary")
    json.dumps(validated)
    return validated
