from __future__ import annotations

from httpx import Response


def assert_json_has_keys(response: Response, *keys: str) -> dict:
    assert response.status_code < 500, response.text
    body = response.json()
    for key in keys:
        assert key in body, f"missing '{key}' in {body}"
    return body


def assert_payment_created(response: Response, *, expected_status: int = 202) -> dict:
    assert response.status_code == expected_status, response.text
    return assert_json_has_keys(response, "payment_id", "status")
