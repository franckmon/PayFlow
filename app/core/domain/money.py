from decimal import Decimal


def serialize_amount(amount: Decimal | str) -> str:
    """Format a monetary amount as a decimal string for JSON payloads."""
    if isinstance(amount, str):
        return amount
    return str(amount)
