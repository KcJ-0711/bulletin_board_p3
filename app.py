import re
import sqlite3
from pathlib import Path
from flask import Flask, flash, g, redirect, render_template, request, url_for

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "bulletin.db"
SCHEMA_PATH = BASE_DIR / "schema.sql"

app = Flask(__name__)
app.config["SECRET_KEY"] = "dev-secret-change-in-production"


def truncate_subject(subject: str | None, limit: int = 50) -> str:
    subj = (subject or "").strip()
    if len(subj) <= limit:
        return subj
    return subj[: limit - 3].rstrip() + "..."


def parse_tags(raw_tags: str) -> list[str]:
    parts = [t.strip().lower() for t in re.split(r"[,\s]+", raw_tags or "")]
    seen: list[str] = []
    for p in parts:
        clean = p.lstrip("#")
        if clean and len(clean) <= 30 and clean not in seen:
            seen.append(clean)
    return seen


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        g.db = conn
    return g.db


def init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.commit()
    finally:
        conn.close()


@app.teardown_appcontext
def close_db(exception: BaseException | None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def get_or_create_user(db: sqlite3.Connection, username: str) -> int:
    clean = username.strip()
    row = db.execute(
        "SELECT id FROM users WHERE username = ?",
        (clean,),
    ).fetchone()
    if row:
        return row["id"]
    cur = db.execute(
        "INSERT INTO users (username) VALUES (?)",
        (clean,),
    )
    return cur.lastrowid


def sync_message_tags(db: sqlite3.Connection, message_id: int, tag_names: list[str]) -> None:
    db.execute("DELETE FROM message_tags WHERE message_id = ?", (message_id,))
    for name in tag_names:
        db.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))
        tag_row = db.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
        if tag_row:
            db.execute(
                "INSERT OR IGNORE INTO message_tags (message_id, tag_id) VALUES (?, ?)",
                (message_id, tag_row["id"]),
            )


def fetch_tags_by_message(db: sqlite3.Connection) -> dict[int, list[str]]:
    rows = db.execute(
        """
        SELECT mt.message_id, t.name
        FROM message_tags AS mt
        JOIN tags AS t ON t.id = mt.tag_id
        ORDER BY t.name ASC
        """
    ).fetchall()
    grouped: dict[int, list[str]] = {}
    for r in rows:
        grouped.setdefault(r["message_id"], []).append(r["name"])
    return grouped


def fetch_scores_by_message(db: sqlite3.Connection) -> dict[int, int]:
    rows = db.execute(
        """
        SELECT message_id, COALESCE(SUM(vote_value), 0) AS score
        FROM votes
        GROUP BY message_id
        """
    ).fetchall()
    return {r["message_id"]: r["score"] for r in rows}


def build_threaded_messages(rows: list[sqlite3.Row]) -> list[dict]:
    by_id: dict[int, dict] = {}
    for row in rows:
        item = dict(row)
        item["children"] = []
        by_id[item["id"]] = item

    roots: list[dict] = []
    for item in by_id.values():
        parent_id = item["reply_to"]
        if parent_id is not None and parent_id in by_id:
            by_id[parent_id]["children"].append(item)
        else:
            roots.append(item)

    ordered: list[dict] = []

    def walk(node: dict, depth: int) -> None:
        ordered.append({"msg": node, "depth": depth})
        for child in node["children"]:
            walk(child, depth + 1)

    for root in roots:
        walk(root, 0)

    return ordered


def render_board(subject_q: str = "", sender_q: str = "", tag_q: str = ""):
    db = get_db()
    clauses = []
    params: list[str] = []

    if subject_q:
        clauses.append("m.subject LIKE ?")
        params.append(f"%{subject_q}%")
    if sender_q:
        clauses.append("u.username LIKE ?")
        params.append(f"%{sender_q}%")
    if tag_q:
        clauses.append(
            """
            EXISTS (
                SELECT 1
                FROM message_tags AS mt
                JOIN tags AS t ON t.id = mt.tag_id
                WHERE mt.message_id = m.id AND t.name LIKE ?
            )
            """
        )
        params.append(f"%{tag_q.lstrip('#').lower()}%")

    query = """
        SELECT
            m.id,
            m.subject,
            m.sender_id,
            u.username AS sender,
            m.reply_to,
            m.text,
            m.created_at
        FROM messages AS m
        JOIN users AS u ON u.id = m.sender_id
    """
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY m.id ASC"

    rows = db.execute(query, params).fetchall()
    tags_map = fetch_tags_by_message(db)
    scores_map = fetch_scores_by_message(db)
    all_tags = [
        r["name"] for r in db.execute("SELECT name FROM tags ORDER BY name ASC").fetchall()
    ]

    enriched = []
    for r in rows:
        d = dict(r)
        d["tags"] = tags_map.get(d["id"], [])
        d["score"] = scores_map.get(d["id"], 0)
        enriched.append(d)

    if clauses:
        entries = [{"msg": item, "depth": 0} for item in enriched]
    else:
        entries = build_threaded_messages(enriched)

    return render_template(
        "index.html",
        entries=entries,
        subject_q=subject_q,
        sender_q=sender_q,
        tag_q=tag_q,
        all_tags=all_tags,
    )


