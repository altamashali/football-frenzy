"""Accounts: sign up, sign in, sign out and random usernames."""

import re
import secrets
import sqlite3
from functools import wraps

from flask import (
    Blueprint,
    abort,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from db import get_db

bp = Blueprint("auth", __name__)

USERNAME_PATTERN = re.compile(r"[A-Za-z0-9_]{3,20}")
PASSWORD_MIN = 8
PASSWORD_MAX = 128

# The longest pair plus two digits must stay within the 20-character limit.
FIRST_WORDS = [
    "Swift", "Golden", "Rapid", "Mighty", "Flying", "Clever", "Roaring", "Lucky",
    "Fearless", "Electric", "Super", "Curling", "Thunder", "Midfield", "Sunday",
]
SECOND_WORDS = [
    "Keeper", "Striker", "Winger", "Sweeper", "Captain", "Volley", "Nutmeg",
    "Playmaker", "Libero", "Header", "Boot", "Crossbar", "Dribbler", "Poacher",
]


def current_user():
    """Return the signed-in user's row, or None."""
    if "user" not in g:
        user_id = session.get("user_id")
        g.user = user_id and get_db().execute(
            "SELECT id, username FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    return g.user


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            if request.path.startswith("/api/"):
                return jsonify(error="Please sign in."), 401
            return redirect(url_for("auth.landing"))
        return view(*args, **kwargs)

    return wrapped


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


@bp.before_app_request
def check_csrf():
    """Refuse form posts that didn't come from one of our own pages."""
    if request.method == "POST":
        expected = session.get("csrf", "")
        given = request.form.get("csrf", "")
        if not expected or not secrets.compare_digest(expected.encode(), given.encode()):
            abort(400, "This form has expired. Go back, reload the page and try again.")


def sign_in(user_id):
    session.clear()
    session["user_id"] = user_id
    session.permanent = True


def landing_page(mode, error=None, username="", status=200):
    rooms = get_db().execute("SELECT name, flag FROM rooms ORDER BY sort_order").fetchall()
    page = render_template(
        "landing.html", mode=mode, error=error, username=username, rooms=rooms
    )
    return page, status


@bp.get("/")
def landing():
    if current_user():
        return redirect(url_for("chat.home"))
    return landing_page("signup")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return redirect(url_for("chat.home")) if current_user() else landing_page("login")

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    user = get_db().execute(
        "SELECT id, password_hash FROM users WHERE username = ?", (username,)
    ).fetchone()
    if (
        user is None
        or len(password) > PASSWORD_MAX
        or not check_password_hash(user["password_hash"], password)
    ):
        return landing_page("login", "That username or password isn't right.", username, 401)
    sign_in(user["id"])
    return redirect(url_for("chat.home"))


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "GET":
        return redirect(url_for("chat.home")) if current_user() else landing_page("signup")

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    if not USERNAME_PATTERN.fullmatch(username):
        error = "Use 3 to 20 letters, numbers or underscores for your username."
        return landing_page("signup", error, username, 400)
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        error = f"Use a password between {PASSWORD_MIN} and {PASSWORD_MAX} characters."
        return landing_page("signup", error, username, 400)

    password_hash = generate_password_hash(password)
    db = get_db()
    try:
        with db:  # commits at the end, or undoes both inserts if either fails
            db.execute("BEGIN IMMEDIATE")
            user_id = db.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (username, password_hash),
            ).lastrowid
            # Start new people fully caught up instead of with a wall of unread badges.
            db.execute(
                """INSERT INTO room_reads (user_id, room_id, last_read_message_id)
                   SELECT ?, rooms.id, COALESCE(MAX(messages.id), 0)
                   FROM rooms LEFT JOIN messages ON messages.room_id = rooms.id
                   GROUP BY rooms.id""",
                (user_id,),
            )
    except sqlite3.IntegrityError:
        return landing_page("signup", "That username is taken. Try another.", username, 409)
    sign_in(user_id)
    return redirect(url_for("chat.home"))


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


@bp.get("/api/random-username")
def random_username():
    db = get_db()
    for _ in range(50):
        number = secrets.randbelow(90) + 10
        username = f"{secrets.choice(FIRST_WORDS)}{secrets.choice(SECOND_WORDS)}{number}"
        taken = db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone()
        if not taken:
            return jsonify(username=username)
    return jsonify(error="Couldn't find a free username. Try typing one."), 503
