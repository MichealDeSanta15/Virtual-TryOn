"""Sign in with Google: the pieces that must not be got wrong.

Google itself is stubbed at the two places it is contacted — the token exchange
and the userinfo call — so these run offline and deterministic. Everything else is
real: the state cookie, the PKCE pair, the account linking rules, the single-use
handoff code and the session it produces.
"""
import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from edgeai.accounts import AccountError, Accounts
from edgeai.config import Settings
from edgeai.oauth import GoogleOAuth, OAuthError, pkce_pair
from edgeai.server import create_app

CLIENT_ID = "test-client-id.apps.googleusercontent.com"
CLIENT_SECRET = "test-client-secret"
PUBLIC = "https://tryon.example"


class StubResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body or {}

    def json(self):
        return self._body


class StubGoogle:
    """Stands in for httpx.Client: records what was sent, replays a script."""

    def __init__(self, token="access-token", profile=None, token_status=200,
                 profile_status=200):
        self.token = token
        self.profile = profile or {"sub": "google-sub-1", "email": "ada@example.com",
                                   "email_verified": True, "name": "Ada Lovelace"}
        self.token_status = token_status
        self.profile_status = profile_status
        self.posts = []
        self.gets = []

    def post(self, url, data=None, headers=None):
        self.posts.append({"url": url, "data": data, "headers": headers})
        if self.token_status != 200:
            return StubResponse(self.token_status)
        return StubResponse(200, {"access_token": self.token})

    def get(self, url, headers=None):
        self.gets.append({"url": url, "headers": headers})
        if self.profile_status != 200:
            return StubResponse(self.profile_status)
        return StubResponse(200, self.profile)


def provider(**kwargs):
    return GoogleOAuth(CLIENT_ID, CLIENT_SECRET,
                       f"{PUBLIC}/api/auth/google/callback", **kwargs)


# ── the provider ────────────────────────────────────────────────────────

