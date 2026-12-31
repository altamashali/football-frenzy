CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS rooms (
    id         INTEGER PRIMARY KEY,
    slug       TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    flag       TEXT NOT NULL,
    sort_order INTEGER NOT NULL
);

-- Every room's messages live here; room_id says which room each belongs to.
-- AUTOINCREMENT guarantees ids only ever go up, which history paging relies on.
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id    INTEGER NOT NULL REFERENCES rooms(id),
    user_id    INTEGER NOT NULL REFERENCES users(id),
    body       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_messages_room ON messages(room_id, id);

-- How far each person has read in each room, for the unread badges.
CREATE TABLE IF NOT EXISTS room_reads (
    user_id              INTEGER NOT NULL REFERENCES users(id),
    room_id              INTEGER NOT NULL REFERENCES rooms(id),
    last_read_message_id INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, room_id)
);
