"""Memory Wiki — a read-only web app over the Hermes session database.

Renders an interactive knowledge base of past conversations stored in a SQLite
database. Backend: FastAPI + Jinja2. Frontend: server-rendered HTML + minimal CSS/JS.

Run:  python app.py   (serves on http://0.0.0.0:8080)
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

DB_PATH = "/home/parvez/.hermes/state.db"
IST = ZoneInfo("Asia/Kolkata")
BASE_DIR = Path(__file__).resolve().parent

# Roles that represent actual conversation turns (everything else is internal noise).
CONVERSATION_ROLES = ("user", "assistant", "tool")

# Friendly labels for each role shown in the UI.
ROLE_LABELS = {"user": "User", "assistant": "Emma", "tool": "Tool"}

app = FastAPI(title="Memory Wiki")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


# --------------------------------------------------------------------------- #
# Database access (read-only)
# --------------------------------------------------------------------------- #

@contextmanager
def get_db():
    """Yield a read-only connection with dict-like rows; always closed afterwards."""
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


# SQL fragment counting the displayable messages of a session.
_MSG_COUNT_SUBQUERY = (
    "(SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id "
    "AND m.role IN ('user','assistant','tool'))"
)


def fetch_sessions(conn: sqlite3.Connection) -> list[dict]:
    """All sessions, newest first, with an accurate message count attached."""
    rows = conn.execute(
        f"SELECT s.*, {_MSG_COUNT_SUBQUERY} AS msg_count "
        "FROM sessions s ORDER BY s.started_at DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def fetch_session(conn: sqlite3.Connection, session_id: str) -> dict | None:
    row = conn.execute(
        f"SELECT s.*, {_MSG_COUNT_SUBQUERY} AS msg_count "
        "FROM sessions s WHERE s.id = ?",
        (session_id,),
    ).fetchone()
    return dict(row) if row else None


def fetch_messages(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id, role, content, tool_name, tool_calls, reasoning, timestamp "
        "FROM messages WHERE session_id = ? AND role IN ('user','assistant','tool') "
        "ORDER BY timestamp ASC, id ASC",
        (session_id,),
    ).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Formatting helpers (all timestamps rendered in IST)
# --------------------------------------------------------------------------- #

def _to_dt(ts: float | None) -> datetime | None:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(float(ts), IST)
    except (ValueError, OverflowError, OSError):
        return None


def fmt_datetime(ts: float | None) -> str:
    dt = _to_dt(ts)
    return dt.strftime("%b %d, %Y · %I:%M %p").replace(" 0", " ") if dt else "Unknown date"


def fmt_time(ts: float | None) -> str:
    dt = _to_dt(ts)
    return dt.strftime("%I:%M %p").lstrip("0") if dt else "--:--"


def date_key(ts: float | None) -> str | None:
    """Calendar-day key (YYYY-MM-DD) in IST, used for grouping."""
    dt = _to_dt(ts)
    return dt.strftime("%Y-%m-%d") if dt else None


def fmt_day_label(key: str) -> str:
    """Turn a YYYY-MM-DD key into 'Monday, May 25, 2026'."""
    try:
        dt = datetime.strptime(key, "%Y-%m-%d")
    except ValueError:
        return key
    return dt.strftime("%A, %b %d, %Y").replace(" 0", " ")


def fmt_duration(start: float | None, end: float | None) -> str:
    if start is None or end is None:
        return "—"
    secs = int(float(end) - float(start))
    if secs < 0:
        return "—"
    if secs < 60:
        return f"{secs}s"
    mins, secs = divmod(secs, 60)
    if mins < 60:
        return f"{mins}m {secs}s"
    hours, mins = divmod(mins, 60)
    if hours < 24:
        return f"{hours}h {mins}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h"


def fmt_cost(cost: float | None) -> str:
    return f"${float(cost):.4f}" if cost else "—"


def session_title(session: dict) -> str:
    title = session.get("title")
    return title.strip() if title and title.strip() else "Untitled"


# --------------------------------------------------------------------------- #
# Content rendering (safe markdown-ish + JSON pretty-printing)
# --------------------------------------------------------------------------- #

_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_BARE_URL = re.compile(r"(?<![\"'(>=])(https?://[^\s<>\)]+)")


def _inline(text: str) -> str:
    """Apply inline markdown to an already HTML-escaped string."""
    text = _LINK.sub(
        lambda m: f'<a href="{m.group(2)}" target="_blank" rel="noopener">{m.group(1)}</a>',
        text,
    )
    text = _BARE_URL.sub(r'<a href="\1" target="_blank" rel="noopener">\1</a>', text)
    text = _BOLD.sub(r"<strong>\1</strong>", text)
    text = _ITALIC.sub(r"<em>\1</em>", text)
    text = _INLINE_CODE.sub(r"<code>\1</code>", text)
    return text


def render_markdown(text: str | None) -> str:
    """Render a safe subset of markdown to HTML.

    Everything is HTML-escaped first, so raw model/user text can never inject
    markup. Supports fenced code blocks, inline code, bold/italic, links, headings,
    blockquotes, simple lists, and paragraphs.
    """
    if not text or not text.strip():
        return ""

    # Split out fenced code blocks first so their contents are never reformatted.
    parts = re.split(r"```([\w+-]*)\n?(.*?)```", text, flags=re.DOTALL)
    out: list[str] = []
    for i, part in enumerate(parts):
        if i % 3 == 0:
            out.append(_render_prose(part))
        elif i % 3 == 1:
            lang = part.strip()
            out.append(f'<pre class="code"><code data-lang="{html.escape(lang)}">')
        else:  # code body
            out[-1] += html.escape(part) + "</code></pre>"
    return "".join(p for p in out if p)


def _render_prose(text: str) -> str:
    """Render non-code prose: headings, lists, blockquotes, paragraphs."""
    if not text.strip():
        return ""
    blocks: list[str] = []
    list_items: list[str] = []
    quote_lines: list[str] = []
    para: list[str] = []

    def flush_para():
        if para:
            blocks.append("<p>" + "<br>".join(para) + "</p>")
            para.clear()

    def flush_list():
        if list_items:
            blocks.append("<ul>" + "".join(f"<li>{li}</li>" for li in list_items) + "</ul>")
            list_items.clear()

    def flush_quote():
        if quote_lines:
            blocks.append("<blockquote>" + "<br>".join(quote_lines) + "</blockquote>")
            quote_lines.clear()

    for raw_line in text.split("\n"):
        line = raw_line.rstrip()
        stripped = line.strip()
        esc = _inline(html.escape(stripped))

        heading = re.match(r"^(#{1,6})\s+(.*)", stripped)
        bullet = re.match(r"^[-*+]\s+(.*)", stripped)
        quote = re.match(r"^>\s?(.*)", stripped)

        if not stripped:
            flush_para(); flush_list(); flush_quote()
        elif heading:
            flush_para(); flush_list(); flush_quote()
            level = len(heading.group(1))
            blocks.append(f"<h{level}>{_inline(html.escape(heading.group(2).strip()))}</h{level}>")
        elif bullet:
            flush_para(); flush_quote()
            list_items.append(_inline(html.escape(bullet.group(1).strip())))
        elif quote:
            flush_para(); flush_list()
            quote_lines.append(_inline(html.escape(quote.group(1).strip())))
        else:
            flush_list(); flush_quote()
            para.append(esc)

    flush_para(); flush_list(); flush_quote()
    return "".join(blocks)


def pretty_json(text: str | None) -> str:
    """Pretty-print a JSON string for display; fall back to the raw text."""
    if not text:
        return ""
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except (json.JSONDecodeError, TypeError):
        return text


def parse_tool_calls(text: str | None) -> list[dict]:
    """Extract a tidy list of {name, args} from an assistant message's tool_calls JSON."""
    if not text:
        return []
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return []
    calls = []
    for item in data if isinstance(data, list) else []:
        fn = (item or {}).get("function", {}) if isinstance(item, dict) else {}
        name = fn.get("name") or item.get("name") or "tool"
        args = fn.get("arguments", "")
        if isinstance(args, str):
            args = pretty_json(args)
        else:
            args = json.dumps(args, indent=2, ensure_ascii=False)
        calls.append({"name": name, "args": args})
    return calls


