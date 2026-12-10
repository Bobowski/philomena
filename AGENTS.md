<!-- BEGIN stario-create -->
# Stario app guide

A Stario app is Python 3.14: the server renders `h.*` tags, Datastar (`data.*`, `at.*`) sends
commands and keeps pages live over SSE, litewriter keeps SQLite (stario 5.10, litewriter 0.3).
The names are here or in a skill: never read `site-packages`.

## The loop

1. Start in one command with the kits the task needs (a kit replaces only files still equal to
   the scaffold): `uvx stario-create@latest new app --db && cd app && uvx stario-create@latest add auth --password`.
   Kits: `add auth --password` (email and password), `add auth` (Google, GitHub), `add tailwind`
   (DaisyUI, no Node). `new` prints the files you change: do not open them.
2. Read the spec and tests, many files per command.
3. Write `app/urls.py` (every route), `app/data.py` (tables, rows, SQL), `app/layout.py`
   (shared markup), `app/pages/<area>.py` (a module per area), then `app/main.py` (one
   register line per page class). Import what a file uses; do not tidy imports or unused names
   by hand: `check` sorts and drops them.
4. `uvx stario-create@latest check` (lint, types, tests): each problem names its fix. Repeat
   until `check: ok`.
5. See a page with no server: `uvx stario-create@latest request GET /bookmarks`. Each call starts
   on an empty database, so chain steps: `request POST /signup -d email=a@b.co -d password=12345678
   -d username=a GET /bookmarks` (`-d` a form field, `-j JSON` a Datastar action, `-s JSON` signals
   on a GET).
6. An acceptance suite (`npm test`): run it in the foreground with the Bash tool's timeout
   (600000), never in the background. When it passes, stop: no screenshots, no own tests. No
   suite: write TestClient tests (skill `stario-tests`).

Shell: macOS has no `timeout`; `sed -i ''`. Stop a server of an earlier call by its port:
`lsof -ti tcp:8000 | xargs kill`, never `pkill -f` (it stops other apps). The app listens on
127.0.0.1:8000; a host's `PORT`: `STARIO_HOST=0.0.0.0 STARIO_PORT=$PORT`. `Config` already
reads `DATABASE_PATH`.

Changing an app that holds data: read `app/urls.py`, `app/data.py` and the pages to change first.
A new column on a table with rows: skill `stario-migrate` (never drop and create). A new table
is one more `CREATE TABLE IF NOT EXISTS`.

## A page: list, search, paging, live stream, a command

```python
# app/urls.py (add)
BOOKMARKS = Route("GET /bookmarks")
BOOKMARKS_LIVE = Route("GET /bookmarks/live")
ADD_BOOKMARK = Route("POST /bookmarks")
```

```python
# app/data.py
from dataclasses import dataclass

from litewriter import LiteWriter, Tx

PER_PAGE = 20


def schema(tx: Tx) -> None:
    """Runs at each start: every statement is IF NOT EXISTS."""
    tx.execute(
        "CREATE TABLE IF NOT EXISTS bookmarks (id INTEGER PRIMARY KEY,"
        " title TEXT NOT NULL, url TEXT NOT NULL, created TEXT NOT NULL DEFAULT (datetime('now')))"
    )


@dataclass(frozen=True, slots=True)
class Bookmark:
    id: int
    title: str
    url: str


# A stream repaints when this result changes: every write the page shows changes it.
CHANGES = "SELECT count(*), max(id) FROM bookmarks"
_MATCH = "instr(lower(title), lower(:q)) > 0"


def list_bookmarks(db: LiteWriter, q: str, page: int) -> tuple[list[Bookmark], int]:
    sql = f"SELECT id, title, url FROM bookmarks WHERE {_MATCH} ORDER BY id DESC"
    rows = db.query(
        f"{sql} LIMIT :n OFFSET :skip", Bookmark, q=q, n=PER_PAGE, skip=(page - 1) * PER_PAGE
    )
    total: int = db.value(f"SELECT count(*) FROM bookmarks WHERE {_MATCH}", q=q)
    return rows, total


def add_bookmark(tx: Tx, title: str, url: str) -> int:
    return tx.value(
        "INSERT INTO bookmarks (title, url) VALUES (:t, :u) RETURNING id", t=title, u=url
    )
```

