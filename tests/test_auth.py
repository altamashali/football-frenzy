import pytest
from conftest import PASSWORD, post

from app import create_app
from auth import USERNAME_PATTERN


def test_sign_up_signs_you_in(sign_up):
    client = sign_up("maria")
    assert client.get("/").headers["Location"] == "/chat"
    assert client.get("/chat").headers["Location"] == "/chat/premier-league"
    assert client.get("/chat/premier-league").status_code == 200


def test_password_is_stored_as_a_hash(sign_up, database):
    sign_up("maria")
    stored = database.execute("SELECT password_hash FROM users").fetchone()[0]
    assert PASSWORD not in stored
    assert stored.startswith("scrypt:")


def test_username_is_unique_ignoring_case(app, sign_up):
    sign_up("Maria")
    response = post(app.test_client(), "/signup", username="mARIA", password=PASSWORD)
    assert response.status_code == 409
    assert "taken" in response.get_data(as_text=True)


@pytest.mark.parametrize(
    ("username", "password"),
    [("ab", PASSWORD), ("a" * 21, PASSWORD), ("has space", PASSWORD), ("<b>x</b>", PASSWORD),
     ("ünal", PASSWORD), ("maria", "short"), ("maria", "x" * 129)],
)
def test_sign_up_rejects_bad_details(app, database, username, password):
    response = post(app.test_client(), "/signup", username=username, password=password)
    assert response.status_code == 400
    assert database.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_sign_in_and_out(app, sign_up):
    sign_up("maria")
    client = app.test_client()
    assert post(client, "/login", username="MARIA", password=PASSWORD).status_code == 302
    page = client.get("/chat/laliga")
    assert page.status_code == 200
    token = client.get("/chat/laliga").get_data(as_text=True).split('name="csrf" value="')[1]
    client.post("/logout", data={"csrf": token.split('"')[0]})
    assert client.get("/chat/laliga").status_code == 302


def test_wrong_username_and_wrong_password_look_the_same(app, sign_up):
    sign_up("maria")
    client = app.test_client()
    wrong_password = post(client, "/login", username="maria", password="not-it-at-all")
    unknown_user = post(client, "/login", username="nobody", password=PASSWORD)
    assert wrong_password.status_code == unknown_user.status_code == 401
    message = "username or password isn"
    assert message in wrong_password.get_data(as_text=True)
    assert message in unknown_user.get_data(as_text=True)


def test_posts_without_a_csrf_token_are_refused(app, database):
    response = app.test_client().post("/signup", data={"username": "maria", "password": PASSWORD})
    assert response.status_code == 400
    assert database.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_signed_out_visitors_are_kept_out(app):
    client = app.test_client()
    assert client.get("/chat/laliga").headers["Location"] == "/"
    assert client.get("/api/rooms/laliga/messages").status_code == 401


def test_random_usernames_are_valid_and_free(app, sign_up, monkeypatch):
    client = app.test_client()
    names = {client.get("/api/random-username").json["username"] for _ in range(30)}
    assert len(names) > 1
    assert all(USERNAME_PATTERN.fullmatch(name) for name in names)

    # With only one word pair and two numbers, it must skip the one that's taken.
    monkeypatch.setattr("auth.FIRST_WORDS", ["Swift"])
    monkeypatch.setattr("auth.SECOND_WORDS", ["Keeper"])
    rolls = iter([0, 0, 1])
    monkeypatch.setattr("auth.secrets.randbelow", lambda _limit: next(rolls))
    sign_up("swiftkeeper10")
    assert client.get("/api/random-username").json["username"] == "SwiftKeeper11"


# --- Public site settings ---


@pytest.mark.parametrize(("setting", "secure"), [("1", True), (None, False)])
def test_login_cookie_is_https_only_when_set(tmp_path, monkeypatch, setting, secure):
    monkeypatch.delenv("FOOTBALL_FRENZY_HTTPS", raising=False)
    if setting:
        monkeypatch.setenv("FOOTBALL_FRENZY_HTTPS", setting)
    app = create_app({"SECRET_KEY": "test", "DATABASE": str(tmp_path / "test.db")})
    cookie = app.test_client().get("/login").headers["Set-Cookie"]
    assert ("Secure" in cookie) == secure


@pytest.mark.parametrize(
    "url", ["/", "/login", "/chat/laliga", "/api/random-username", "/static/chat.js", "/missing"]
)
def test_search_engines_are_told_not_to_index(app, url):
    assert app.test_client().get(url).headers["X-Robots-Tag"] == "noindex, nofollow"
