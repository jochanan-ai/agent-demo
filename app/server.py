"""The JSON API routes of the optional local server (`python -m site_serve`).

`site_serve.Handler` mixes `ApiRoutes` in and asks it before the static files, so an API route is
answered by the handler itself and never resolved as a file under the served directory.
"""

from __future__ import annotations

import json
import urllib.parse
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler

PING_PATH = "/api/ping"
PING_BODY = b'{"pong": true}'
TIME_PATH = "/api/time"
VERSION_PATH = "/api/version"
VERSION_BODY = b'{"version": "1.0.0"}'
JSON_CONTENT_TYPE = "application/json; charset=utf-8"


@dataclass(frozen=True)
class Response:
    """One API answer: status, Content-Type and body."""

    status: int
    content_type: str
    body: bytes


def utc_now() -> datetime:
    """The current time, aware of its zone (UTC)."""
    return datetime.now(UTC)


def time_body(now: datetime | None = None) -> bytes:
    """The `{"time": "<ISO 8601 UTC>"}` JSON of the current time."""
    moment = utc_now() if now is None else now
    return json.dumps({"time": moment.isoformat()}).encode("utf-8")


def api_response(url_path: str) -> Response | None:
    """The answer of an API route, or None when the path is not an API route."""
    path = urllib.parse.urlsplit(url_path).path
    if path == PING_PATH:
        return Response(200, JSON_CONTENT_TYPE, PING_BODY)
    if path == TIME_PATH:
        return Response(200, JSON_CONTENT_TYPE, time_body())
    if path == VERSION_PATH:
        return Response(200, JSON_CONTENT_TYPE, VERSION_BODY)
    return None


class ApiRoutes:
    """Mixin for an http.server handler: answers the API routes before the static files."""

    def serve_api(self: BaseHTTPRequestHandler, include_body: bool) -> bool:
        """Answer an API route and return True; False leaves the path to the caller."""
        response = api_response(self.path)
        if response is None:
            return False
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        self.end_headers()
        if include_body:
            self.wfile.write(response.body)
        return True