```python
# app/pages/bookmarks.py
from dataclasses import dataclass

from litewriter import LiteWriter
from stario import App, Context, Writer, classes, h
from stario.datastar import SSE, at, data, read_signals
from stario.markup import HtmlElement

from app.data import CHANGES, PER_PAGE, Bookmark, add_bookmark, list_bookmarks
from app.layout import page
from app.urls import ADD_BOOKMARK, BOOKMARKS, BOOKMARKS_LIVE


@dataclass(frozen=True, slots=True)
class BookmarksPage:
    db: LiteWriter

    def register(self, app: App) -> None:
        app.add(BOOKMARKS, self.show)
        app.add(BOOKMARKS_LIVE, self.live)
        app.add(ADD_BOOKMARK, self.add)

    def listing(self, c: Context) -> HtmlElement:
        """The live part, from the URL query: the page and the stream send it."""
        q, raw = c.req.query.get("q", "").strip(), c.req.query.get("page", "1")
        n = int(raw) if raw.isdecimal() and raw != "0" else 1
        return render_list(q, n, *list_bookmarks(self.db, q, n))

    async def show(self, c: Context, w: Writer) -> None:
        w.html(render(c.req.query.get("q", ""), self.listing(c)))

    async def live(self, c: Context, w: Writer) -> None:
        sse = SSE(w)
        async with self.db.watch(CHANGES) as changes:
            async for _ in c.alive(changes):  # now, then after each change, until the tab closes
                sse.patch_elements(self.listing(c))

    async def add(self, c: Context, w: Writer) -> None:
        signals = await read_signals(c.req)
        title, url = str(signals.get("title", "")).strip(), str(signals.get("url", "")).strip()
        if not title or not url.startswith(("https://", "http://")):
            SSE(w).patch_signals({"_error": "a title and an http(s) URL are required"})
            return
        await self.db.write(add_bookmark, title, url)
        SSE(w).patch_signals({"title": "", "url": "", "_error": ""})  # the streams repaint


def render_list(q: str, n: int, rows: list[Bookmark], total: int) -> HtmlElement:
    pages = range(1, (total + PER_PAGE - 1) // PER_PAGE + 1)
    return h.Section(
        {"id": "bookmarks"},
        data.init(at.get(BOOKMARKS_LIVE.href(query={"q": q or None, "page": n}))),
        h.Ul(*[h.Li(h.A({"href": b.url}, b.title)) for b in rows]),
        None if rows else h.P("No bookmarks yet."),
        h.Nav(*[
            h.A(
                classes({"active": p == n}),
                {"href": BOOKMARKS.href(query={"q": q or None, "page": p})},
                str(p),
            )
            for p in pages
        ]),
    )


def render(q: str, listing: HtmlElement) -> HtmlElement:
    return page(
        "Bookmarks",
        h.Main(
            {"id": "main"},
            data.signals({"title": "", "url": "", "_error": ""}),
            h.Form(
                {"method": "get", "action": BOOKMARKS.href()},
                h.Input({"type": "search", "name": "q", "value": q}),
            ),
            h.Form(
                data.on("submit", at.post(ADD_BOOKMARK.href()), prevent=True),
                h.Input({"placeholder": "Title"}, data.bind("title")),
                h.Input({"placeholder": "https://..."}, data.bind("url")),
                h.Button({"type": "submit"}, "Add"),
                h.P({"role": "alert"}, data.show("$_error"), data.text("$_error")),
            ),
            listing,
        ),
    )
```

`app/main.py`: import `BookmarksPage`; in bootstrap, `BookmarksPage(db).register(app)`. Link the
page in `LINKS` of `app/pages/home.py`. That file owns `GET /`: a task with its own home page
rewrites it (a second `GET /` raises).

## Names

- Every HTML tag is `h.<Name>`, one capital (`h.Tbody`). Attribute dicts, `classes(...)` (never
  a dict value) and `data.*` come before the children (text, tags, `None`, `*list`). A list of
  nodes in a variable is `list[HtmlElement]`;
  a `list[str]` in `data.signals` is spread, `{"tags": [*tags]}`.
