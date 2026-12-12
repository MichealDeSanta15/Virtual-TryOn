# Deploying it

The app is one Python service that serves the built frontend, the catalog API,
the AR mirror's model and wasm, and (when it has a GPU) diffusion. That shape
makes the free deployment story simple: run the same image twice if you want,
one tier without a GPU and one on a machine that has one.

Everything below is free-tier friendly. Nothing here requires a paid API, a CDN
or an account with anyone except the host you pick.

## What each tier can do

| | Web tier (any free container host) | Studio tier (your own GPU) |
|---|---|---|
| Catalogue browsing, saved catalogue, filters | yes | yes |
| AR mirror (pose runs in the browser) | yes | yes |
| Accounts, looks, favourites | yes | yes |
| Diffusion try-on | no — it reports that weights are missing | yes |
| Live store scraping | needs `WITH_BROWSERS=1` | yes |

The web tier is honest about the gap rather than degrading silently: the Studio
shows a "diffusion weights are not installed" banner and `Generate try-on` stays
disabled, while `/api/status` reports `models_present: false`.

## Build the image

```bash
docker build -t form-tryon .
# Live store scraping needs a real Chromium inside the image (+~200 MB):
docker build --build-arg WITH_BROWSERS=1 -t form-tryon .
```

Run it locally exactly as a host would:

```bash
docker run --rm -p 8000:8000 \
  -e EDGEAI_TOKEN="$(python -c 'import secrets;print(secrets.token_urlsafe(24))')" \
  -e EDGEAI_ALLOW_SIGNUP=1 \
  -v form-data:/data \
  form-tryon
```

`/data` holds the saved catalogue (`products.db`, `images/`), the accounts file
(`users.db`) and uploads. Mount a volume or every redeploy starts empty.

## Environment

| Variable | Default | Meaning |
|---|---|---|
| `EDGEAI_TOKEN` | generated per process | Operator credential. **Set this** on a host: a generated one changes on every restart. |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | unset | Enables Google sign-in. See `docs/AUTH.md`. |
| `EDGEAI_PUBLIC_URL` | derived from the request | Public origin, used to build the Google redirect URI. Set it when hosted. |
| `EDGEAI_ALLOW_SIGNUP` | `1` | `0` closes registration and leaves only the operator token. |
| `EDGEAI_LIMITS` | `render=40,prepare=80,mask=120,upload=240,search=30,credential=30` | Hourly budget per account. `off` disables the GPU limits (credential attempts stay bounded). |
| `EDGEAI_DATA` | `/data` in the image | Where catalogues, accounts and uploads live. |
| `EDGEAI_MODELS` | `models/` | Diffusion weights. Absent → the Studio says so and refuses to render. |
| `EDGEAI_MEMORY` | `staged` | `staged`, `sequential` or `resident`. |
| `EDGEAI_SCHEDULER` | `dpmpp` | `dpmpp`, `unipc` or `ddim`. |
| `PORT` | `8000` | Read by `main.py`, which is what most platforms inject. |

## Hosts that work

Any container host that gives you a persistent disk and lets you set
environment variables will do. In practice:

- **Hugging Face Spaces (Docker)** — free CPU tier, persistent `/data` is a paid
  feature, so accounts and saved looks reset when the Space restarts. Fine for a
  demo, not for real users.
- **Render / Railway / Fly.io** — free or near-free small instances; attach a
  volume to `/data` and set `EDGEAI_TOKEN`.
- **A spare laptop or desktop** — the original case. `python main.py` keeps the
  loopback default; `--host 0.0.0.0` with `--cert/--key` serves the LAN over
  HTTPS, which the phone camera needs.

There is no free GPU tier worth recommending. Diffusion needs a real NVIDIA card
with ~2 GB spare, which is why the Studio tier is a machine you already own.

## Before you point strangers at it

1. Set `EDGEAI_TOKEN` to a fresh random string and keep it out of the repo.
2. Decide on sign-up: leave `EDGEAI_ALLOW_SIGNUP=1` for a public demo, set it to
   `0` for a private box.
3. Terminate TLS at the host. The service sets `Cache-Control: no-store`,
   `Referrer-Policy: no-referrer` and `X-Content-Type-Options: nosniff`, and
   never puts a credential in a URL — but it expects HTTPS to be in front.
4. Give `/data` real backups if people will keep anything they care about.
5. Do not increase `EDGEAI_LIMITS` for renders unless you want one account to be
   able to occupy the GPU: the worker runs one job at a time by design.

## What is still not there

- No email verification, password reset by mail, or OAuth. An account is an email
  and a scrypt hash in a local SQLite file.
- No per-user disk quota beyond the asset count and size cap in `Storage`.
- No horizontal scaling: the worker, the camera and the rate limiter are all
  in-process state, which is correct for one box and wrong for many.