from __future__ import annotations

import json
from typing import Any


class RabbitMqTopologyMismatchError(RuntimeError):
    """Raised when an existing queue conflicts with expected arguments in production."""

    def __init__(
        self,
        *,
        queue_name: str,
        expected_arguments: dict[str, Any],
        broker_error: str,
    ) -> None:
        self.queue_name = queue_name
        self.expected_arguments = expected_arguments
        self.broker_error = broker_error
        super().__init__(self._format_message())

    def _format_message(self) -> str:
        expected = json.dumps(self.expected_arguments, sort_keys=True, indent=2)
        return (
            "RabbitMQ topology mismatch detected.\n\n"
            "Automatic queue recreation is disabled in production because it may "
            "cause message loss.\n\n"
            "Please perform a manual topology migration.\n\n"
            f"Queue: {self.queue_name}\n\n"
            f"Expected arguments:\n{expected}\n\n"
            f"Actual arguments:\n{self.broker_error}"
        )