- Request: `c.req.query.get("q", "")`, `.getlist("tag")`, `c.match.params["slug"]` (a `str`),
  `c.req.cookies.get("k")`.
- Answer once: `w.html(el)`, `w.text("not found", status=404)`, `w.json(v)`, `w.empty()`,
  `w.redirect(url, 303)`, `w.respond(body, b"text/csv")`. A Datastar action answers through
  `SSE(w)`: `.patch_signals`, `.patch_elements(el)` (morphs by id; `mode="append",
  selector="#list"` adds), `.remove("#id")`, `.navigate(url)`; or `w.empty()`.
- Plain form: `h.Form({"method": "post", "action": R.href()}, ...)`; `form = await read_form(c.req)`
  (`stario.forms`), `form.get("title", "")`; then `w.redirect(url, 303)`, or the page again
  with its errors, `w.html(..., status=422)`.
- Routes: `Route("GET /tags/{tag}")`, `{path...}` takes the rest; `R.href("x", query={"page": 2})`
  drops `None` values. `app.not_found("/", handler)` is the 404 page.
- A row's button: `data.on("click", at.post(DONE.href(item.id)))`; a missing or another user's
  row answers 404. Search as you type: an input with `data.bind("q")` and `data.on("input",
  at.get(RESULTS.href()), debounce="300ms")`; that handler reads `read_signals` and patches.
- What only this tab needs before a submit (tags being typed, an open panel) is a signal set in
  an expression, `$tags = [...$tags, $tag]`, no server call; the submit sends it.
- Data: `db.one(sql, Row, **p)` is a row or None; `db.value` raises `QueryError` on no row;
  `db.watch(sql, Row, **p)`. In a write: `tx.execute`, `tx.value`, `tx.one`, `tx.query`. A taken unique value raises `apsw.ConstraintError`.
- Static: `ASSETS.href("css/x.css")` renames to `x.<hash>.css`. A URL that must keep its file name
  (a default avatar): `MEDIA = Files(ASSETS.directory / "media", "/media")` in
  `app/layout.py`, `await MEDIA.attach(app)` in bootstrap, `MEDIA.href("avatar.svg")`.
- `set_cookie(w, "k", value, max_age=86400)` (`stario.cookies`). `from stario.json import dumps,
  loads`; `loads` returns `object`: `cast(list[str], loads(s))`.
- A setting is one field with a default in `Config` (`site_url: str = ""` reads `SITE_URL`;
  no `os.environ`), passed from bootstrap to page classes. State lives in objects, not modules.

## Rules that bite

- `page()` in `app/layout.py` is `@baked`: it runs once at import with placeholders, so an `if`,
  `==`, f-string or loop on its parameters raises. A per-request part (a signed-in header) is a
  new parameter that every caller passes.
- A write function (`fn(tx, ...)`) makes no network call and hashes no password: do that first,
  slow work through `await asyncio.to_thread(...)`.
- `watch` wakes on a commit to a table it reads and yields only when its result changes. Watch
  something every shown edit changes: `max(updated)`, the edited columns, a count per table.
- `ORDER BY` takes no parameter: pick the SQL text from a dict, `SORTS = {"new": "id DESC"}`.
- A Datastar action follows no redirect: `SSE(w).navigate(url)`. A duration is a string, `"300ms"`.
- A write to a client that left does nothing, never raises: end a loop on `c.alive()`,
  `c.disconnected` or `w.disconnected`.
- Do not read or edit the generated `tests/test_pages.py`, `_pagecheck.py`, `_lint.py`,
  `test_js.py`: their failures name the fix.

## Accounts

`add auth --password` writes `app/auth/` (users table, `Session`, hashes) and `app/pages/login.py`
(plain forms: `/login`, `/signup`, `POST /logout`) with `tests/test_login.py`. Change paths in
`app/urls.py`, labels and markup freely; keep the route names and the fields `email`, `password`,
`username`, and the tests hold. User columns go in `CREATE TABLE users` (`app/auth/data.py`).
Protect a prefix in `app/main.py`: `app.use("/settings", session.require)`. In a handler,
`current_user(c)` is the user id or None; `signed_in_user(c)` behind `require`.

## Skills

