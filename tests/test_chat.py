import pytest
from simple_websocket import ConnectionError

from chat import MESSAGE_MAX
from db import ENGLAND_FLAG, init_db


def bodies(response):
    return [message["body"] for message in response.json["messages"]]


# --- Rooms and history ---


def test_six_rooms_with_flags(app, database):
    init_db(app.config["DATABASE"])  # a second start must not duplicate them
    rooms = database.execute("SELECT name, flag FROM rooms ORDER BY sort_order").fetchall()
    assert [tuple(room) for room in rooms] == [
        ("English Premier League", ENGLAND_FLAG),
        ("Spanish LaLiga", "🇪🇸"),
        ("German Bundesliga", "🇩🇪"),
        ("Italian Serie A", "🇮🇹"),
        ("French Ligue 1", "🇫🇷"),
        ("UEFA Champions League", "🇪🇺"),
    ]


def test_history_pages_backwards_and_forwards(sign_up, add_messages):
    client = sign_up("maria")
    add_messages("maria", "laliga", *[f"m{n}" for n in range(1, 121)])
    url = "/api/rooms/laliga/messages"

    latest = client.get(url)
    assert bodies(latest) == [f"m{n}" for n in range(71, 121)]
    assert latest.json["has_more"] is True

    first_id = latest.json["messages"][0]["id"]
    older = client.get(f"{url}?before={first_id}")
    assert bodies(older) == [f"m{n}" for n in range(21, 71)]
    oldest = client.get(f"{url}?before={older.json['messages'][0]['id']}")
    assert bodies(oldest) == [f"m{n}" for n in range(1, 21)]
    assert oldest.json["has_more"] is False

    newer = client.get(f"{url}?after={first_id}")
    assert bodies(newer) == [f"m{n}" for n in range(72, 121)]
    assert newer.json["has_more"] is False


def test_rooms_are_separate(sign_up, add_messages):
    client = sign_up("maria")
    add_messages("maria", "laliga", "hola")
    add_messages("maria", "serie-a", "ciao")
    assert bodies(client.get("/api/rooms/laliga/messages")) == ["hola"]
    assert bodies(client.get("/api/rooms/serie-a/messages")) == ["ciao"]
    assert client.get("/api/rooms/nope/messages").status_code == 404
    assert client.get("/chat/nope").status_code == 404


# --- Live events ---


def test_messages_reach_the_room_and_are_saved(sign_up, connect_browser):
    maria, sam = sign_up("maria"), sign_up("sam")
    a, b = connect_browser(maria), connect_browser(sam)
    a.join("laliga")
    b.join("laliga")

    a.send("message", room="laliga", body="  <b>gol</b> ⚽ ", client_id="x1")
    sent, received = a.wait_for("message"), b.wait_for("message")
    assert received["message"]["body"] == "<b>gol</b> ⚽"
    assert received["message"]["username"] == "maria"
    assert sent["client_id"] == "x1"
    assert "client_id" not in received
    assert bodies(sam.get("/api/rooms/laliga/messages")) == ["<b>gol</b> ⚽"]


def test_sender_cannot_be_faked(sign_up, connect_browser):
    a = connect_browser(sign_up("maria"))
    a.join("laliga")
    a.send("message", room="laliga", body="hi", username="sam", user_id=99)
    assert a.wait_for("message")["message"]["username"] == "maria"


def test_unread_counts(sign_up, connect_browser, add_messages):
    maria = sign_up("maria")
    add_messages("maria", "laliga", "before sam joined")
    sam = sign_up("sam")
    a, b = connect_browser(maria), connect_browser(sam)
    assert b.wait_for("welcome")["unread"]["laliga"] == 0
    a.join("laliga")
    b.join("serie-a")
    for body in ("one", "two"):
        a.send("message", room="laliga", body=body)
        assert b.wait_for("unread") == {"type": "unread", "room": "laliga"}
    last_id = [a.wait_for("message") for _ in range(2)][-1]["message"]["id"]

    # The count survives a new connection, and your own messages never count.
    second_tab = connect_browser(sam)
    assert second_tab.wait_for("welcome")["unread"]["laliga"] == 2
    assert connect_browser(maria).wait_for("welcome")["unread"]["laliga"] == 0

    # Reading in one tab clears the badge in the other, and can't be undone.
    b.send("read", room="laliga", message_id=last_id)
    assert second_tab.wait_for("read") == {"type": "read", "room": "laliga", "unread": 0}
    b.send("read", room="laliga", message_id=1)
    assert second_tab.wait_for("read")["unread"] == 0


