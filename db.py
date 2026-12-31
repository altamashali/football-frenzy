"""SQLite connection handling, table creation and the starting rooms."""

import sqlite3
from pathlib import Path

from flask import current_app, g

# England's flag is a sequence of invisible "tag" characters after a black flag,
# written as escapes so that no editor can silently strip them.
ENGLAND_FLAG = "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f"

# To add a league, add a line here and restart the app.
ROOMS = [
    ("premier-league", "English Premier League", ENGLAND_FLAG),
    ("laliga", "Spanish LaLiga", "🇪🇸"),
    ("bundesliga", "German Bundesliga", "🇩🇪"),
    ("serie-a", "Italian Serie A", "🇮🇹"),
    ("ligue-1", "French Ligue 1", "🇫🇷"),
    ("champions-league", "UEFA Champions League", "🇪🇺"),
]


def connect(path):
    # isolation_level=None means each statement commits by itself, so a long-lived
    # WebSocket connection never holds a transaction open.
    connection = sqlite3.connect(path, isolation_level=None, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def get_db():
    """Return this request's connection, opening it on first use."""
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_db(path):
    """Create any missing tables and rooms. Safe to run on every start."""
    connection = connect(path)
    try:
        # WAL lets people read history while someone else's message is being saved.
        connection.execute("PRAGMA journal_mode = WAL")
        schema = Path(__file__).with_name("schema.sql")
        connection.executescript(schema.read_text(encoding="utf-8"))
        connection.executemany(
            """INSERT INTO rooms (slug, name, flag, sort_order) VALUES (?, ?, ?, ?)
               ON CONFLICT (slug) DO UPDATE SET
                   name = excluded.name,
                   flag = excluded.flag,
                   sort_order = excluded.sort_order""",
            [(*room, position) for position, room in enumerate(ROOMS)],
        )
    finally:
        connection.close()
