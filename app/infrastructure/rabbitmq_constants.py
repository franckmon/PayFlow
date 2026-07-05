EXCHANGE_NAME = "payments.exchange"
QUEUE_NAME = "payments.new"
ROUTING_KEY = "payments.new"
DLQ_QUEUE_NAME = "payments.dlq"
DLQ_ROUTING_KEY = "payments.dlq"


def main_queue_arguments(*, max_length: int, enabled: bool = True) -> dict[str, object]:
    if not enabled:
        return {}
    return {
        "x-max-length": max_length,
        "x-overflow": "reject-publish",
    }


def dlq_queue_arguments(
    *,
    max_length: int,
    message_ttl_ms: int,
    enabled: bool = True,
) -> dict[str, object]:
    args: dict[str, object] = {}
    if enabled:
        args.update(
            {
                "x-max-length": max_length,
                "x-overflow": "reject-publish",
            },
        )
    if message_ttl_ms > 0:
        args["x-message-ttl"] = message_ttl_ms
    return args