def test_reading_ahead_does_not_hide_future_messages(sign_up, connect_browser):
    a, b = connect_browser(sign_up("maria")), connect_browser(sign_up("sam"))
    b.send("read", room="laliga", message_id=999_999)
    assert b.wait_for("read")["unread"] == 0
    a.join("laliga")
    a.send("message", room="laliga", body="new")
    b.wait_for("unread")
    b.send("read", room="laliga", message_id=0)  # ignored: not a real id
    b.send("read", room="serie-a", message_id=1)
    assert b.wait_for("read")["room"] == "serie-a"
    b.send("read", room="laliga", message_id=1)
    assert b.wait_for("read") == {"type": "read", "room": "laliga", "unread": 0}


def test_online_counts_people_not_tabs(sign_up, connect_browser):
    maria, sam = sign_up("maria"), sign_up("sam")
    a = connect_browser(maria)
    a.join("laliga")
    assert a.wait_for("presence")["online"] == {"laliga": 1}

    connect_browser(maria).join("laliga")  # same person, second tab: no change
    b = connect_browser(sam)
    assert b.wait_for("welcome")["online"] == {"laliga": 1}
    b.join("laliga")
    assert a.wait_for("presence")["online"] == {"laliga": 2}
    b.join("serie-a")
    assert a.wait_for("presence")["online"] == {"laliga": 1, "serie-a": 1}
    b.ws.close()
    assert a.wait_for("presence")["online"] == {"laliga": 1}


def test_typing_reaches_only_others_in_the_room(sign_up, connect_browser):
    a, b, c = (connect_browser(sign_up(name)) for name in ("maria", "sam", "lee"))
    a.join("laliga")
    b.join("laliga")
    c.join("serie-a")
    a.drain()
    c.drain()
    a.send("typing")
    assert b.wait_for("typing") == {"type": "typing", "room": "laliga", "username": "maria"}
    assert a.next(timeout=0.3) is None
    assert c.next(timeout=0.3) is None


def test_bad_messages_are_refused(sign_up, connect_browser):
    maria = sign_up("maria")
    a = connect_browser(maria)
    a.send("message", room="laliga", body="not joined", client_id="1")
    assert a.wait_for("error")["client_id"] == "1"
    a.join("laliga")
    for body in ("   ", None, "x" * (MESSAGE_MAX + 1), "\ud800"):
        a.send("message", room="laliga", body=body)
        assert a.wait_for("error")["error"]
    a.send("message", room="serie-a", body="wrong room")
    assert a.wait_for("error")["error"]
    a.send("join", room="nope")
    assert a.wait_for("error")["error"]
    for junk in ("not json", "[]", '"hi"', "{}", '{"type": ["join"]}'):
        a.ws.send(junk)
    # Still working after all that, and nothing was saved.
    a.send("message", room="laliga", body="x" * MESSAGE_MAX)
    a.wait_for("message")
    assert len(bodies(maria.get("/api/rooms/laliga/messages"))) == 1


def test_signed_out_connection_gets_nothing_but_a_notice(sign_up, connect_browser):
    stranger = connect_browser()
    assert stranger.next() == {"type": "signed_out"}
    a = connect_browser(sign_up("maria"))
    a.join("laliga")
    a.send("message", room="laliga", body="private")
    a.wait_for("message")
    assert stranger.next(timeout=0.3) is None


def test_other_websites_cannot_connect(sign_up, connect_browser):
    with pytest.raises(ConnectionError):
        connect_browser(sign_up("maria"), origin="https://evil.example")
