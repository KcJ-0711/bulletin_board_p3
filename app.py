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


def render_board(subject_q: str = "", sender_q: str = ""):
    db = get_db()
    clauses = []
    params: list[str] = []

    if subject_q:
        clauses.append("subject LIKE ?")
        params.append(f"%{subject_q}%")
    if sender_q:
        clauses.append("sender LIKE ?")
        params.append(f"%{sender_q}%")

    query = "SELECT id, subject, sender, reply_to, text, created_at FROM messages"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY id ASC"

    rows = db.execute(query, params).fetchall()
    threaded = (
        [{"msg": dict(r), "depth": 0} for r in rows]
        if clauses
        else build_threaded_messages(rows)
    )

    return render_template(
        "index.html",
        entries=threaded,
        subject_q=subject_q,
        sender_q=sender_q,
    )


@app.route("/")
def index():
    subject_q = request.args.get("subject", "").strip()
    sender_q = request.args.get("sender", "").strip()
    return render_board(subject_q=subject_q, sender_q=sender_q)


@app.route("/search")
def search():
    subject_q = request.args.get("subject", "").strip()
    sender_q = request.args.get("sender", "").strip()
    return render_board(subject_q=subject_q, sender_q=sender_q)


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
        subject = request.form.get("subject", "").strip()
        sender = request.form.get("sender", "").strip()
        text = request.form.get("text", "").strip()
        reply_to_val = parent_msg["id"] if parent_msg else None

        if not subject or not sender or not text:
            flash("Subject, sender, and message text are all required.", "error")
        else:
            db.execute(
                "INSERT INTO messages (subject, sender, reply_to, text) VALUES (?, ?, ?, ?)",
                (subject, sender, reply_to_val, text),
            )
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
        "SELECT id, subject, sender FROM messages WHERE id = ?",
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
        "SELECT id, subject, sender, reply_to, text, created_at FROM messages WHERE id = ?",
        (msg_id,),
    ).fetchone()

    if msg is None:
        flash("Message not found.", "error")
        return redirect(url_for("index"))

    short_subj = truncate_subject(msg["subject"])
    heading_label = f'Edit Message #{msg_id}: "{short_subj}"'

    if request.method == "POST":
        entered_sender = request.form.get("sender", "").strip()
        new_subject = request.form.get("subject", "").strip()
        new_text = request.form.get("text", "").strip()

        if entered_sender != msg["sender"]:
            flash("Sender name does not match the original author.", "error")
        elif not new_subject or not new_text:
            flash("Subject and message text cannot be empty.", "error")
        else:
            db.execute(
                "UPDATE messages SET subject = ?, text = ? WHERE id = ?",
                (new_subject, new_text, msg_id),
            )
            db.commit()
            flash(f'Updated Message #{msg_id}: "{truncate_subject(new_subject)}".', "success")
            return redirect(url_for("index"))

    return render_template(
        "edit.html",
        msg=msg,
        heading_label=heading_label,
    )


@app.route("/delete/<int:msg_id>", methods=["GET", "POST"])
def delete_message(msg_id: int):
    db = get_db()
    msg = db.execute(
        "SELECT id, subject, sender, reply_to, text, created_at FROM messages WHERE id = ?",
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
            flash("Sender name does not match the original author.", "error")
        else:
            try:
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


init_db()

if __name__ == "__main__":
    app.run(debug=True, port=5000)