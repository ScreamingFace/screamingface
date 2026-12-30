"""Keep request queries out of the App's request log lines (OME-1795, spec E10, owner decision 3).

FEATURE: hosted BYOM, Unit 3. A direct `/classify` call carries the caller's text in its query,
and so does every expression on `GET /?q=`, chat included. uvicorn writes the whole request target
of every request to the `uvicorn.access` logger; this filter cuts it at the first `?` before any
handler formats the line.

FEATURE: the run stream. A client attaches with `/ws?ticket=<JWT>`, and the ticket is a capability
credential. uvicorn writes each WebSocket handshake line to `uvicorn.error`, not `uvicorn.access`,
with the whole request target, and the `websockets-sansio` protocol that `--ws auto` selects hands
the same logger to `websockets`, whose DEBUG request line repeats the target. A second filter cuts
the query from those, whatever form the client gave the target; the SDK's runtime server cuts
origin-form targets the same way (OME-1049).

WHY a filter on the logger, not on a handler or a formatter: a logger's filters run once per
record before any of its handlers, so the record is redacted whatever handlers and formats the
host installs. uvicorn's `dictConfig` replaces the logger's handlers and keeps its filters.

WHY `create_app` installs them: every start path (the deployed App, local mode, any other ASGI
host) builds the App through it, and no worker or run process does, so a run's own logs keep
their full text.

INVARIANT: only the request target changes, and only on uvicorn's access and error loggers. The
client, the method, the path, the HTTP version and the status or handshake outcome stay, so the
line still says what was called and how it ended.

Stdlib only, like `logs.py`: this module stays a shared leaf for the layering gate.
"""

import logging

ACCESS_LOGGER = "uvicorn.access"
ERROR_LOGGER = "uvicorn.error"

# uvicorn 0.52.3's access record: (client address, method, path with query, HTTP version, status).
_ACCESS_ARGS = 5
_TARGET = 2


class QueryRedactingFilter(logging.Filter):
    """Replace an access record's request target by its path, dropping the query."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if (
            isinstance(args, tuple)
            and len(args) == _ACCESS_ARGS
            and isinstance(target := args[_TARGET], str)
        ):
            # WHY the first `?`: uvicorn percent-encodes the path, so a `?` inside it is `%3F`
            # and the first literal `?` always starts the query.
            record.args = (*args[:_TARGET], target.partition("?")[0], *args[_TARGET + 1 :])
        return True


# uvicorn 0.52.3's WebSocket handshake lines (the same in each of its WebSocket protocols) and the
# request line `websockets` 17.4 logs at DEBUG through the logger uvicorn hands it. Each carries
# the request target as its second argument.
_TARGET_MESSAGES = frozenset(
    {
        '%s - "WebSocket %s" [accepted]',
        '%s - "WebSocket %s" 403',
        '%s - "WebSocket %s" %d',
        "< %s %s %s",
    }
)
_MESSAGE_TARGET = 1


class WebSocketQueryRedactingFilter(logging.Filter):
    """Replace each request target among a `uvicorn.error` record's arguments by its path."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple):
            # WHY `isinstance` first: a record's message may be any object, and looking up an
            # unhashable one would raise inside the caller's logging call.
            known = isinstance(record.msg, str) and record.msg in _TARGET_MESSAGES
            record.args = tuple(
                _path_only(argument, target=known and index == _MESSAGE_TARGET)
                for index, argument in enumerate(args)
            )
        return True


def _path_only(argument: object, *, target: bool) -> object:
    # WHY by position in a known line, not by shape: the client picks the target's form. An
    # absolute-form target (`GET http://host/ws?ticket=...`) reaches the upgrade unchanged and
    # uvicorn logs it as `http%3A//host/ws?...`; a `root_path` without a leading slash prefixes
    # the path. Neither starts with `/`, and a bare `ws?...` looks like any text with a `?`.
    # WHY "starts with /" elsewhere: a line uvicorn rewords in a later release still loses an
    # origin-form query, the form clients send, while a `?` in other text (an exception, a host,
    # a returned value) stays; the end-to-end tests drive the installed protocols, so a reworded
    # line fails them. WHY the first `?`: uvicorn percent-encodes the path, and in a raw target
    # the first `?` ends the path, so the first literal `?` always starts the query.
    if isinstance(argument, str) and (target or argument.startswith("/")):
        return argument.partition("?")[0]
    return argument


_FILTERS: tuple[tuple[str, type[logging.Filter]], ...] = (
    (ACCESS_LOGGER, QueryRedactingFilter),
    (ERROR_LOGGER, WebSocketQueryRedactingFilter),
)


def install_access_log_filter() -> None:
    """Add each filter to its logger once, however many Apps the process builds."""
    for name, kind in _FILTERS:
        logger = logging.getLogger(name)
        if not any(isinstance(existing, kind) for existing in logger.filters):
            logger.addFilter(kind())


__all__ = [
    "ACCESS_LOGGER",
    "ERROR_LOGGER",
    "QueryRedactingFilter",
    "WebSocketQueryRedactingFilter",
    "install_access_log_filter",
]