def build_message_view(msg: dict) -> dict:
    """Augment a raw message row with rendered, display-ready fields."""
    role = msg["role"]
    view = {
        "role": role,
        "label": ROLE_LABELS.get(role, role.title()),
        "time": fmt_time(msg["timestamp"]),
        "tool_name": msg.get("tool_name"),
        "reasoning": (msg.get("reasoning") or "").strip(),
        "tool_calls": parse_tool_calls(msg.get("tool_calls")),
        "body_html": "",
        "tool_body": "",
    }
    if role == "tool":
        view["tool_body"] = pretty_json(msg.get("content"))
    else:
        view["body_html"] = render_markdown(msg.get("content"))
    return view


# --------------------------------------------------------------------------- #
# Search helpers
# --------------------------------------------------------------------------- #

# Sentinels wrap matched terms in FTS snippets; chosen to never collide with content.
_SNIP_OPEN, _SNIP_CLOSE = "\x01", "\x02"


def build_fts_query(raw: str) -> str | None:
    """Build a safe FTS5 MATCH expression: AND of prefix terms.

    Only word characters survive, so user input can never inject FTS operators.
    """
    tokens = re.findall(r"\w+", raw.lower())
    if not tokens:
        return None
    return " ".join(f"{t}*" for t in tokens)