@app.route("/")
def index():
    return render_board(
        subject_q=request.args.get("subject", "").strip(),
        sender_q=request.args.get("sender", "").strip(),
        tag_q=request.args.get("tag", "").strip(),
    )


@app.route("/search")
def search():
    return render_board(
        subject_q=request.args.get("subject", "").strip(),
        sender_q=request.args.get("sender", "").strip(),
        tag_q=request.args.get("tag", "").strip(),
    )


def handle_compose(parent_msg):
    db = get_db()
    default_subject = ""
    if parent_msg:
        parent_subj = parent_msg["subject"].strip()
        default_subject = (
            parent_subj
            if parent_subj.lower().startswith("re:")
            else f"Re: {parent_subj}"
        )

    if request.method == "POST":
        sender = request.form.get("sender", "").strip()
        subject = request.form.get("subject", "").strip()
        text = request.form.get("text", "").strip()
        tag_names = parse_tags(request.form.get("tags", ""))
        reply_to_val = parent_msg["id"] if parent_msg else None

        if not sender or not subject or not text:
            flash("Sender, subject, and message text are all required.", "error")
        elif len(sender) > 20:
            flash("Username must be 20 characters or fewer.", "error")
        elif len(subject) > 100:
            flash("Subject must be 100 characters or fewer.", "error")
        else:
            sender_id = get_or_create_user(db, sender)
            cur = db.execute(
                """
                INSERT INTO messages (subject, sender_id, reply_to, text)
                VALUES (?, ?, ?, ?)
                """,
                (subject, sender_id, reply_to_val, text),
            )
            sync_message_tags(db, cur.lastrowid, tag_names)
            db.commit()
            flash("Message posted.", "success")
            return redirect(url_for("index"))

    return render_template(
        "compose.html",
        parent_msg=parent_msg,
        default_subject=default_subject,
    )


@app.route("/post", methods=["GET", "POST"])
def post_message():
    return handle_compose(parent_msg=None)


@app.route("/reply/<int:msg_id>", methods=["GET", "POST"])
def reply_message(msg_id: int):
    db = get_db()
    parent_msg = db.execute(
        """
        SELECT m.id, m.subject, u.username AS sender
        FROM messages AS m
        JOIN users AS u ON u.id = m.sender_id
        WHERE m.id = ?
        """,
        (msg_id,),
    ).fetchone()
    if parent_msg is None:
        flash("Parent message not found.", "error")
        return redirect(url_for("index"))
    return handle_compose(parent_msg=parent_msg)


@app.route("/edit/<int:msg_id>", methods=["GET", "POST"])
def edit_message(msg_id: int):
    db = get_db()
    msg = db.execute(
        """
        SELECT m.id, m.subject, m.sender_id, u.username AS sender,
               m.reply_to, m.text, m.created_at
        FROM messages AS m
        JOIN users AS u ON u.id = m.sender_id
        WHERE m.id = ?
        """,
        (msg_id,),
    ).fetchone()

    if msg is None:
        flash("Message not found.", "error")
        return redirect(url_for("index"))

    existing_tags = ", ".join(fetch_tags_by_message(db).get(msg_id, []))
    short_subj = truncate_subject(msg["subject"])
    heading_label = f'Edit Message #{msg_id}: "{short_subj}"'

    if request.method == "POST":
        entered_sender = request.form.get("sender", "").strip()
        new_subject = request.form.get("subject", "").strip()
        new_text = request.form.get("text", "").strip()
        tag_names = parse_tags(request.form.get("tags", ""))

        if entered_sender != msg["sender"]:
            flash("Sender username does not match the original author.", "error")
        elif not new_subject or not new_text:
            flash("Subject and message text cannot be empty.", "error")
        elif len(new_subject) > 100:
            flash("Subject must be 100 characters or fewer.", "error")
        else:
            db.execute(
                "UPDATE messages SET subject = ?, text = ? WHERE id = ?",
                (new_subject, new_text, msg_id),
            )
            sync_message_tags(db, msg_id, tag_names)
            db.commit()
            flash(
                f'Updated Message #{msg_id}: "{truncate_subject(new_subject)}".',
                "success",
            )
            return redirect(url_for("index"))

    return render_template(
        "edit.html",
        msg=msg,
        heading_label=heading_label,
        existing_tags=existing_tags,
    )


