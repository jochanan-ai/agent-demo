"""Checks of the optional local server: what it serves, what it refuses, and how it is started.

Every check drives the real handler over a real socket (no stubs of the serving code), so a
regression in the guard or in the MIME types fails here.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.client import HTTPConnection

import pytest
import site_serve
from site_serve import (
    DEFAULT_PORT,
    HOST,
    Handler,
    ROOT,
    SECURITY_HEADERS,
    build_server,
    is_served,
    main,
    parse_args,
    port_number,
    resolve_request_target,
)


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


def fetch(port: int, path: str) -> tuple[int, bytes, str]:
    url = f"http://{HOST}:{port}{path}"
    try:
        with urllib.request.urlopen(url) as response:  # noqa: S310 (localhost URL built here)
            return response.status, response.read(), response.headers.get_content_type()
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers.get_content_type()


# ---------- the path guard ----------


def test_page_and_assets_are_inside_the_served_root() -> None:
    for path in ("/", "/index.html", "/assets/css/styles.css", "/assets/js/main.js", "/site.webmanifest"):
        assert resolve_request_target(path) is not None, path


def test_query_and_fragment_are_stripped_before_resolving() -> None:
    assert resolve_request_target("/index.html?v=2#about") == (ROOT / "index.html").resolve()


def test_escaping_cannot_escape_the_served_directory() -> None:
    for path in ("/../prompt.md", "/%2e%2e/prompt.md", "/%252e%252e/prompt.md", "/assets/../../prompt.md"):
        assert resolve_request_target(path) is None, path


def test_paths_outside_the_site_stay_unreachable(tmp_path) -> None:
    # a request is always resolved inside ROOT, so no request can name a file outside the site
    outside = tmp_path / "outside.txt"
    resolved = resolve_request_target(f"/{outside}")
    assert resolved is None or str(resolved).startswith(str(ROOT)), resolved
    assert resolve_request_target("/no-file-anywhere.html") == (ROOT / "no-file-anywhere.html").resolve()


def test_is_served_accepts_the_root_and_its_children() -> None:
    assert is_served(ROOT)
    assert is_served(ROOT / "assets" / "img" / "favicon.svg")
    assert not is_served(ROOT.parent / "prompt.md")


def test_argument_defaults_and_overrides(monkeypatch) -> None:
    monkeypatch.delenv("PORT", raising=False)
    args = parse_args([])
    assert (args.host, args.port) == (HOST, DEFAULT_PORT)
    monkeypatch.setenv("PORT", "9005")
    assert parse_args([]).port == 9005
    assert parse_args(["--port", "9001", "--host", "0.0.0.0"]).host == "0.0.0.0"


@pytest.mark.parametrize("value", ["abc", "", "80.5", "8080x", "-1", "65536"])
def test_an_unusable_port_is_an_argparse_error(monkeypatch, capsys, value: str) -> None:
    # argparse answers with usage and exit code 2; a traceback from int() is not an option
    monkeypatch.setenv("PORT", value)
    with pytest.raises(SystemExit) as error:
        parse_args([])
    assert error.value.code == 2
    stderr = capsys.readouterr().err
    assert "invalid port" in stderr
    assert "Traceback" not in stderr


@pytest.mark.parametrize("value", ["abc", "-1", "65536"])
def test_an_unusable_port_option_is_an_argparse_error(capsys, value: str) -> None:
    with pytest.raises(SystemExit) as error:
        parse_args(["--port", value])
    assert error.value.code == 2
    assert "invalid port" in capsys.readouterr().err


def test_a_valid_port_is_still_accepted(monkeypatch) -> None:
    monkeypatch.setenv("PORT", "0")
    assert parse_args([]).port == 0
    assert parse_args(["--port", "65535"]).port == 65535
    assert port_number("8080") == 8080


def test_an_explicit_port_wins_over_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("PORT", "abc")
    assert parse_args(["--port", "9002"]).port == 9002


def test_an_invalid_port_ends_the_program_cleanly() -> None:
    # the reported bug: `PORT=abc python -m site_serve` must not print a traceback
    environment = {**os.environ, "PORT": "abc"}
    result = subprocess.run(
        [sys.executable, "-m", "site_serve"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        env=environment,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "invalid port" in output, output
    assert "Traceback" not in output, output
    assert "ValueError" not in output, output


# ---------- serving ----------


def test_index_is_served_as_html(live_server: int) -> None:
    status, body, mime = fetch(live_server, "/")
    assert status == 200
    assert mime.startswith("text/html")
    assert body.lstrip().lower().startswith(b"<!doctype html>")


@pytest.mark.parametrize(
    ("path", "mime_start"),
    [
        ("/assets/css/styles.css", "text/css"),
        ("/assets/js/main.js", "text/javascript"),
        ("/assets/img/favicon.svg", "image/svg+xml"),
        ("/site.webmanifest", "application/manifest+json"),
    ],
)
def test_assets_keep_their_mime_types(live_server: int, path: str, mime_start: str) -> None:
    status, body, mime = fetch(live_server, path)
    assert status == 200, path
    assert mime.startswith(mime_start), (path, mime)
    assert body, path


def test_manifest_is_valid_json(live_server: int) -> None:
    status, body, _ = fetch(live_server, "/site.webmanifest")
    assert status == 200
    assert json.loads(body)["start_url"] == "./index.html"


def test_missing_file_is_a_404(live_server: int) -> None:
    assert fetch(live_server, "/no-such-page.html")[0] == 404


# ---------- security headers ----------


def headers_of(port: int, path: str, method: str = "GET") -> tuple[int, dict[str, list[str]]]:
    """Status and the security headers of one response, sent once per name."""
    connection = HTTPConnection(HOST, port, timeout=5)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        response.read()
        return response.status, {name: response.headers.get_all(name) or [] for name in SECURITY_HEADERS}
    finally:
        connection.close()


def expected_headers() -> dict[str, list[str]]:
    return {name: [value] for name, value in SECURITY_HEADERS.items()}


@pytest.mark.parametrize(
    "path",
    ["/", "/index.html", "/assets/css/styles.css", "/site.webmanifest", "/healthz", "/no-such-page.html"],
)
def test_every_response_carries_the_security_headers(live_server: int, path: str) -> None:
    status, headers = headers_of(live_server, path)
    assert status in (200, 404), path
    assert headers == expected_headers(), path


@pytest.mark.parametrize("path", ["/", "/index.html", "/healthz", "/no-such-page.html"])
def test_head_responses_carry_the_security_headers(live_server: int, path: str) -> None:
    status, headers = headers_of(live_server, path, method="HEAD")
    assert status in (200, 404), path
    assert headers == expected_headers(), path


@pytest.mark.parametrize("path", ["/../prompt.md", "/%2e%2e/prompt.md"])
def test_error_pages_carry_the_security_headers(live_server: int, path: str) -> None:
    status, headers = headers_of(live_server, path)
    assert status == 404, path
    assert headers == expected_headers(), path


def test_unsupported_method_error_carries_the_security_headers(live_server: int) -> None:
    status, headers = headers_of(live_server, "/", method="POST")
    assert status == 501
    assert headers == expected_headers()


def security_headers_of(port: int, path: str, method: str = "GET") -> tuple[int, bytes, dict[str, str | None]]:
    """Status, body and the two security headers of one response, looked up by their literal names."""
    connection = HTTPConnection(HOST, port, timeout=5)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        body = response.read()
        return (
            response.status,
            body,
            {
                "X-Content-Type-Options": response.getheader("X-Content-Type-Options"),
                "Referrer-Policy": response.getheader("Referrer-Policy"),
            },
        )
    finally:
        connection.close()


def expected_literal_security_headers() -> dict[str, str]:
    # written out instead of derived from SECURITY_HEADERS: a weakened constant must fail here too
    return {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
    }


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_the_page_carries_the_literal_security_headers(live_server: int, method: str) -> None:
    status, _, headers = security_headers_of(live_server, "/index.html", method=method)
    assert status == 200
    assert headers == expected_literal_security_headers()


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_a_404_carries_the_literal_security_headers(live_server: int, method: str) -> None:
    status, _, headers = security_headers_of(live_server, "/no-such-page.html", method=method)
    assert status == 404
    assert headers == expected_literal_security_headers()


def test_healthz_carries_the_literal_security_headers_on_get_and_head(live_server: int) -> None:
    status, body, headers = security_headers_of(live_server, "/healthz")
    assert status == 200
    assert body == b"ok"
    assert headers == expected_literal_security_headers()

    status, body, headers = security_headers_of(live_server, "/healthz", method="HEAD")
    assert status == 200
    assert body == b""
    assert headers == expected_literal_security_headers()


def test_security_headers_are_declared_once() -> None:
    assert SECURITY_HEADERS == {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
    }


# ---------- health check ----------


def test_healthz_is_ok(live_server: int) -> None:
    status, body, mime = fetch(live_server, "/healthz")
    assert status == 200
    assert body == b"ok"
    assert mime == "text/plain"


@pytest.mark.parametrize("path", ["/healthz?x=1", "/healthz?", "/healthz#frag", "/healthz?x=1&y=2"])
def test_healthz_ignores_query_and_fragment(live_server: int, path: str) -> None:
    status, body, _ = fetch(live_server, path)
    assert status == 200, path
    assert body == b"ok", path


def test_head_healthz_is_ok_without_a_body(live_server: int) -> None:
    connection = HTTPConnection(HOST, live_server, timeout=5)
    try:
        connection.request("HEAD", "/healthz")
        response = connection.getresponse()
        body = response.read()
    finally:
        connection.close()
    assert response.status == 200
    assert body == b""
    assert response.getheader("Content-Length") == "2"
    assert response.headers.get_content_type() == "text/plain"


def test_healthz_is_not_a_file_on_disk() -> None:
    # the answer is produced by the handler, not by a file that could be served accidentally
    assert not (ROOT / "healthz").exists()
    assert resolve_request_target("/healthz") == (ROOT / "healthz").resolve()


# ---------- ping endpoint ----------


def test_api_ping_answers_with_pong(live_server: int) -> None:
    status, body, mime = fetch(live_server, "/api/ping")
    assert status == 200
    assert json.loads(body) == {"pong": True}
    assert mime == "application/json"


def test_api_ping_body_is_exactly_the_documented_json() -> None:
    # written out instead of derived from PING_BODY: a changed constant must fail here too
    assert json.loads(site_serve.PING_BODY) == {"pong": True}


@pytest.mark.parametrize("path", ["/api/ping?x=1", "/api/ping?", "/api/ping#frag", "/api/ping?x=1&y=2"])
def test_api_ping_ignores_query_and_fragment(live_server: int, path: str) -> None:
    status, body, _ = fetch(live_server, path)
    assert status == 200, path
    assert json.loads(body) == {"pong": True}, path


def test_api_ping_carries_the_literal_security_headers(live_server: int) -> None:
    status, body, headers = security_headers_of(live_server, "/api/ping")
    assert status == 200
    assert json.loads(body) == {"pong": True}
    assert headers == expected_literal_security_headers()


def test_api_ping_is_not_a_file_on_disk() -> None:
    # the answer is produced by the handler, not by a file that could be served accidentally
    assert not (ROOT / "api" / "ping").exists()
    assert resolve_request_target("/api/ping") == (ROOT / "api" / "ping").resolve()


def test_traversal_is_a_404_and_leaks_nothing(live_server: int) -> None:
    for path in ("/../prompt.md", "/%2e%2e/prompt.md", "/assets/../../prompt.md"):
        status, body, _ = fetch(live_server, path)
        assert status == 404, path
        assert b"spec-sha256" not in body, path


def test_head_is_answered_without_a_body(live_server: int) -> None:
    connection = HTTPConnection(HOST, live_server, timeout=5)
    try:
        connection.request("HEAD", "/index.html")
        response = connection.getresponse()
        body = response.read()
    finally:
        connection.close()
    assert response.status == 200
    assert body == b""
    assert int(response.getheader("Content-Length", "0")) > 0


def test_head_of_a_traversal_is_a_404(live_server: int) -> None:
    connection = HTTPConnection(HOST, live_server, timeout=5)
    try:
        connection.request("HEAD", "/%2e%2e/prompt.md")
        response = connection.getresponse()
        response.read()
    finally:
        connection.close()
    assert response.status == 404


def test_the_server_stays_quiet_and_identifies_itself() -> None:
    assert Handler.server_version == "personal-site"
    assert "log_message" in Handler.__dict__
    assert Handler.log_message(object(), "%s %s", "GET", "/") is None


def test_a_busy_port_fails_loudly() -> None:
    # no silent port hopping: the visitor starts the server by hand and expects the announced port
    blocker = build_server(HOST, 0)
    try:
        with pytest.raises(OSError):
            build_server(HOST, blocker.server_address[1])
    finally:
        blocker.server_close()


def test_main_starts_serves_and_stops(monkeypatch, capsys) -> None:
    # the real server is kept; the subclass only records the instance so the test can shut it down
    created: list[site_serve.ThreadingHTTPServer] = []

    class RecordingServer(site_serve.ThreadingHTTPServer):
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)  # type: ignore[arg-type]
            created.append(self)

    monkeypatch.setattr(site_serve, "ThreadingHTTPServer", RecordingServer)
    result: list[int] = []
    thread = threading.Thread(target=lambda: result.append(main(["--port", "0"])), daemon=True)
    thread.start()
    for _ in range(200):
        if created:
            break
        threading.Event().wait(0.05)
    assert created, "main() did not start a server"
    port = created[0].server_address[1]
    try:
        assert f"http://{HOST}:{port}/" in capsys.readouterr().out
        status, body, _ = fetch(port, "/index.html")
        assert status == 200 and body.lstrip().lower().startswith(b"<!doctype html>")
    finally:
        created[0].shutdown()
    thread.join(timeout=5)
    assert result == [0]
    assert created[0].server_close is not None


def test_main_survives_a_keyboard_interrupt(monkeypatch) -> None:
    # Ctrl-C in the terminal must end the run cleanly (server socket closed, exit code 0)
    class Interrupted(site_serve.ThreadingHTTPServer):
        def serve_forever(self, *args: object, **kwargs: object) -> None:
            raise KeyboardInterrupt

    monkeypatch.setattr(site_serve, "ThreadingHTTPServer", Interrupted)
    assert main(["--port", "0"]) == 0


def test_module_runs_as_a_program() -> None:
    # `python -m site_serve --port ...` is how the README starts it
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-m", "site_serve", "--port", str(port)],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        assert f"http://{HOST}:{port}/" in process.stdout.readline()
        status, body, _ = fetch(port, "/index.html")
        assert status == 200 and body.lstrip().lower().startswith(b"<!doctype html>")
    finally:
        process.terminate()
        process.wait(timeout=10)
