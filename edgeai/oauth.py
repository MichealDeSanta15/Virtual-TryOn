"""Sign in with Google, without a JavaScript SDK and without a new dependency.

The flow is the plain server-side authorization-code one:

1. `/api/auth/google/start` mints a `state` and a PKCE verifier, keeps them in a
   short-lived cookie, and redirects to Google.
2. Google redirects back to `/api/auth/google/callback` with a code.
3. The server exchanges that code (using the client secret, over TLS) for an
   access token, and reads the profile from the userinfo endpoint.
4. The account is found, linked or created, and a normal session token is issued.

Verifying the ID token as a JWT is deliberately not done: the code exchange
already happened server-to-server over TLS with our own secret, and the userinfo
call is authenticated by the access token that exchange returned. That keeps RSA
verification (and a JWT dependency) out of the picture while giving the same
assurance — the identity comes from Google, not from the browser.

`email_verified` is enforced. An unverified Google address may not be linked to an
existing password account, because that would let someone claim an address they do
not control.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

SCOPES = "openid email profile"


class OAuthError(RuntimeError):
    """A refusal that is safe to show a person; never includes a token."""


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str
    email_verified: bool
    name: str


def new_state() -> str:
    return secrets.token_urlsafe(24)


def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge). PKCE stops a stolen code being replayed."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


class GoogleOAuth:
    def __init__(self, client_id: str, client_secret: str, redirect_uri: str,
                 client=None):
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.redirect_uri = (redirect_uri or "").strip()
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.redirect_uri)

    def _http(self):
        if self._client is not None:
            return self._client
        import httpx
        return httpx.Client(timeout=10.0)

    def authorize_url(self, state: str, challenge: str) -> str:
        if not self.configured:
            raise OAuthError("Google sign-in is not configured on this server")
        query = urlencode({
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": SCOPES,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            # Always let the person choose: this is a shared-room app as much as
            # a personal one.
            "prompt": "select_account",
        })
        return f"{AUTHORIZE_URL}?{query}"

    def exchange_code(self, code: str, verifier: str) -> str:
        """Trade the authorization code for an access token."""
        if not code or not verifier:
            raise OAuthError("Google rejected the sign-in attempt")
        response = self._http().post(TOKEN_URL, data={
            "code": code,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "redirect_uri": self.redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        }, headers={"Accept": "application/json"})
        if response.status_code != 200:
            raise OAuthError("Google rejected the sign-in attempt")
        body = response.json()
        token = body.get("access_token")
        if not token:
            raise OAuthError("Google did not return an access token")
        return token

    def identity(self, access_token: str) -> GoogleIdentity:
        response = self._http().get(
            USERINFO_URL, headers={"Authorization": f"Bearer {access_token}",
                                   "Accept": "application/json"})
        if response.status_code != 200:
            raise OAuthError("Google did not return a profile")
        body = response.json()
        subject = body.get("sub")
        email = (body.get("email") or "").strip().lower()
        if not subject or not email:
            raise OAuthError("This Google account has no email address")
        return GoogleIdentity(
            subject=str(subject),
            email=email,
            email_verified=bool(body.get("email_verified")),
            name=(body.get("name") or email.split("@")[0])[:80],
        )