@app.route("/delete/<int:msg_id>", methods=["GET", "POST"])
def delete_message(msg_id: int):
    db = get_db()
    msg = db.execute(
        """
        SELECT m.id, m.subject, m.sender_id, u.username AS sender,
               m.reply_to, m.text, m.created_at
        FROM messages AS m
        JOIN users AS u ON u.id = m.sender_id
        WHERE m.id = ?
        """,
        (msg_id,),
    ).fetchone()

    if msg is None:
        flash("Message not found.", "error")
        return redirect(url_for("index"))

    short_subj = truncate_subject(msg["subject"])
    target_label = f'Delete Message #{msg_id}: "{short_subj}"'

    if request.method == "POST":
        entered_sender = request.form.get("sender", "").strip()
        if entered_sender != msg["sender"]:
            flash("Sender username does not match the original author.", "error")
        else:
            try:
                db.execute("DELETE FROM message_tags WHERE message_id = ?", (msg_id,))
                db.execute("DELETE FROM votes WHERE message_id = ?", (msg_id,))
                db.execute("DELETE FROM messages WHERE id = ?", (msg_id,))
                db.commit()
                flash(f'Deleted Message #{msg_id}: "{short_subj}".', "success")
                return redirect(url_for("index"))
            except sqlite3.IntegrityError:
                flash(
                    "Cannot delete this message while other messages reply to it.",
                    "error",
                )

    return render_template(
        "delete.html",
        msg=msg,
        target_label=target_label,
    )


@app.route("/vote/<int:msg_id>", methods=["POST"])
def vote_message(msg_id: int):
    db = get_db()
    msg = db.execute("SELECT id FROM messages WHERE id = ?", (msg_id,)).fetchone()
    if msg is None:
        flash("Message not found.", "error")
        return redirect(url_for("index"))

    voter = request.form.get("voter", "").strip()
    raw_val = request.form.get("vote_value", "").strip()

    if not voter:
        flash("Enter a voter username before casting a vote.", "error")
        return redirect(url_for("index"))
    if len(voter) > 20:
        flash("Voter username must be 20 characters or fewer.", "error")
        return redirect(url_for("index"))
    if raw_val not in ("1", "-1"):
        flash("Invalid vote value.", "error")
        return redirect(url_for("index"))

    vote_val = int(raw_val)
    user_id = get_or_create_user(db, voter)
    db.execute(
        """
        INSERT INTO votes (user_id, message_id, vote_value)
        VALUES (?, ?, ?)
        ON CONFLICT (user_id, message_id)
        DO UPDATE SET vote_value = excluded.vote_value
        """,
        (user_id, msg_id, vote_val),
    )
    db.commit()
    flash(f'Recorded {"upvote (+1)" if vote_val == 1 else "downvote (-1)"} on #{msg_id}.', "success")
    return redirect(url_for("index"))


@app.route("/stats")
def stats():
    db = get_db()

    top_upvoted = db.execute(
        """
        SELECT
            m.id,
            m.subject,
            u.username AS sender,
            m.created_at,
            COALESCE(SUM(v.vote_value), 0) AS net_score
        FROM messages AS m
        JOIN users AS u ON u.id = m.sender_id
        LEFT JOIN votes AS v ON v.message_id = m.id
        GROUP BY m.id, m.subject, u.username, m.created_at
        ORDER BY net_score DESC, m.id ASC
        LIMIT 5
        """
    ).fetchall()

    messages_per_tag = db.execute(
        """
        SELECT
            t.id,
            t.name AS tag_name,
            COUNT(mt.message_id) AS message_count
        FROM tags AS t
        LEFT JOIN message_tags AS mt ON mt.tag_id = t.id
        GROUP BY t.id, t.name
        ORDER BY message_count DESC, t.name ASC
        """
    ).fetchall()

    most_active_users = db.execute(
        """
        SELECT
            u.id,
            u.username,
            COUNT(m.id) AS messages_posted
        FROM users AS u
        LEFT JOIN messages AS m ON m.sender_id = u.id
        GROUP BY u.id, u.username
        ORDER BY messages_posted DESC, u.username ASC
        LIMIT 5
        """
    ).fetchall()

    top_threads = db.execute(
        """
        SELECT
            parent.id,
            parent.subject,
            u.username AS sender,
            COUNT(direct_reply.id) AS direct_reply_count
        FROM messages AS parent
        JOIN users AS u ON u.id = parent.sender_id
        LEFT JOIN messages AS direct_reply ON direct_reply.reply_to = parent.id
        WHERE parent.reply_to IS NULL
        GROUP BY parent.id, parent.subject, u.username
        ORDER BY direct_reply_count DESC, parent.id ASC
        LIMIT 5
        """
    ).fetchall()

    never_voted_users = db.execute(
        """
        SELECT
            u.id,
            u.username
        FROM users AS u
        LEFT JOIN votes AS v ON v.user_id = u.id
        WHERE v.user_id IS NULL
        ORDER BY u.username ASC
        """
    ).fetchall()

    return render_template(
        "stats.html",
        top_upvoted=top_upvoted,
        messages_per_tag=messages_per_tag,
        most_active_users=most_active_users,
        top_threads=top_threads,
        never_voted_users=never_voted_users,
    )


init_db()

if __name__ == "__main__":
    app.run(debug=True, port=5000)