def render_snippet(snip: str) -> str:
    """Escape an FTS snippet, then convert sentinels into <mark> highlights."""
    escaped = html.escape(snip)
    escaped = escaped.replace(_SNIP_OPEN, "<mark>").replace(_SNIP_CLOSE, "</mark>")
    return escaped


# --------------------------------------------------------------------------- #
# Jinja filters
# --------------------------------------------------------------------------- #

templates.env.filters.update(
    {
        "datetime": fmt_datetime,
        "time": fmt_time,
        "duration": fmt_duration,
        "cost": fmt_cost,
        "title_or_untitled": session_title,
    }
)


# --------------------------------------------------------------------------- #
# Grouping helpers
# --------------------------------------------------------------------------- #

def group_by_day(sessions: list[dict]) -> "OrderedDict[str, list[dict]]":
    """Group sessions into an ordered {YYYY-MM-DD: [sessions]} map, newest day first."""
    days: "OrderedDict[str, list[dict]]" = OrderedDict()
    for s in sessions:
        key = date_key(s["started_at"]) or "unknown"
        days.setdefault(key, []).append(s)
    return days


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    with get_db() as conn:
        sessions = fetch_sessions(conn)

    days = group_by_day(sessions)
    daily = [
        {
            "key": key,
            "label": fmt_day_label(key) if key != "unknown" else "Unknown date",
            "sessions": items,
        }
        for key, items in days.items()
    ]
    return templates.TemplateResponse(
        request,
        "home.html",
        {"subjects": sessions, "daily": daily, "total": len(sessions), "active": "home"},
    )


@app.get("/session/{session_id}", response_class=HTMLResponse)
def session_detail(request: Request, session_id: str):
    with get_db() as conn:
        session = fetch_session(conn, session_id)
        if session is None:
            return templates.TemplateResponse(
                request,
                "not_found.html",
                {"what": "session", "active": ""},
                status_code=404,
            )
        raw_messages = fetch_messages(conn, session_id)

    messages = [build_message_view(m) for m in raw_messages]
    day = date_key(session["started_at"])
    return templates.TemplateResponse(
        request,
        "session.html",
        {
            "session": session,
            "messages": messages,
            "day_key": day,
            "active": "",
        },
    )


@app.get("/day/{day}", response_class=HTMLResponse)
def day_view(request: Request, day: str):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return templates.TemplateResponse(
            request, "not_found.html", {"what": "day", "active": ""}, status_code=404
        )
    with get_db() as conn:
        sessions = [s for s in fetch_sessions(conn) if date_key(s["started_at"]) == day]

    return templates.TemplateResponse(
        request,
        "day.html",
        {
            "day_key": day,
            "day_label": fmt_day_label(day),
            "sessions": sessions,
            "active": "daily",
        },
    )


@app.get("/search", response_class=HTMLResponse)
def search(request: Request, q: str = Query("", alias="q")):
    q = q.strip()
    groups: list[dict] = []
    total_hits = 0

    match = build_fts_query(q)
    if match:
        with get_db() as conn:
            rows = conn.execute(
                f"""
                SELECT m.id, m.session_id, m.role, m.timestamp,
                       snippet(messages_fts, 0, '{_SNIP_OPEN}', '{_SNIP_CLOSE}', '…', 14) AS snip,
                       s.title, s.source, s.started_at
                FROM messages_fts f
                JOIN messages m ON m.id = f.rowid
                JOIN sessions s ON s.id = m.session_id
                WHERE messages_fts MATCH ?
                  AND m.role IN ('user','assistant','tool')
                ORDER BY rank
                LIMIT 200
                """,
                (match,),
            ).fetchall()

        by_session: "OrderedDict[str, dict]" = OrderedDict()
        for r in rows:
            total_hits += 1
            sid = r["session_id"]
            if sid not in by_session:
                by_session[sid] = {
                    "session_id": sid,
                    "title": (r["title"].strip() if r["title"] and r["title"].strip() else "Untitled"),
                    "source": r["source"],
                    "started_at": r["started_at"],
                    "hits": [],
                }
            by_session[sid]["hits"].append(
                {
                    "role": r["role"],
                    "label": ROLE_LABELS.get(r["role"], r["role"].title()),
                    "time": fmt_time(r["timestamp"]),
                    "snippet": render_snippet(r["snip"] or ""),
                }
            )
        groups = list(by_session.values())

    return templates.TemplateResponse(
        request,
        "search.html",
        {
            "q": q,
            "groups": groups,
            "total_hits": total_hits,
            "session_count": len(groups),
            "active": "",
        },
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8080)
