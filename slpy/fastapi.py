"""
ASGI middleware for slpy — FastAPI, Starlette or any other ASGI app.

One line wires automatic context propagation into every request:

    from slpy.fastapi import SyntropyMiddleware

    app = FastAPI()
    app.add_middleware(SyntropyMiddleware, source=SOURCE_FRONTEND)

The `source` parameter selects which inbound mapping to use — declared
in context.inbound config. Each source can have different header names
for the same conceptual fields.

With `add_middleware`, Starlette keeps its own handler for unhandled exceptions OUTSIDE
every middleware, so that one 500 leaves without the correlation header. Wrap the
finished app instead when it must carry it:

    app = SyntropyMiddleware(app)

Plain ASGI, nothing imported from Starlette: the endpoint runs in the request's own task
and streaming responses are not buffered.
"""

import re
import uuid
from typing import Any, Awaitable, Callable, Dict, List, MutableMapping, Optional, Tuple

Message = MutableMapping[str, Any]
Headers = List[Tuple[bytes, bytes]]


def _inbound_value(headers: Dict[str, str], name: str, limit: int) -> Optional[str]:
    """A header's value, or None when it is absent, empty or over the limit. A long
    value is discarded and never cut: a cut id matches nothing the caller has."""
    value = headers.get(name.lower())
    if not value or (limit > 0 and len(value) > limit):
        return None
    return value


# W3C Trace Context: version-traceid-parentid-flags, hex only, exact lengths.
_TRACEPARENT = re.compile(r"[\da-f]{2}-([\da-f]{32})-[\da-f]{16}-[\da-f]{2}", re.IGNORECASE | re.ASCII)


def _trace_id(traceparent: str) -> Optional[str]:
    """The trace id of a `traceparent`, lowercase. None when it is malformed or all
    zeros, which the spec says to ignore."""
    match = _TRACEPARENT.fullmatch(traceparent.strip())
    if match is None or set(match.group(1)) == {"0"}:
        return None
    return match.group(1).lower()


def _request_fields(
    headers: Dict[str, str], inbound: Dict[str, str], custom_headers: List[str], limit: int,
    parse_traceparent: bool,
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """The context fields of a request, and the subset that came from `inbound` (the
    ones echoed on the response). Only `correlation_id` never stays empty: with no usable
    header it is the trace id of `traceparent`, else a new UUID."""
    mapped: Dict[str, str] = {}
    for field_name, header_name in inbound.items():
        value = _inbound_value(headers, header_name, limit)
        if value is None and field_name == "correlation_id":
            trace_id = _trace_id(headers.get("traceparent", "")) if parse_traceparent else None
            value = trace_id or str(uuid.uuid4())
        if value is not None:
            mapped[field_name] = value

    fields: Dict[str, Any] = dict(mapped)
    for header_name in custom_headers:
        value = _inbound_value(headers, header_name, limit)
        if value is not None:
            fields[header_name.lower().replace("-", "_")] = value
    return fields, mapped


def _with_missing(headers: Headers, extra: Dict[str, str]) -> Headers:
    """`headers` plus the ones in `extra` the application did not set itself."""
    present = {bytes(name).lower() for name, _ in headers}
    added = [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in extra.items()]
    return list(headers) + [pair for pair in added if pair[0] not in present]


class SyntropyMiddleware:
    """
    ASGI middleware that opens a slpy context scope per HTTP request.

    source — selects the inbound mapping declared in context.inbound.
             Defaults to 'default'. Use a constant for clarity:

                 app.add_middleware(SyntropyMiddleware, source=SOURCE_FRONTEND)

    A request served before `slpy.init()` (or after `shutdown()`) passes through, and so
    do the other ASGI scopes (websocket, lifespan).
    """

    def __init__(self, app: Any, source: str = "default") -> None:
        self.app = app
        self._source = source

    async def __call__(
        self,
        scope: MutableMapping[str, Any],
        receive: Callable[[], Awaitable[Message]],
        send: Callable[[Message], Awaitable[None]],
    ) -> None:
        from slpy import slpy  # late import to avoid circular dependency

        if scope["type"] != "http" or not slpy.is_initialized:
            await self.app(scope, receive, send)
            return

        config = slpy._config.context  # type: ignore[union-attr]
        inbound = config.inbound.get(self._source, {})
        outbound = config.outbound.get("http", {})

        headers: Dict[str, str] = {}
        for name, value in scope.get("headers", []):
            headers.setdefault(name.decode("latin-1").lower(), value.decode("latin-1"))

        fields, mapped = _request_fields(
            headers, inbound, config.custom_headers, config.max_inbound_length,
            config.parse_traceparent,
        )
        # Echoed under the outbound HTTP wire name, if one is configured.
        echoed = {outbound.get(name, inbound[name]): value for name, value in mapped.items()}

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": _with_missing(message.get("headers", []), echoed)}
            await send(message)

        fields["method"] = scope.get("method", "")
        fields["path"] = scope.get("path", "")
        async with slpy.context(**fields):
            await self.app(scope, receive, send_with_headers)