def test_authorize_url_carries_everything_google_needs():
    client = provider(client=StubGoogle())
    url = client.authorize_url("state-123", "challenge-abc")
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    assert parsed.netloc == "accounts.google.com"
    assert query["client_id"] == [CLIENT_ID]
    assert query["state"] == ["state-123"]
    assert query["code_challenge"] == ["challenge-abc"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == [f"{PUBLIC}/api/auth/google/callback"]
    assert query["prompt"] == ["select_account"]
    assert "openid" in query["scope"][0] and "email" in query["scope"][0]


def test_unconfigured_provider_refuses_to_start():
    with pytest.raises(OAuthError):
        GoogleOAuth("", "", "").authorize_url("s", "c")
    assert GoogleOAuth("id", "secret", "https://x/cb").configured
    assert not GoogleOAuth("id", "", "https://x/cb").configured


def test_pkce_challenge_is_the_s256_of_the_verifier():
    verifier, challenge = pkce_pair()
    expected = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    assert challenge == expected
    assert "=" not in challenge and "+" not in challenge and "/" not in challenge


def test_code_exchange_posts_the_verifier_and_the_secret():
    stub = StubGoogle()
    provider(client=stub).exchange_code("the-code", "the-verifier")
    sent = stub.posts[0]["data"]
    assert sent["code"] == "the-code"
    assert sent["code_verifier"] == "the-verifier"
    assert sent["client_secret"] == CLIENT_SECRET
    assert sent["grant_type"] == "authorization_code"


def test_code_exchange_failures_are_generic():
    with pytest.raises(OAuthError) as rejected:
        provider(client=StubGoogle(token_status=400)).exchange_code("c", "v")
    assert "secret" not in str(rejected.value).lower()
    with pytest.raises(OAuthError):
        provider(client=StubGoogle()).exchange_code("", "")


def test_profile_is_read_from_userinfo_and_normalised():
    stub = StubGoogle(profile={"sub": 42, "email": "Ada@Example.COM ",
                              "email_verified": True, "name": "Ada"})
    who = provider(client=stub).identity("token")
    assert who.subject == "42"
    assert who.email == "ada@example.com"
    assert who.email_verified is True and who.name == "Ada"
    assert stub.gets[0]["headers"]["Authorization"] == "Bearer token"


def test_profile_without_an_email_is_refused():
    stub = StubGoogle(profile={"sub": "1"})
    with pytest.raises(OAuthError):
        provider(client=stub).identity("token")
    with pytest.raises(OAuthError):
        provider(client=StubGoogle(profile_status=401)).identity("token")


# ── account linking ─────────────────────────────────────────────────────

def test_google_creates_then_reuses_one_account(tmp_path):
    accounts = Accounts(tmp_path / "users.db")
    first = accounts.login_google("sub-1", "ada@example.com", "Ada", True)
    assert first["created"] is True and first["linked"] is False
    assert first["user"]["google"] is True

    again = accounts.login_google("sub-1", "ada@example.com", "Ada", True)
    assert again["user"]["id"] == first["user"]["id"]
    assert again["created"] is False and again["linked"] is False
    assert accounts.count() == 1
    # A session token was issued each time, and each is usable.
    assert accounts.authenticate(again["token"])["id"] == first["user"]["id"]


def test_google_links_an_existing_password_account_when_verified(tmp_path):
    accounts = Accounts(tmp_path / "users.db")
    password_account = accounts.register("ada@example.com", "correct horse battery")
    linked = accounts.login_google("sub-9", "ada@example.com", "Ada", True)
    assert linked["user"]["id"] == password_account["user"]["id"]
    assert linked["linked"] is True and linked["user"]["google"] is True
    # Both methods now work on the same account.
    assert accounts.login("ada@example.com", "correct horse battery")["user"]["id"] \
        == password_account["user"]["id"]
    assert accounts.count() == 1


def test_google_will_not_link_or_create_on_an_unverified_address(tmp_path):
    accounts = Accounts(tmp_path / "users.db")
    accounts.register("ada@example.com", "correct horse battery")
    with pytest.raises(AccountError):
        accounts.login_google("sub-9", "ada@example.com", "Ada", email_verified=False)
    with pytest.raises(AccountError):
        accounts.login_google("sub-10", "bob@example.com", "Bob", email_verified=False)
    assert accounts.count() == 1


def test_google_respects_closed_signup_but_still_signs_in_members(tmp_path):
    accounts = Accounts(tmp_path / "users.db")
    accounts.login_google("sub-1", "ada@example.com", "Ada", True)
    with pytest.raises(AccountError):
        accounts.login_google("sub-2", "bob@example.com", "Bob", True, allow_create=False)
    # The existing member is unaffected by the closed door.
    assert accounts.login_google("sub-1", "ada@example.com", "Ada", True,
                                 allow_create=False)["user"]["email"] == "ada@example.com"


def test_a_google_account_has_no_password_to_guess(tmp_path):
    accounts = Accounts(tmp_path / "users.db")
    created = accounts.login_google("sub-1", "ada@example.com", "Ada", True)
    # The same generic message as a wrong password: no confirming which accounts
    # exist, and no way in with a blank password.
    with pytest.raises(AccountError) as wrong:
        accounts.login("ada@example.com", "")
    with pytest.raises(AccountError) as missing:
        accounts.login("nobody@example.com", "anything at all")
    assert str(wrong.value) == str(missing.value)
    with pytest.raises(AccountError):
        accounts.change_password(created["user"]["id"], "", "a new passphrase here")


# ── handoff codes ───────────────────────────────────────────────────────

def test_handoff_code_is_single_use_and_short_lived(tmp_path):
    accounts = Accounts(tmp_path / "users.db")
    created = accounts.login_google("sub-1", "ada@example.com", "Ada", True)
    code = accounts.issue_login_code(created["user"]["id"])
    assert accounts.redeem_login_code(code)["user"]["id"] == created["user"]["id"]
    assert accounts.redeem_login_code(code) is None      # spent
    assert accounts.redeem_login_code("x" * 40) is None  # never existed

    stale = accounts.issue_login_code(created["user"]["id"])
    accounts.conn.execute("UPDATE login_codes SET expires_at = 0")
    accounts.conn.commit()
    assert accounts.redeem_login_code(stale) is None


def test_the_code_is_not_stored_in_the_clear(tmp_path):
    accounts = Accounts(tmp_path / "users.db")
    created = accounts.login_google("sub-1", "ada@example.com", "Ada", True)
    code = accounts.issue_login_code(created["user"]["id"])
    stored = [row[0] for row in accounts.conn.execute("SELECT code_hash FROM login_codes")]
    assert code not in stored and len(stored[0]) == 64


# ── the HTTP flow ───────────────────────────────────────────────────────

@pytest.fixture
def client(tmp_path, monkeypatch):
    from edgeai import oauth as oauth_module

    stub = StubGoogle()
    monkeypatch.setattr(oauth_module.GoogleOAuth, "_http", lambda self: stub)

    settings = Settings(model_dir=tmp_path / "models", data_dir=tmp_path / "data",
                        google_client_id=CLIENT_ID, google_client_secret=CLIENT_SECRET,
                        public_url=PUBLIC)
    app = create_app(settings, "operator-token-for-tests-1234")
    with TestClient(app) as c:
        c.stub = stub
        yield c


def start(client):
    response = client.get("/api/auth/google/start", follow_redirects=False)
    assert response.status_code == 307
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    state = parse_qs(urlparse(response.headers["location"]).query)["state"][0]
    return response, state


def test_config_advertises_google_only_when_configured(client, tmp_path):
    assert client.get("/api/auth/config").json()["google"] is True
    plain = create_app(Settings(model_dir=tmp_path / "m2", data_dir=tmp_path / "d2"),
                       "operator-token-for-tests-1234")
    with TestClient(plain) as other:
        assert other.get("/api/auth/config").json()["google"] is False
        assert other.get("/api/auth/google/start",
                         follow_redirects=False).status_code == 503


def test_start_redirects_to_google_and_hides_the_state_in_a_cookie(client):
    response, state = start(client)
    location = response.headers["location"]
    assert location.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    # The state is in the URL because Google must echo it, but the PKCE verifier
    # is not: it stays in the cookie.
    assert "code_challenge=" in location
    assert "verifier" not in location


def test_callback_refuses_a_mismatched_state(client):
    start(client)
    client.cookies.set("edgeai_oauth", "x:y")
    response = client.get("/api/auth/google/callback?code=abc&state=not-the-one",
                          follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].endswith("?oauth_error=state")


def test_callback_refuses_without_the_cookie(client):
    response = client.get("/api/auth/google/callback?code=abc&state=abc",
                          follow_redirects=False)
    assert response.headers["location"].endswith("?oauth_error=state")


def test_full_round_trip_yields_a_working_session(client):
    _, state = start(client)
    response = client.get(f"/api/auth/google/callback?code=the-code&state={state}",
                          follow_redirects=False)
    assert response.status_code == 303
    location = response.headers["location"]
    assert "oauth_error" not in location
    handoff = parse_qs(urlparse(location).query)["oauth"][0]
    # The browser is told to drop the OAuth cookie, and the handoff code is a
    # body-less POST away from a session — never the session itself.
    assert "Max-Age=0" in response.headers["set-cookie"]

    exchanged = client.post("/api/auth/oauth/exchange", json={"code": handoff})
    assert exchanged.status_code == 200
    token = exchanged.json()["token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "ada@example.com"
    assert me.json()["kind"] == "user"

    # Replaying the code gets nothing.
    assert client.post("/api/auth/oauth/exchange",
                       json={"code": handoff}).status_code == 400


def test_callback_reports_a_refusal_from_google(client):
    _, state = start(client)
    client.stub.profile_status = 401
    response = client.get(f"/api/auth/google/callback?code=c&state={state}",
                          follow_redirects=False)
    assert response.headers["location"].endswith("?oauth_error=google")


def test_denied_consent_comes_back_as_a_message(client):
    response = client.get("/api/auth/google/callback?error=access_denied",
                          follow_redirects=False)
    assert response.headers["location"].endswith("?oauth_error=denied")


def test_signup_closed_blocks_a_new_google_account_over_http(tmp_path, monkeypatch):
    from edgeai import oauth as oauth_module
    monkeypatch.setattr(oauth_module.GoogleOAuth, "_http", lambda self: StubGoogle())
    settings = Settings(model_dir=tmp_path / "m", data_dir=tmp_path / "d",
                        allow_signup=False, google_client_id=CLIENT_ID,
                        google_client_secret=CLIENT_SECRET, public_url=PUBLIC)
    with TestClient(create_app(settings, "operator-token-for-tests-1234")) as client:
        _, state = start(client)
        response = client.get(f"/api/auth/google/callback?code=c&state={state}",
                              follow_redirects=False)
        assert response.headers["location"].endswith("?oauth_error=account")


def test_the_session_payload_never_carries_google_internals(client):
    _, state = start(client)
    response = client.get(f"/api/auth/google/callback?code=c&state={state}",
                          follow_redirects=False)
    handoff = parse_qs(urlparse(response.headers["location"]).query)["oauth"][0]
    body = client.post("/api/auth/oauth/exchange", json={"code": handoff}).json()
    assert "google_sub" not in json.dumps(body)
    assert "sub-1" not in json.dumps(body) and "google-sub-1" not in json.dumps(body)
    assert body["user"]["google"] is True