"""Checks of the API routes of `app.server`, driven through the real handler over a real socket.

The routes are answered by the handler itself, so no file under the served directory can shadow
them; these checks pin the status, the JSON body and the Content-Type of `GET /api/ping`,
`GET /api/time` and `GET /api/version`.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection

import pytest
from app.server import (
    JSON_CONTENT_TYPE,
    PING_BODY,
    PING_PATH,
    TIME_PATH,
    VERSION_BODY,
    VERSION_PATH,
    Response,
    api_response,
    time_body,
)
from site_serve import HOST, SECURITY_HEADERS, build_server

SECURITY_HEADER_NAMES = ("X-Content-Type-Options", "Referrer-Policy")


@pytest.fixture()
def live_server():
    """The real server on an ephemeral port, stopped after the test."""
    server = build_server(HOST, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def request(port: int, path: str, method: str = "GET") -> tuple[int, bytes, str, dict[str, str | None]]:
    """Status, body, Content-Type and the security headers of one response."""
    connection = HTTPConnection(HOST, port, timeout=5)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        body = response.read()
        return (
            response.status,
            body,
            response.headers.get_content_type(),
            {name: response.getheader(name) for name in SECURITY_HEADER_NAMES},
        )
    finally:
        connection.close()


# ---------- the route table ----------


def test_ping_route_is_the_documented_one() -> None:
    assert PING_PATH == "/api/ping"
    assert json.loads(PING_BODY) == {"pong": True}


def test_api_response_answers_ping_with_200_and_the_pong_json() -> None:
    assert api_response("/api/ping") == Response(200, JSON_CONTENT_TYPE, b'{"pong": true}')
    assert api_response("/api/ping").status == 200
    assert json.loads(api_response("/api/ping").body) == {"pong": True}


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/index.html",
        "/healthz",
        "/api",
        "/api/other",
        "/api/ping/x",
        "/api/time/x",
        "/api/version/x",
    ],
)
def test_every_other_path_is_not_an_api_route(path: str) -> None:
    assert api_response(path) is None, path


# ---------- over a socket ----------


def test_get_api_ping_returns_200_and_pong(live_server: int) -> None:
    status, body, mime, _ = request(live_server, "/api/ping")
    assert status == 200
    assert json.loads(body) == {"pong": True}
    assert mime == "application/json"


@pytest.mark.parametrize("path", ["/api/ping?x=1", "/api/ping?", "/api/ping#frag", "/api/ping?x=1&y=2"])
def test_ping_ignores_a_query_string_and_a_fragment(live_server: int, path: str) -> None:
    status, body, _, _ = request(live_server, path)
    assert status == 200, path
    assert json.loads(body) == {"pong": True}, path


def test_head_api_ping_answers_without_a_body(live_server: int) -> None:
    status, body, mime, _ = request(live_server, "/api/ping", method="HEAD")
    assert status == 200
    assert body == b""
    assert mime == "application/json"


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_ping_carries_the_security_headers(live_server: int, method: str) -> None:
    status, _, _, headers = request(live_server, "/api/ping", method=method)
    assert status == 200
    assert headers == dict(SECURITY_HEADERS)


def test_a_path_next_to_ping_stays_a_404(live_server: int) -> None:
    assert request(live_server, "/api/other")[0] == 404


# ---------- time endpoint ----------


def test_time_route_is_the_documented_one() -> None:
    assert TIME_PATH == "/api/time"


def test_api_response_answers_time_with_200_and_the_time_json() -> None:
    response = api_response("/api/time")
    assert response.status == 200
    assert response.content_type == JSON_CONTENT_TYPE
    assert list(json.loads(response.body)) == ["time"]


def test_the_time_body_is_iso_8601_in_utc() -> None:
    moment = datetime.fromisoformat(json.loads(time_body())["time"])
    assert moment.utcoffset() == timedelta(0)


def test_the_time_body_formats_the_moment_it_is_given() -> None:
    given = datetime(2024, 2, 29, 12, 34, 56, 789012, tzinfo=UTC)
    assert json.loads(time_body(given)) == {"time": given.isoformat()}
    assert json.loads(time_body(given))["time"] == "2024-02-29T12:34:56.789012+00:00"


def test_get_api_time_returns_200_and_a_utc_time(live_server: int) -> None:
    status, body, mime, _ = request(live_server, "/api/time")
    assert status == 200
    assert mime == "application/json"
    payload = json.loads(body)
    assert isinstance(payload, dict) and list(payload) == ["time"]
    moment = datetime.fromisoformat(payload["time"])
    assert moment.utcoffset() == timedelta(0)


def test_the_served_time_is_the_current_time(live_server: int) -> None:
    before = datetime.now(UTC)
    status, body, _, _ = request(live_server, "/api/time")
    after = datetime.now(UTC)
    assert status == 200
    moment = datetime.fromisoformat(json.loads(body)["time"])
    assert before <= moment <= after


@pytest.mark.parametrize("path", ["/api/time?x=1", "/api/time?", "/api/time#frag", "/api/time?x=1&y=2"])
def test_time_ignores_a_query_string_and_a_fragment(live_server: int, path: str) -> None:
    status, body, _, _ = request(live_server, path)
    assert status == 200, path
    moment = datetime.fromisoformat(json.loads(body)["time"])
    assert moment.utcoffset() == timedelta(0), path


def test_head_api_time_answers_without_a_body(live_server: int) -> None:
    status, body, mime, _ = request(live_server, "/api/time", method="HEAD")
    assert status == 200
    assert body == b""
    assert mime == "application/json"


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_time_carries_the_security_headers(live_server: int, method: str) -> None:
    status, _, _, headers = request(live_server, "/api/time", method=method)
    assert status == 200
    assert headers == dict(SECURITY_HEADERS)


def test_a_path_next_to_time_stays_a_404(live_server: int) -> None:
    assert request(live_server, "/api/time/x")[0] == 404


# ---------- version endpoint ----------


def test_version_route_is_the_documented_one() -> None:
    assert VERSION_PATH == "/api/version"
    assert json.loads(VERSION_BODY) == {"version": "1.0.0"}


def test_api_response_answers_version_with_200_and_the_version_json() -> None:
    response = api_response("/api/version")
    assert response is not None
    assert response.status == 200
    assert response.content_type == JSON_CONTENT_TYPE
    assert json.loads(response.body) == {"version": "1.0.0"}


def test_get_api_version_returns_200_and_the_version(live_server: int) -> None:
    status, body, mime, _ = request(live_server, "/api/version")
    assert status == 200
    assert json.loads(body) == {"version": "1.0.0"}
    assert mime == "application/json"


@pytest.mark.parametrize("path", ["/api/version?x=1", "/api/version?", "/api/version#frag"])
def test_version_ignores_a_query_string_and_a_fragment(live_server: int, path: str) -> None:
    status, body, _, _ = request(live_server, path)
    assert status == 200, path
    assert json.loads(body) == {"version": "1.0.0"}, path


def test_head_api_version_answers_without_a_body(live_server: int) -> None:
    status, body, mime, _ = request(live_server, "/api/version", method="HEAD")
    assert status == 200
    assert body == b""
    assert mime == "application/json"


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_version_carries_the_security_headers(live_server: int, method: str) -> None:
    status, _, _, headers = request(live_server, "/api/version", method=method)
    assert status == 200
    assert headers == dict(SECURITY_HEADERS)


def test_the_ping_answer_is_unchanged(live_server: int) -> None:
    status, body, mime, _ = request(live_server, "/api/ping")
    assert (status, json.loads(body), mime) == (200, {"pong": True}, "application/json")
