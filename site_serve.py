"""Local static server for the one-page site: `python -m site_serve` (or `make serve`).

The page itself needs no server — opening index.html in a browser works. This module only gives a
convenience URL (http://127.0.0.1:8080/) with the correct MIME types, and it serves nothing but
the files of this directory.
"""

from __future__ import annotations

import argparse
import os
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEFAULT_PORT = 8080
HOST = "127.0.0.1"
ROOT = Path(__file__).resolve().parent
HEALTH_PATH = "/healthz"
HEALTH_BODY = b"ok"
PING_PATH = "/api/ping"
PING_BODY = b'{"pong": true}'
# Sent with every response (pages, assets, /healthz, errors): the page embeds no third-party
# content, so a MIME sniff or a leaked Referer can only add risk.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


def is_served(target: Path) -> bool:
    """True when target stays inside ROOT (no traversal above the served directory)."""
    resolved = target.resolve()
    return resolved == ROOT or ROOT in resolved.parents


def resolve_request_target(url_path: str) -> Path | None:
    """File a request path maps to, or None when it escapes ROOT."""
    clean = url_path.split("?", 1)[0].split("#", 1)[0]
    decoded = urllib.parse.unquote(urllib.parse.unquote(clean))
    candidate = (ROOT / decoded.lstrip("/")).resolve()
    return candidate if is_served(candidate) else None


class Handler(SimpleHTTPRequestHandler):
    server_version = "personal-site"

    def __init__(self, *args, **kwargs) -> None:
        kwargs["directory"] = str(ROOT)
        super().__init__(*args, **kwargs)

    def end_headers(self) -> None:
        # end_headers is the single funnel of every response, send_error included, so the headers
        # also cover 404s, HEAD answers and early protocol errors.
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        super().end_headers()

    def _guard(self) -> bool:
        if resolve_request_target(self.path) is None:
            self.send_error(404, "not found")
            return False
        return True

    def _is_health_request(self) -> bool:
        return urllib.parse.urlsplit(self.path).path == HEALTH_PATH

    def _is_ping_request(self) -> bool:
        return urllib.parse.urlsplit(self.path).path == PING_PATH

    def _serve_health(self, include_body: bool) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(HEALTH_BODY)))
        self.end_headers()
        if include_body:
            self.wfile.write(HEALTH_BODY)

    def _serve_ping(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(PING_BODY)))
        self.end_headers()
        self.wfile.write(PING_BODY)

    def do_GET(self) -> None:  # noqa: N802 (BaseHTTPRequestHandler API)
        if self._is_health_request():
            self._serve_health(include_body=True)
        elif self._is_ping_request():
            self._serve_ping()
        elif self._guard():
            super().do_GET()

    def do_HEAD(self) -> None:  # noqa: N802 (BaseHTTPRequestHandler API)
        if self._is_health_request():
            self._serve_health(include_body=False)
        elif self._guard():
            super().do_HEAD()

    def log_message(self, format: str, *args: object) -> None:
        return


def build_server(host: str = HOST, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def port_number(text: str) -> int:
    """`--port`/`PORT` value: anything unusable becomes an argparse error (exit code 2, no traceback)."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid port {text!r}: expected an integer") from None
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError(f"invalid port {text!r}: expected 0-65535")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Serve the static site from this directory.")
    # The default stays a string so argparse passes it through `type` as well: an invalid PORT then
    # fails like an invalid --port instead of raising ValueError from int() here.
    parser.add_argument(
        "--port",
        type=port_number,
        default=os.environ.get("PORT", str(DEFAULT_PORT)),
        help="TCP port to listen on (default: %(default)s)",
    )
    parser.add_argument("--host", default=HOST, help="address to bind (default: %(default)s)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    server = build_server(args.host, args.port)
    # flush: the banner is the readiness signal for whoever started the server, and a pipe is
    # block-buffered by default, so without it the reader waits until the process exits.
    print(f"serving {ROOT} on http://{args.host}:{server.server_address[1]}/", flush=True)  # noqa: T201
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
