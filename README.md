# ⚽ Football Frenzy

Live chat rooms for football leagues, built with Flask, plain HTML/CSS/JS and SQLite.

- Six rooms: Premier League, LaLiga, Bundesliga, Serie A, Ligue 1 and Champions League
- Accounts with just a username and password, plus a random username generator
- Live messages with saved history, online counts, unread badges and typing indicators

## Run it

You need Python 3.10 or newer.

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -r requirements.txt
```

```bash
.venv/bin/python app.py
```

Open <http://127.0.0.1:5001>. The database is created on first start.

To chat with yourself, open `http://127.0.0.1:5001` in one tab and `http://localhost:5001` in another. The browser treats them as different sites, so you can sign in to a different account in each.

Run the tests with:

```bash
.venv/bin/pytest
```

### Settings

All are optional environment variables.

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `5001` | Port to run on (macOS uses 5000 for AirPlay) |
| `SECRET_KEY` | Created in `instance/secret_key` | Signs session cookies |
| `FLASK_DEBUG` | Off | Set to `1` to reload when code changes |

## How it works

**HTTP** handles pages, accounts and message history. **WebSocket** handles everything live, because the server needs to push events to the browser.

| Browser sends | Server sends |
|---|---|
| `join`: opened a room | `welcome`: unread and online counts on connecting |
| `message`: new message | `joined`: live delivery for the room has started |
| `typing` | `message`: new message in the open room |
| `read`: newest message seen | `unread`: new message in another room |
| | `read`: updated unread count for a room |
| | `presence`: online count per room |
| | `typing`, `error` |
| | `signed_out`: the session has ended |

If the connection drops, the browser reconnects, fetches what it missed, and puts any unsent message back in the message box.

### Database

| Table | Holds |
|---|---|
| `users` | Username and password hash |
| `rooms` | League name, flag and position in the sidebar |
| `messages` | Every room's messages; `room_id` says which room each belongs to |
| `room_reads` | The last message each person has read in each room |

Passwords are stored as salted scrypt hashes, which can't be turned back into the password.

To add a league, add a line to `ROOMS` in `db.py` and restart.

### Files

| File | Purpose |
|---|---|
| `app.py` | App setup and start command |
| `auth.py` | Sign up, sign in, sign out, random usernames |
| `chat.py` | Chat pages, history and WebSocket events |
| `hub.py` | Tracks who is connected and delivers live events |
| `db.py`, `schema.sql` | Database connection, tables and rooms |

## Before putting it online

`python app.py` uses Flask's development server, which is meant for local use. For a public site you would also need:

- A production server, running as a **single process** with many threads. Connections are tracked in memory, so several processes wouldn't see each other's users.
- HTTPS, with `SESSION_COOKIE_SECURE` turned on.
- Rate limiting, moderation and password reset, none of which exist yet.
