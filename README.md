# Bulletin Board — Part 3 (Flask & SQLite)

Part 3 of the DBMS course bulletin board project, extending Part 2 with normalized users, tags, per-user upvotes/downvotes, and analytical SQL queries.

## Features

- **Normalized Users (`users`):** Authors and voters are stored in `users` (`username` unique) and linked via `sender_id` / `user_id` foreign keys.
- **Threaded Discussions & Ownership Checks:** Post messages, reply to existing messages (`reply_to`), filter by subject, sender, or tag, and verify original author username when editing or deleting.
- **Tags (`tags`, `message_tags`):** Attach comma- or space-separated tags on post or edit, display tag pills, and filter messages by tag.
- **Voting (`votes`):** Upvote (`+1`) or downvote (`-1`) messages per user (`vote_value IN (-1, 1)`), updating existing votes on conflict and displaying each message's net score.
- **Analytics (`/stats` & `queries.sql`):** Runs and displays all five required SQL queries:
  1. Top 5 most upvoted messages by net vote score (unvoted messages score `0`).
  2. Messages per tag ordered by count descending.
  3. Top 5 most active users by number of messages posted.
  4. Top 5 top-level threads by direct child reply count only.
  5. Users who have never voted.

## Project Structure

- `app.py` — Flask routes, database helpers, threading, tag/vote logic, and `/stats` queries.
- `schema.sql` — SQLite schema (`PRAGMA foreign_keys = ON;`, `users`, `messages`, `tags`, `message_tags`, `votes`).
- `queries.sql` — Standalone, labeled SQLite queries for all five analytics requirements.
- `templates/` — Jinja2 templates (`base.html`, `index.html`, `compose.html`, `edit.html`, `delete.html`, `stats.html`).
- `static/style.css` — Dark-mode stylesheet.
- `requirements.txt` — Python dependencies.

## Setup & Run

1. Open a terminal in `bulletin_board_p3` and create/activate a virtual environment:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt

2. Remove any old bulletin.db from earlier parts so init_db() initializes the Part 3 schema cleanly, then start the Flask server:

    ```powershell
    Remove-Item .\bulletin.db -ErrorAction SilentlyContinue
    flask --app app run --debug

3. Open http://127.0.0.1:5000 in your browser to post messages, vote, filter by tag, and view /stats.