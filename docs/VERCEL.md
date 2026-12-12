# Deploying to Vercel

The app is a single FastAPI service that serves its own frontend, so Vercel needs
one function and one database. What it cannot do there is a GPU render, a camera
device or a headless storefront scan — those need a machine, and the app says so
instead of failing.

```
browser ──► Vercel function (FastAPI) ──► Postgres (Neon/Supabase/Vercel)
              │  serves edgeai/web/dist
              │  serves /models, /wasm (AR mirror)
              └─ API: catalogue, accounts, looks, favourites, uploads
```

## 1. A Postgres database

Any Postgres works, and the free tiers are enough:

- **Neon** — free project, copy the pooled connection string.
- **Supabase** — project → Settings → Database → connection string.
- **Vercel Postgres** — Storage → Create → Postgres.

You want the string that starts with `postgresql://` (a `postgres://` URL is
normalised for you). One database holds everything: catalogue, accounts,
sessions, looks, favourites and uploaded images.

## 2. Publish a catalogue

The hosted tier has no browser, so it cannot scan storefronts. Build the
catalogue on the machine that has the scraper, then publish it:

```powershell
# on your laptop, with the catalogue you already built
$env:DATABASE_URL = "postgresql://…"
.\.venv\Scripts\python.exe scripts\publish_catalog.py --limit 400
```

That copies the product rows and re-encodes their validated photos into the
database (bounded to 1024 px, so a few hundred products stay well inside a free
tier). Re-running it is safe: products upsert on `source_url`.

Without this step the deployment works, but every search returns nothing — it
has nothing to read.

## 3. The Vercel project

```powershell
npm i -g vercel        # once
vercel login
vercel                 # link the project, deploy a preview
vercel --prod          # promote
```

Or import the repository in the Vercel dashboard. Either way:

- **Framework preset:** FastAPI. `pyproject.toml` already declares
  `[tool.vercel] entrypoint = "edgeai.vercel:app"`, and `vercel.json` builds the
  frontend and bundles `edgeai/web/**` with the function.
- **Root directory:** the repository root.
- **Build command:** `npm --prefix frontend ci && npm --prefix frontend run build`
  (already in `vercel.json`; the built bundle is also committed, so a skipped
  build still deploys something consistent).

### Environment variables

| Variable | Required | Value |
|---|---|---|
| `EDGEAI_TOKEN` | **yes** | The operator credential, at least 16 random characters. Without it the function answers 503 and names it. |
| `DATABASE_URL` | **yes** | The Postgres connection string from step 1. |
| `GOOGLE_CLIENT_ID` | for Google sign-in | From the OAuth client (see `docs/AUTH.md`). |
| `GOOGLE_CLIENT_SECRET` | for Google sign-in | The client secret. Never in `vercel.json`. |
| `EDGEAI_PUBLIC_URL` | for Google sign-in | `https://your-project.vercel.app`. The redirect URI is built from it, and it must match Google's exactly. |
| `EDGEAI_DATA` | no | `/tmp/edgeai` (set automatically). |
| `EDGEAI_ALLOW_SIGNUP` | no | `1` (default) or `0` to close registration. |
| `EDGEAI_LIMITS` | no | Per-account hourly budget, e.g. `render=40,search=30`. |
| `EDGEAI_LIVE_SEARCH` | no | `off` (default when a database is configured). |
| `EDGEAI_CAMERA` | no | `off` (default when a database is configured). |
| `EDGEAI_BLOB` | no | `postgres` (default when a database is configured). |

In Google Cloud, the authorised redirect URI for this deployment is exactly:

```
https://your-project.vercel.app/api/auth/google/callback
```

`EDGEAI_TOKEN` and `GOOGLE_CLIENT_SECRET` are secrets: set them in the dashboard,
never in `vercel.json`.

## 4. Google sign-in (optional, recommended)

Email and password works without this. To add Google, follow
[`docs/AUTH.md`](AUTH.md): create a Web OAuth client, add the redirect URI
`https://your-project.vercel.app/api/auth/google/callback`, and set
`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `EDGEAI_PUBLIC_URL`.

Nothing third-party is loaded on the page: the button is a link to
`/api/auth/google/start`, the flow is server-side, and the session token is handed
back through a single-use code, never in a URL.

## 5. What the hosted build can and cannot do

| | Hosted (Vercel) | Your machine |
|---|---|---|
| Browse the published catalogue, filters, facets | yes | yes |
| AR mirror (pose runs in the browser) | yes | yes |
| Accounts, looks, favourites, uploads | yes | yes |
| Live storefront scanning | no — no headless browser | yes |
| Diffusion try-on | no — no GPU | yes |
| Camera / phone rig | no — no device | yes |

The UI reads `/api/status` and turns those off rather than offering a button that
fails: the live-search checkbox is disabled with a one-line explanation, and the
Studio keeps its "diffusion weights are not installed" banner. `/api/status`
reports the same thing programmatically under `deployment`.

The AR mirror is the part that fully works on Vercel: MediaPipe runs in a Web
Worker in the browser, and the model and wasm are served from the same origin, so
there is no third-party request and no GPU server involved.

## 6. Troubleshooting

- **503 with `reason`** — the function is up but misconfigured. The message names
  the missing variable.
- **Every search is empty** — the database has no catalogue. Run step 2.
- **`ModuleNotFoundError: psycopg`** — `requirements.txt` was not installed;
  check the build log for the pip step.
- **Assets 404 after a redeploy** — uploads live in Postgres, so this means the
  key belongs to a different account or the session was cleared. They are not
  lost on redeploy.
- **Function size** — the bundle carries the frontend, the pose model (6 MB) and
  the MediaPipe wasm. If it grows past the limit, exclude `frontend/` from
  `includeFiles`; only `edgeai/web/**` is needed at runtime.

## What is still not solved

- **One instance, one worker.** The rate limiter, the job queue and the camera
  ownership are in-process state. Fine for one box, wrong for many; Vercel will
  run several instances at once, so the render budget is enforced per instance.
- **No migration runner.** Postgres starts at the current schema and
  `CREATE TABLE IF NOT EXISTS` keeps it there. A column added later needs a real
  migration before it ships.
- **No background jobs.** A render that outlives the function's `maxDuration`
  cannot be resumed. That is why diffusion is not offered here.