def enum_values(enum_class: type) -> list[str]:
    return [member.value for member in enum_class]  # type: ignore[attr-defined]
