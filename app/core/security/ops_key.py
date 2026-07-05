from app.core.security.api_key import is_api_key_valid, verify_api_key_match


def validate_ops_key_config(ops_api_key: str, app_env: str) -> None:
    if not is_api_key_valid(ops_api_key, app_env=app_env):
        raise ValueError(
            "OPS_API_KEY is missing, weak, or uses a forbidden default value. "
            "Set a strong unique ops key via environment variables.",
        )


def verify_ops_key_match(provided: str, expected: str) -> bool:
    return verify_api_key_match(provided, expected)


__all__ = [
    "validate_ops_key_config",
    "verify_ops_key_match",
]