Load one when a task needs it: `stario-tests` (TestClient tests), `stario-migrate` (tables that
already hold rows), `stario-outside-api` (another service over HTTP: one `stario.Client`, a
timeout, no httpx), `stario-js` (any JavaScript file), `stario-background` (state in memory, slow
jobs, timers), `stario-accounts` (past the kit: Google setup, roles, tokens), `stario-reference`
(a name this file lacks or pyrefly rejects).

<!-- END stario-create -->

## This app

Philomena is a baby monitor. One phone is the camera; other phones (or laptops) watch over WebRTC. There is no login. A 6-digit code joins a camera with its viewers. A device cookie makes one phone the camera owner, and the camera approves each viewer. Rooms, approvals, and push subscriptions live in SQLite (`data/philomena.sqlite3`, litewriter).

Design brief and style system (no daisyUI): `DESIGN.md`. Read it before a visual change.

Stario has no WebSocket, so signaling is SSE plus POST. `app/rooms/` keeps the room registry in memory (`Rooms`, `Room(cam, viewers)`) and `ice_servers(config)` for STUN/TURN. One `Relay[dict]` carries every message to a tab on subject `peer.{tab}`; each live stream subscribes before it registers, then replies to relay messages with `sse.execute_script(receive_script(msg))` — `app.rtc.receive(...)` in `static/js/rtc.js`, never `patch_signals` (ICE candidates must not coalesce).

Routes: `GET /` landing, `POST /cam` (new code, `SSE.navigate` to the cam page), `GET /watch` (validates `code`), `GET /cam/{code}` + `GET /cam/{code}/live`, `GET /watch/{code}` + `GET /watch/{code}/live`, `POST /rooms/{code}/signal` (`{tab, to, kind, data}`; cam↔viewer only). `GET /manifest.webmanifest`, `GET /sw.js` (root scope), `GET /health` are the `pwa` feature.

Config keys (`app/config.py`): `STUN_URLS`, `TURN_URLS` (comma lists), `COTURN_STATIC_AUTH_SECRET` (TURN HMAC secret), `TURN_PUBLIC_IP` (coturn only), `TURN_TTL` (default 86400), `PUBLIC_URL` (the HTTPS address of the install, default `http://localhost:8000`; the base for link-preview images and the Web Push `sub` claim). Philomena is self-hosted: docs and tests use `monitor.example.com` and `203.0.113.10`, never a real host. TURN is only announced when both `TURN_URLS` and the secret are set.

Phones require HTTPS for camera, microphone, and wake lock, so the app must run behind a TLS host — plain `just dev` on a LAN IP will not get media on a phone.

`scripts/e2e.py` is the browser check: `uv run --with playwright python scripts/e2e.py` pairs a fake camera and viewer over WebRTC and saves screenshots to `/tmp/philomena-shots/`. It runs `just css` first and is not part of `just check`.

Web Push: the camera posts events to `POST /cam/{code}/events`; the server fans them out to the room's push subscriptions (`push_subs` table) after per-kind cooldowns and a 6/minute cap, and pushes `offline` when the cam stream is gone for `OFFLINE_PUSH_AFTER` s (default 60). VAPID is generated once into `data/vapid.pem` (0600) — no env needed. Endpoints are allowlisted (FCM, Apple, Mozilla, Windows). iOS needs Home Screen install for notifications.

iOS may stop web audio when the screen locks or the app goes to the background. The viewer phone must stay on the page (wake lock, or the "Screen off" mode).

Adaptive video (frame rates by motion, the away viewer, browser limits): read `docs/agents/video.md` before changing `app.motion` or the video track.

### Deploy

`README.md` is the self-hosting guide: what the server stores, the ports, the settings, a deploy with Yard, a deploy with plain Compose and Caddy, backups, and the real-phone test list. Keep it current when a deploy step changes.

Yard deploys `compose.yml`. The `app` service builds `Containerfile` and joins network `yard`. The `turn` service runs coturn 4.18.0 with `network_mode: host`. TURN has no TLS. Caddy cannot proxy UDP TURN traffic, and WebRTC media stays end-to-end DTLS-SRTP through the relay. coturn listens on the public IP only, with relay ports 49160-49199/udp and `denied-peer-ip` on every private range.

