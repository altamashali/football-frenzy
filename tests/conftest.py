import json
import re
import threading

import pytest
from simple_websocket import Client
from werkzeug.serving import make_server

from app import create_app
from db import connect

PASSWORD = "correct-horse"


@pytest.fixture
def app(tmp_path):
    return create_app(
        {"TESTING": True, "SECRET_KEY": "test", "DATABASE": str(tmp_path / "test.db")}
    )


@pytest.fixture
def database(app):
    connection = connect(app.config["DATABASE"])
    yield connection
    connection.close()


def post(client, path, **fields):
    """Post a form the way a browser would, including its CSRF token."""
    page = client.get("/login", follow_redirects=True).get_data(as_text=True)
    token = re.search(r'name="csrf" value="([^"]+)"', page)
    return client.post(path, data={"csrf": token and token[1], **fields})


@pytest.fixture
def sign_up(app):
    def make(username, password=PASSWORD):
        client = app.test_client()
        response = post(client, "/signup", username=username, password=password)
        assert response.status_code == 302, response.get_data(as_text=True)
        return client

    return make


@pytest.fixture
def add_messages(database):
    """Save messages directly, as if they had been sent earlier."""

    def add(username, room, *bodies):
        for body in bodies:
            database.execute(
                """INSERT INTO messages (user_id, room_id, body) VALUES (
                       (SELECT id FROM users WHERE username = ?),
                       (SELECT id FROM rooms WHERE slug = ?), ?)""",
                (username, room, body),
            )

    return add


class Browser:
    """A signed-in WebSocket client talking to a real server."""

    def __init__(self, port, client=None, origin=None):
        # This client leaves the port out of its Host header (real browsers include
        # it), so the matching Origin has no port either.
        headers = {"Origin": origin or "http://127.0.0.1"}
        if client:
            headers["Cookie"] = f"session={client.get_cookie('session').value}"
        self.ws = Client.connect(f"ws://127.0.0.1:{port}/ws", headers=headers)

    def send(self, kind, **fields):
        self.ws.send(json.dumps({"type": kind, **fields}))

    def next(self, timeout=3):
        raw = self.ws.receive(timeout=timeout)
        return None if raw is None else json.loads(raw)

    def wait_for(self, kind):
        """Return the next event of this kind, skipping any others."""
        while event := self.next():
            if event["type"] == kind:
                return event
        raise AssertionError(f"No {kind!r} event arrived")

    def join(self, room):
        self.send("join", room=room)
        assert self.wait_for("joined")["room"] == room

    def drain(self):
        """Discard everything received so far."""
        while self.next(timeout=0.3):
            pass


@pytest.fixture
def server_port(app):
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port
    server.shutdown()


@pytest.fixture
def connect_browser(server_port):
    browsers = []

    def make(client=None, **options):
        browser = Browser(server_port, client, **options)
        browsers.append(browser)
        return browser

    yield make
    for browser in browsers:
        if browser.ws.connected:
            browser.ws.close()
