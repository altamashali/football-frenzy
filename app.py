"""Football Frenzy: live chat rooms for football leagues. Run with: uv run app.py"""

import os
import secrets
import threading
from datetime import timedelta
from functools import partial
from pathlib import Path

from flask import Flask, request

import auth
import chat
import db
from hub import Hub


def load_secret_key(instance_path):
    """Use SECRET_KEY if set; otherwise create one once and keep it between restarts."""
    if key := os.environ.get("SECRET_KEY"):
        return key
    path = Path(instance_path) / "secret_key"
    try:
        # "x" fails if the file exists; 0o600 keeps it private to this user.
        with open(path, "x", opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
            file.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    return path.read_text()


def create_app(config=None):
    app = Flask(__name__)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.update(
        DATABASE=os.path.join(app.instance_path, "football_frenzy.db"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Set on the public site. Sign-in then works over HTTPS only.
        SESSION_COOKIE_SECURE=os.environ.get("FOOTBALL_FRENZY_HTTPS") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        MAX_CONTENT_LENGTH=64 * 1024,
        SOCK_SERVER_OPTIONS={
            "ping_interval": 25,  # notices browsers that vanished without closing
            "max_message_size": 64 * 1024,
            # Daemon threads let Ctrl+C stop the server while people are connected.
            "thread_class": partial(threading.Thread, daemon=True),
        },
    )
    app.config.update(config or {})
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = load_secret_key(app.instance_path)

    db.init_db(app.config["DATABASE"])
    app.teardown_appcontext(db.close_db)
    app.extensions["hub"] = Hub()
    app.jinja_env.globals["csrf_token"] = auth.csrf_token
    app.register_blueprint(auth.bp)
    app.register_blueprint(chat.bp)
    chat.sock.init_app(app)

    @app.after_request
    def add_headers(response):
        # Keeps the site out of search results. Don't also block crawlers in
        # robots.txt: they have to load a page to see this header.
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        # Stops the back button from showing chats after signing out.
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    return app


if __name__ == "__main__":
    # Not 5000: macOS uses that port for AirPlay.
    create_app().run(
        host="127.0.0.1",
        port=int(os.environ.get("PORT", 5001)),
        debug=os.environ.get("FLASK_DEBUG") == "1",
        threaded=True,
    )
