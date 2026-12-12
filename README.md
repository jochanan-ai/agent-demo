# Personal one-page website

A static personal website of a programmer: plain HTML, CSS and JavaScript — no frameworks, no
build step, no third-party code. Everything a visitor sees is in this repository.

## Run it locally

Open `index.html` in a browser. That is all the page needs.

Optionally, serve it over HTTP (correct MIME types, nicer URL):

```sh
python3 -m site_serve          # http://127.0.0.1:8080/  (or: make serve)
```

The server answers `GET /healthz` (and `HEAD /healthz`) with `200` and the body `ok`, so a
supervisor or uptime check can watch it; a query string is ignored.

`GET /api/ping` (and `HEAD /api/ping`) answers `200` with the JSON body `{"pong": true}`
(`Content-Type: application/json; charset=utf-8`), a plain availability check of the API; a query
string or fragment is ignored. The routes live in `app/server.py` (`PING_PATH`, `TIME_PATH`,
`VERSION_PATH`, `api_response`).

The port comes from `--port`, or from the `PORT` environment variable when the option is absent
(`PORT=9000 python3 -m site_serve`). A value that is not a port number ends the run with an
argparse error on stderr and exit code 2.

Every response — the page, assets, `/healthz`, `/api/ping`, `/api/time`, `/api/version` and error
pages, `HEAD` included — carries `X-Content-Type-Options: nosniff` and
`Referrer-Policy: strict-origin-when-cross-origin`.

## Endpointy

Three routes are answered by the handler itself, `/healthz` (`HEALTH_PATH`) in `site_serve.py` and the
API routes of `app/server.py` (`PING_PATH = "/api/ping"`, `TIME_PATH = "/api/time"`,
`VERSION_PATH = "/api/version"`); any other path is resolved as a file under the served directory
(`ROOT`), so `GET /api/info` is not a route and no such file exists.

| Request | Response |
|---|---|
| `GET /healthz` | `200`, `Content-Type: text/plain; charset=utf-8`, body `ok` (`HEALTH_BODY = b"ok"`) |
| `GET /api/ping` | `200`, `Content-Type: application/json; charset=utf-8`, body `{"pong": true}` (`PING_BODY`) |
| `GET /api/time` | `200`, `Content-Type: application/json; charset=utf-8`, body `{"time": "<ISO 8601 UTC>"}`, e.g. `{"time": "2024-02-29T12:34:56.789012+00:00"}` (built per request by `time_body()`) |
| `GET /api/version` | `200`, `Content-Type: application/json; charset=utf-8`, body `{"version": "1.0.0"}` (`VERSION_BODY`) |
| `GET /api/info` | `404`, the error page of the static file handler (no `api/info` file in `ROOT`) |

`/api/time` and `/api/version` behave like `/api/ping`: `HEAD` answers the same status and headers
without a body, and a query string or fragment is ignored (`/api/time?x=1` is the same route). A
path below them (`/api/time/x`, `/api/version/x`) is not a route and stays a `404`.

## Layout

```
index.html                     the whole page (hero, about, experience, skills, projects, contact)
assets/css/styles.css          design, dark/light themes, responsive rules, animations
assets/js/main.js              theme toggle, scroll reveal, profile photo swap
assets/img/favicon.svg         favicon (also used as the manifest icon)
assets/img/avatar-placeholder.svg  stand-in portrait until the owner's photo arrives
site.webmanifest               icon/theme metadata for deployment
site_serve.py                  optional local static server (not needed to view the page)
app/server.py                  the API routes of that server (`GET /api/ping`, `/api/time`, `/api/version`)
tests/                         checks of the page and of that server
```

## Content still to be provided by the owner

The biography text comes from the owner's CV, which has not been attached to the issue yet, so the
corresponding fields are placeholders marked `[...]` and `TODO(cv)`:

- name, job title/subtitle, summary, location
- experience entries (role, company, period, achievements)
- skill categories and skills
- projects (name, description, technologies)

Contact details are placeholders on purpose and stay plain text (no links, no form):

- e-mail address — `TODO(owner)` in `index.html`; obfuscate it against scraping bots when adding it
- LinkedIn profile URL — `TODO(owner)` in `index.html`; it stays text without an address until then

The profile photo is used automatically as soon as `assets/img/profile.jpg` is added (a square
image, 640×640 or larger is best). Until then a self-contained placeholder avatar is shown; the
circular crop (`.avatar__img`) is theme-aware, so the portrait reads correctly in dark and light.

## Design notes

- Dark theme is the default; the toggle stores the choice in `localStorage` and a `<head>` script
  applies it before the first paint. With no stored choice the OS preference is followed.
- Animations (section reveal on scroll, hover effects) live inside
  `@media (prefers-reduced-motion: no-preference)` and the `prefers-reduced-motion: reduce` block
  neutralises transitions, animations and smooth scrolling. With JavaScript disabled, sections are
  visible without animation.
- Responsive: single column on phones (sticky header with wrapping nav), two-column hero and
  card grids from `56rem` up.
- Meta data for deployment: `description`, `author`, `color-scheme`, `theme-color`, Open Graph and
  Twitter card tags, favicon, apple-touch icon and `site.webmanifest`.

## Deploying

Static files only — publish the repository root (or a copy of it) to any static host; there is
nothing to build. Before going public: replace the placeholders above, add `assets/img/profile.jpg`
and an `og:image`, and set `<link rel="canonical">` in `index.html`.

## Tests

```sh
make test     # pytest with coverage (dependencies only from requirements-dev.lock, with hashes)
make check    # node --check of the page's JavaScript, when node is available
```

`site_serve.py` and `app/server.py` are the only Python code in the repository and both are optional
tooling: the page is plain static files. They are tested so that CI keeps a real baseline
(`.github/scripts/asome_ci.sh` detects a Python project from `requirements-dev.lock`).

## Docker

The base image of `Dockerfile` is `python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`,
pinned by digest by Renovate.
