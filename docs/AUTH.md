# Signing in

Two ways in, and one operator credential.

| Who | How | What they get |
|---|---|---|
| The machine's owner | `EDGEAI_TOKEN` from the terminal | Everything, no rate limits, the `data/assets` directory |
| Anyone else | Email + password, or Google | Their own assets, looks, favourites and hourly budget |

## Email and password

`POST /api/auth/register` and `POST /api/auth/login`. The password is hashed with
`hashlib.scrypt` (n=2¹⁴, per-user salt) and the session token is 32 random bytes
stored only as a SHA-256 digest, so a copy of the database is not a set of live
credentials. Login answers are generic and take the same work whether or not the
address exists.

## Google

Server-side authorization-code flow with PKCE. No JavaScript SDK, no third-party
script on the page: the button is an ordinary link to `/api/auth/google/start`.

```
browser ──link──► /api/auth/google/start
                   sets an HttpOnly state+PKCE cookie, 307 to Google
   ─────────────► accounts.google.com  (the person consents)
   ◄───────────── /api/auth/google/callback?code=…&state=…
                   checks state, exchanges the code, reads the profile
                   303 to /?oauth=<one-time code>
   ──POST────────► /api/auth/oauth/exchange {code}  → session token
```

Why it is shaped that way:

- **The session token never travels in a URL.** The callback hands back a
  60-second, single-use code that is hashed at rest; the app swaps it for the
  token over POST and strips the code from the address bar.
- **The state and PKCE verifier live in an `HttpOnly` cookie scoped to
  `/api/auth/google`.** A callback that does not present the same state is
  refused, which is what stops a login-CSRF. PKCE stops a stolen code being
  replayed against the token endpoint.
- **No JWT library, no RSA verification.** The code exchange happens
  server-to-server over TLS with our own client secret, and the profile is read
  from the userinfo endpoint using the access token that exchange returned. That
  identity comes from Google, not from the browser.
- **`email_verified` is enforced.** A Google identity may only be linked to an
  existing password account if Google says the address is verified — otherwise
  anyone could claim an address by creating a Google account that says so.
- **Linking is explicit and one-way.** First Google sign-in on a known address
  links it; after that both methods work. A second Google account claiming the
  same address is refused.
- **Closed sign-up still lets members in.** With `EDGEAI_ALLOW_SIGNUP=0`, Google
  sign-in works for accounts that already exist and refuses to create new ones.

A Google-only account stores an empty password hash, so `POST /api/auth/login`
cannot be used against it (and answers with the same generic message as a wrong
password). Changing a password is refused with a clear message rather than a
confusing failure.

## Setting up the Google client

1. <https://console.cloud.google.com/> → create (or pick) a project.
2. **APIs & Services → OAuth consent screen** → External → fill in the app name,
   support email and developer contact. Add scopes `openid`, `email`, `profile`.
   While the app is in *Testing*, only the test users you add can sign in; publish
   it when you are ready.
3. **APIs & Services → Credentials → Create credentials → OAuth client ID** →
   *Web application*.
4. **Authorised redirect URIs** — these must match exactly, including the scheme
   and the trailing path, one line per environment:

   ```
   http://127.0.0.1:8030/api/auth/google/callback
   https://your-project.vercel.app/api/auth/google/callback
   ```

   `127.0.0.1` and `localhost` are different origins to Google; add whichever you
   actually open.

5. Copy the client ID and secret into the environment:

   ```
   GOOGLE_CLIENT_ID=....apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=...
   EDGEAI_PUBLIC_URL=https://your-project.vercel.app
   ```

   `EDGEAI_PUBLIC_URL` is what the redirect URI is built from. Leave it unset
   locally and it is derived from the request, which is right behind a proxy that
   forwards the original host — but set it in production, because a wrong guess
   there is a `redirect_uri_mismatch` from Google.

Without `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, `/api/auth/config` reports
`google: false`, the button is not rendered, and `/api/auth/google/start` answers
503. Nothing half-works.

## Tests

`tests/test_oauth.py` covers the pieces that are easy to get wrong and expensive to
get wrong: the PKCE challenge really being the S256 of the verifier, the state
cookie being required and compared, the exchange carrying the verifier and secret,
the profile being normalised, unverified addresses being refused for linking,
closed sign-up refusing new Google accounts, the handoff code being single-use,
expiring and stored only as a digest, and the session payload never leaking the
Google subject.

Google itself is stubbed at the two places it is contacted, so the suite runs
offline. What is *not* covered by an automated test: a real consent screen, and
therefore a real Google token. That needs a browser and your client credentials.

## What this is not

No refresh tokens, no offline access, no Google Drive or Calendar scopes. The app
asks for `openid email profile` and nothing else. There is no account deletion
endpoint yet, and no way to unlink a Google identity from the UI.