"""Keeps track of who is connected, and delivers live events to them.

Everything here lives in memory, so the app must run as one server process.
"""

import json
import queue
import socket
import threading

from simple_websocket import ConnectionClosed

# If this many events pile up, the browser has stopped reading. Drop it; it will
# reconnect and fetch whatever it missed.
MAX_QUEUED_EVENTS = 256


class Connection:
    """One open browser tab.

    Events go through a queue with its own writer thread, so one slow browser
    can't hold up delivery to everyone else.
    """

    def __init__(self, ws, user_id, username):
        self.ws = ws
        self.user_id = user_id
        self.username = username
        self.room = None  # slug of the room this tab has open
        self._events = queue.Queue(MAX_QUEUED_EVENTS)
        threading.Thread(target=self._write, daemon=True).start()

    def send(self, event):
        try:
            self._events.put_nowait(json.dumps(event))
        except queue.Full:
            self._drop()

    def stop(self):
        try:
            self._events.put_nowait(None)
        except queue.Full:
            self._drop()

    def _write(self):
        while (event := self._events.get()) is not None:
            try:
                self.ws.send(event)
            except (ConnectionClosed, OSError):
                return

    def _drop(self):
        try:
            self.ws.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # already closed


class Hub:
    def __init__(self):
        # Hold this while saving a message and sending it out, so that everyone
        # receives messages in the same order as their ids.
        self.lock = threading.RLock()
        self._connections = set()

    def add(self, connection):
        with self.lock:
            self._connections.add(connection)

    def remove(self, connection):
        with self.lock:
            before = self.online_counts()
            self._connections.discard(connection)
            self._announce_if_changed(before)
        connection.stop()

    def join(self, connection, room):
        with self.lock:
            before = self.online_counts()
            connection.room = room
            # Sent before any message from the room, so the browser knows exactly
            # when live delivery began and can fetch anything earlier.
            connection.send({"type": "joined", "room": room})
            self._announce_if_changed(before)

    def online_counts(self):
        """Distinct people per room, so two tabs in one room count once."""
        with self.lock:
            people = {(c.room, c.user_id) for c in self._connections if c.room}
        counts = {}
        for room, _user_id in people:
            counts[room] = counts.get(room, 0) + 1
        return counts

    def send_message(self, sender, message, client_id):
        with self.lock:
            for connection in self._connections:
                if connection is sender:
                    connection.send(
                        {"type": "message", "message": message, "client_id": client_id}
                    )
                elif connection.room == message["room"]:
                    connection.send({"type": "message", "message": message})
                elif connection.user_id != sender.user_id:
                    connection.send({"type": "unread", "room": message["room"]})

    def send_typing(self, sender):
        with self.lock:
            for connection in self._connections:
                if connection.room == sender.room and connection.user_id != sender.user_id:
                    connection.send(
                        {"type": "typing", "room": sender.room, "username": sender.username}
                    )

    def send_to_user(self, user_id, event):
        with self.lock:
            for connection in self._connections:
                if connection.user_id == user_id:
                    connection.send(event)

    def _announce_if_changed(self, before):
        counts = self.online_counts()
        if counts != before:
            for connection in self._connections:
                connection.send({"type": "presence", "online": counts})
