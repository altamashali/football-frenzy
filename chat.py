"""Chat pages, message history and the live WebSocket connection."""

import json
import sqlite3

from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_sock import Sock

from auth import current_user, login_required
from db import get_db
from hub import Connection

bp = Blueprint("chat", __name__)
sock = Sock()

PAGE_SIZE = 50
MESSAGE_MAX = 2000

MESSAGE_COLUMNS = """
    SELECT messages.id, rooms.slug AS room, users.username, messages.body, messages.created_at
    FROM messages
    JOIN rooms ON rooms.id = messages.room_id
    JOIN users ON users.id = messages.user_id
"""


def hub():
    return current_app.extensions["hub"]


def find_room(slug):
    if not isinstance(slug, str):
        return None
    return get_db().execute(
        "SELECT id, slug, name, flag FROM rooms WHERE slug = ?", (slug,)
    ).fetchone()


def unread_counts(user_id):
    """Unread messages from other people, for every room."""
    rows = get_db().execute(
        """SELECT rooms.slug, COUNT(messages.id) AS unread
           FROM rooms
           LEFT JOIN room_reads
                  ON room_reads.room_id = rooms.id AND room_reads.user_id = :user
           LEFT JOIN messages
                  ON messages.room_id = rooms.id
                 AND messages.id > COALESCE(room_reads.last_read_message_id, 0)
                 AND messages.user_id != :user
           GROUP BY rooms.id""",
        {"user": user_id},
    )
    return {row["slug"]: row["unread"] for row in rows}


# --- Pages and history (HTTP) ---


@bp.get("/chat")
@login_required
def home():
    first = get_db().execute("SELECT slug FROM rooms ORDER BY sort_order LIMIT 1").fetchone()
    return redirect(url_for("chat.room", slug=first["slug"]))


@bp.get("/chat/<slug>")
@login_required
def room(slug):
    active = find_room(slug) or abort(404)
    rooms = get_db().execute("SELECT slug, name, flag FROM rooms ORDER BY sort_order").fetchall()
    return render_template(
        "chat.html",
        rooms=rooms,
        active=active,
        user=current_user(),
        unread=unread_counts(current_user()["id"]),
        message_max=MESSAGE_MAX,
    )


@bp.get("/api/rooms/<slug>/messages")
@login_required
def history(slug):
    """Latest messages, or the page before/after a given message id. Oldest first."""
    active = find_room(slug)
    if active is None:
        return jsonify(error="That room doesn't exist."), 404

    before = request.args.get("before", type=int)
    after = request.args.get("after", type=int)
    # Ask for one more than a page to find out whether there are more.
    if after is not None:
        rows = get_db().execute(
            MESSAGE_COLUMNS
            + "WHERE messages.room_id = ? AND messages.id > ? ORDER BY messages.id LIMIT ?",
            (active["id"], after, PAGE_SIZE + 1),
        ).fetchall()
        page = rows[:PAGE_SIZE]
    else:
        rows = get_db().execute(
            MESSAGE_COLUMNS
            + """WHERE messages.room_id = :room AND (:before IS NULL OR messages.id < :before)
                 ORDER BY messages.id DESC LIMIT :limit""",
            {"room": active["id"], "before": before, "limit": PAGE_SIZE + 1},
        ).fetchall()
        page = rows[:PAGE_SIZE][::-1]
    return jsonify(messages=[dict(row) for row in page], has_more=len(rows) > PAGE_SIZE)


# --- Live events (WebSocket) ---


def on_join(connection, event):
    active = find_room(event.get("room"))
    if active is None:
        connection.send({"type": "error", "error": "That room doesn't exist."})
        return
    hub().join(connection, active["slug"])


def on_message(connection, event):
    client_id = event.get("client_id")

    def refuse(reason):
        connection.send({"type": "error", "error": reason, "client_id": client_id})

    active = find_room(event.get("room"))
    if active is None or active["slug"] != connection.room:
        return refuse("Open the room before sending a message.")
    body = event.get("body")
    body = body.strip() if isinstance(body, str) else ""
    if not body:
        return refuse("Type a message first.")
    if len(body) > MESSAGE_MAX:
        return refuse(f"Messages can be up to {MESSAGE_MAX:,} characters.")

    with hub().lock:
        try:
            message_id = get_db().execute(
                "INSERT INTO messages (room_id, user_id, body) VALUES (?, ?, ?)",
                (active["id"], connection.user_id, body),
            ).lastrowid
            message = get_db().execute(
                MESSAGE_COLUMNS + "WHERE messages.id = ?", (message_id,)
            ).fetchone()
        except (sqlite3.Error, UnicodeEncodeError):
            current_app.logger.exception("Could not save a message")
            return refuse("Your message couldn't be saved. Try again.")
        hub().send_message(connection, dict(message), client_id)


def on_typing(connection, _event):
    if connection.room:
        hub().send_typing(connection)


def on_read(connection, event):
    active = find_room(event.get("room"))
    message_id = event.get("message_id")
    if active is None or type(message_id) is not int or not 0 < message_id < 2**63:
        return
    with hub().lock:
        # Never move backwards, and never past the newest message that exists.
        get_db().execute(
            """INSERT INTO room_reads (user_id, room_id, last_read_message_id)
               SELECT :user, :room, COALESCE(MAX(id), 0)
               FROM messages WHERE room_id = :room AND id <= :message
               ON CONFLICT (user_id, room_id) DO UPDATE SET last_read_message_id =
                   MAX(last_read_message_id, excluded.last_read_message_id)""",
            {"user": connection.user_id, "room": active["id"], "message": message_id},
        )
        count = unread_counts(connection.user_id)[active["slug"]]
        # Sent to all of this person's tabs, so their badges agree.
        hub().send_to_user(
            connection.user_id, {"type": "read", "room": active["slug"], "unread": count}
        )


HANDLERS = {"join": on_join, "message": on_message, "typing": on_typing, "read": on_read}


@sock.route("/ws")
def live(ws):
    user = current_user()
    if not user:
        # Tell the browser with an event, then let it hang up. Closing from this
        # side with a special code doesn't work: Flask's server writes an HTTP
        # response as we return, and browsers report that as a broken connection.
        ws.send(json.dumps({"type": "signed_out"}))
        ws.receive(timeout=10)
        return

    connection = Connection(ws, user["id"], user["username"])
    with hub().lock:
        hub().add(connection)
        connection.send(
            {
                "type": "welcome",
                "unread": unread_counts(user["id"]),
                "online": hub().online_counts(),
            }
        )
    try:
        while True:
            raw = ws.receive(timeout=30)  # raises ConnectionClosed when the tab goes away
            if raw is None:
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            handler = isinstance(event, dict) and HANDLERS.get(str(event.get("type")))
            if handler:
                handler(connection, event)
    finally:
        hub().remove(connection)
