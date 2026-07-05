import pytest

from app.core.validation.metadata import (
    ensure_metadata_json_serializable,
    validate_json_safe_metadata,
)


def test_valid_metadata() -> None:
    result = ensure_metadata_json_serializable({"order": "123", "count": 1})
    assert result == {"order": "123", "count": 1}


def test_nested_metadata() -> None:
    result = ensure_metadata_json_serializable({"a": {"b": {"c": "ok"}}})
    assert result["a"]["b"]["c"] == "ok"


def test_depth_exceeded() -> None:
    deep = {"l1": {"l2": {"l3": {"l4": "too deep"}}}}
    with pytest.raises(ValueError, match="nesting depth"):
        validate_json_safe_metadata(deep)


def test_too_many_keys() -> None:
    with pytest.raises(ValueError, match="maximum number of keys"):
        validate_json_safe_metadata({f"k{i}": i for i in range(51)})


def test_unsupported_type() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        validate_json_safe_metadata({"bad": object()})


def test_string_too_long() -> None:
    with pytest.raises(ValueError, match="maximum length"):
        validate_json_safe_metadata({"x": "a" * 1025})
