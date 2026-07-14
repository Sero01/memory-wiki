# Memory Wiki

A self-hosted, read-only web app that turns the Hermes session database into an
interactive knowledge base of past conversations.

- **Backend:** FastAPI + Jinja2 (no npm / React / Vue)
- **Frontend:** server-rendered HTML, one stylesheet, ~40 lines of JS
- **Search:** SQLite FTS5 (reuses the database's existing `messages_fts` index)
- **Database:** opened read-only at `/home/parvez/.hermes/state.db`

## Run

```bash
pip install -r requirements.txt
python app.py
```

Then open <http://localhost:8080> (the server binds `0.0.0.0:8080`).

## Pages

| Route                | What it shows                                              |
|----------------------|-----------------------------------------------------------|
| `/`                  | **Subjects** (every session) and **Daily Logs** (by day)  |
| `/session/{id}`      | Full conversation: messages by role, collapsible tools    |
| `/day/YYYY-MM-DD`    | All sessions from one calendar day                        |
| `/search?q=...`      | Full-text search, results grouped by session with snippets|

## Notes

- All timestamps are rendered in **IST (Asia/Kolkata)**.
- Assistant messages are labelled **Emma**; `tool` messages and model reasoning
  are collapsed by default to keep the timeline readable.
- NULL titles render as *Untitled*; missing costs/durations render as `—`.
- The `session_meta` role (internal markers) is excluded from the UI.
- Message text is HTML-escaped before a small markdown subset is applied, so
  stored content cannot inject markup.
