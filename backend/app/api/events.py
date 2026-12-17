"""Server-sent events shared by the routes that stream."""


def named_event(
    name: str,
    data: str,
) -> str:
    """Encode one named SSE event whose data is a single line of JSON."""

    return f"event: {name}\ndata: {data}\n\n"
