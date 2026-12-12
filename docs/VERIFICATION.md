# Verification report

**Build session:** 15 October 2026 (user timezone Asia/Calcutta).
**Target:** Windows + RTX 5060 8 GB.
**Actual test environment:** Linux sandbox, Python 3.13.16, no NVIDIA GPU, no torch,
no downloaded model weights. Target installation instructions use Python 3.11.

## Executed checks

### Automated Python suite

Command: `python -m pytest -q`

**Result: 22 passed.** One dependency deprecation warning from the sandbox's
FastAPI/Starlette TestClient using httpx. It did not affect the test outcome.

Coverage:

- BGR/RGB conversion, input-shape contract, reversible letterbox geometry.
- No accidental center crop; mask validation and binary mask interpolation.
- Bit-exact outside-mask preservation, face/hand label protection in mask construction.
- Latest-frame copy isolation, stale frame behavior and frame sequence handling.
- Asset validation, invalid-file rejection, traversal rejection and cleanup.
- One-active/one-pending worker behavior, queue overflow, cancellation and recovery.
- API authorization, upload/mask/job/result contract, invalid request/category handling.
- Camera snapshot color/size contract and no-camera errors.
- **Actual aiortc WebRTC loopback:** synthetic sender negotiates with receiver over
  local UDP, sends video, and decoded BGR frames arrive with expected geometry/color.

API tests intentionally use a `TestOnlyEngine` double **only inside tests**. These
verify orchestration, not real image synthesis. Production has no mock backend.
Mask-class tests use synthetic label maps; they are not learned-parser accuracy tests.

### Browser checks

Headless Chromium / Playwright:

- Desktop 1440px layout loads without JavaScript errors.
- Pairing token accepted and status updates.
- Person/garment uploads work.
- Canvas mask painting works.
- Generate request is submitted; absent AI dependencies return a visible **FAILED**
  state and explicit setup error, not a placeholder result.
- Camera/photo tab switching and phone-publisher page load.
- Mobile 390px layout has no horizontal page overflow.

Synthetic colored test rectangles were used for upload tests. They were not diffusion
outputs and are not bundled as convincing-looking result images.
The included [studio screenshot](screenshots/studio.png) shows the actual empty UI.

### Static / service checks

- Python `compileall` on application, scripts, vendor wrapper and examples.
- JavaScript syntax check using `node --check edgeai/web/app.js`.
- `main.py` starts, serves `/health` and authenticated endpoints; local live preview
  binds to 0.0.0.0 with no preview host restriction.
- Upstream CatVTON source pinned to a real commit; model snapshot revisions and file
  names verified against Hugging Face model metadata.
- GPU/model diagnostics saved in `workspace-diagnostics.json` showing **not ready**.

## Not executed / not verified

- Windows setup script execution or the pinned GPU Python environment on Windows.
- RTX 5060 inference, BF16 CUDA kernels, CPU-offload behavior, OOM thresholds.
- Learned SegFormer parser inference or optional MediaPipe pose execution.
- Full model weight download, model initialization, upstream safety checker execution.
- Actual try-on quality on any real photograph or any clothing category.
- Physical Android/iOS WebRTC pairing, HTTPS CA trust, LAN firewall or camera drivers.
- Physical IP Webcam/DroidCam feed capture, reconnect under actual Wi-Fi loss.
- PyQt6 integration in Member 1's real application or Member 2's real catalog.
- Inference FPS, latency, end-to-end phone latency, energy use or VRAM on the target GPU.

**Consequently:** this package is implemented and CPU/integration-tested, not an
end-to-end GPU-validated finished product. No benchmark values are invented.

## Acceptance run on your laptop

1. Follow `SETUP_WINDOWS.md` and run doctor. Save `data/my-diagnostics.json`.
2. Run `scripts/tryon.py` with a consenting adult portrait and clean shirt product photo.
3. If auto mask is wrong, review/edit the mask in the studio and repeat.
4. Run three repetitions on identical inputs/seed to separate cold/warm timing.
5. Repeat for a lower-body garment and a dress with full-body photos.
6. Review original/reference/mask/raw/final images. Confirm folds/body alignment,
   seams, identity and garment details rather than only "it generated an image".
7. Test camera separately first, then capture→try-on. Keep the live feed responsive.
8. Integrate Member 1's worker signals and Member 2's local-image contract.

Use `docs/ACCEPTANCE_CHECKLIST.md` to record results. Share the diagnostic JSON and
complete traceback if model setup/inference fails; do not claim target performance
until this run has actually completed.


## Follow-up: VAE offload regression fix

After the initial build, CPU PyTorch and the pinned AI libraries were installed to
reproduce the reported meta-tensor failure using real Accelerate hooks and tiny
Diffusers models. The full suite now has **32 passing tests**. Repeated VAE
encode/decode and a tiny CatVTON denoising path are exercised with offload enabled.
These are random-weight CPU execution tests, not trained try-on quality or target
CUDA/VRAM tests. See `FIX_META_OFFLOAD.md` for exact changes and test details.
The original environment description and workspace diagnostic above describe the
initial build, before those CPU AI dependencies were installed.


## Follow-up: speed and dress controls

The cumulative update has **44 passing automated tests**. It adds repeated tiny-model
CPU execution in staged/resident modes in addition to sequential offload, placement
order checks, checkpoint-format selection and dress-mask geometry/protection tests.
Chromium checks for the new controls/status/mobile layout pass. An actual saved
tiny Diffusers .bin was loaded through the explicit format selector. These tests
are not target-GPU benchmarks or validation of learned dress fidelity. See
`SPEED_AND_DRESSES.md` for installation and the remaining acceptance work.


## Follow-up: Friend 2 catalog integration

**88 tests pass**, including the existing 44 tests and new budget, decimal price,
filter preservation, stable upsert IDs, cache TTL/LRU, threading, image validation,
robots/URL policy, import and API handoff checks. All three adapters parse offline
HTML fixtures in Chromium. A browser test used an isolated, explicitly synthetic
local catalog to exercise search -> thumbnail -> select -> actual garment asset ->
dress controls; no fixture is installed as a production fallback.

Live source observations and important limitations are recorded in
`docs/CATALOG_INTEGRATION.md` and `docs/catalog/workspace-*.json`. In particular,
initial Amazon image retrieval does not establish final metadata accuracy: a title
selector issue was found and fixed, but the final live validation received HTTP 503.
Myntra/Ajio policy/access checks stopped scraping. No new GPU synthesis or Windows
browser test was performed here. GitHub was read only; no remote writes.


## Follow-up: free live-first clothing sources

**118 tests pass** (one pre-existing Starlette/httpx warning). New regressions cover
strict feed prices/currency, availability and variant-colour/image mapping, category
priority for maxi/midi skirts, bounded discovery, partial failures, fresh-only result
isolation, repeated-query fetching, explicit saved mode, default source selection,
source-failure isolation, 429 cooldown, redirect rejection and DNS-pinned public sockets.

Real network probes returned decoded garment photos from No Nasties, Femmella, Nobero
and The Summer House. Shirts/trousers succeeded on all four; dresses had no matching
Nobero products within the bounded scan. CLI probes took 12.40–15.27 seconds in one
sequence with limit=3, not a Windows benchmark or availability guarantee.

The actual studio browser test used real live Femmella dresses (8 cards), waited for
all real authenticated thumbnails to load, selected a valid garment asset, verified
the existing dress controls, repeated the same live search with a newer observation
timestamp, and checked explicit saved-only labelling, mobile width and no JS errors.
No fixture was used as production catalog data. No final AI image was generated here.

See `LIVE_CATALOG.md` and `catalog/live-source-verification.json` for exact results,
initial failures/corrections and remaining limits. Final compileall and JS syntax
checks passed. Windows/GPU stack is preserved but not rerun in this environment.


## Follow-up: garment-only reference and dress mask preparation

**131 tests pass** (one existing dependency warning). Adds category-aware reference
segmentation, inner clothing-panel retention without filling skin/background holes,
manual selection/crop/colour contracts, alpha handling, opt-in proximal sleeve masks,
API review/category binding and missing-parser failure tests. No original model-photo
fallback is used by the studio on extraction failure.

The actual pinned clothes parser ran on CPU on the user's screenshot-cropped brown
dress. Its final extracted reference removes the visible wearer/background; about
44.04% of source pixels are retained (not an accuracy score). Browser upload and real
saved-catalog selection both exercised learned extraction, review gating and category
invalidation. Manual correction, actual CPU person masking and mobile layout checks
passed. Compileall and both JS syntax checks passed.

No new GPU diffusion/Windows execution or dress-fidelity test was performed. See
`GARMENT_AND_DRESS_FIX.md` and `garment-preparation-verification.json`. The source
reference/editor images used in testing are not included in the source archives.


## Follow-up: AR mirror, live catalog and end-to-end GPU verification

**163 tests pass.** This build ran the RTX 5060 Laptop GPU path for real, so several
items in "Not executed / not verified" above are now executed for this machine only —
they remain unverified on other hardware.

Executed:

- **Diffusion on hardware.** CatVTON draft (384×512, 20 steps) on a 600×853 portrait:
  19.7 s diffusion, 26.1 s total, 1.81 GB peak allocated in `staged` mode. Output
  inspected visually: the selected garment is rendered on the subject with the
  background, face, hands and trousers preserved. Balanced and quality presets were not
  run to completion.
- **Garment extraction.** The CPU clothes parser produced a clean garment-only cutout
  (32.15% of source pixels retained) with a review warning, and category binding was
  enforced by the API on submission.
- **AR mirror in a real browser.** MediaPipe pose, 33 landmarks per frame, in a Web
  Worker. Zero third-party requests (model and WASM served by the service). The garment
  is cut out of its product photo, warped to the shoulder/hip quad and shaded, and the
  composited canvas was checked visually.
- **Mirror performance.** Pose inference on the main thread pinned the mirror to **5 fps**
  with the same WebGL path; blocking the pose assets restored **61 fps**; the app's own
  animation-frame callback measured **p50 6.1 ms / max 13.5 ms**, so the drawing was
  never the bottleneck. After moving detection into a worker, frame callbacks were
  **p50 4.7 ms / max 13.8 ms** and the render ran at display rate.

Defects found and fixed during this verification:

- **Every rejected render was shipped as a success.** The upstream safety checker
  replaced a flagged image with an `NSFW.jpg` placeholder and returned normally, so the
  studio displayed "Try-on complete" above that card. A benign shirt try-on reproduced
  it: the raw latent decode cleared the decision boundary by **+0.0039**, while the
  composited image scored **−0.0137**. bfloat16 versus float32 changed nothing, so it
  was not a precision bug. Moderation now scores the composited image in the engine and
  raises; the job fails with a message that names the safety filter.
- **Garments rendered as white cards.** Catalog photos are shot on white, so drawing one
  onto the body quad produced a white rectangle. Fixed with a border flood-fill matte
  plus content crop.

Still not verified:

- Email verification, password reset by mail, OAuth, or any hosted identity provider.
  Accounts are a local email + password store; sessions are bearer tokens in
  `sessionStorage`.
- Browsers other than Chromium, physical phones, HTTPS certificate trust.
- Diffusion quality on lower-body garments and dresses, and the balanced/quality presets.
- Timing on any GPU other than this laptop RTX 5060, and thermal throttling over long runs.

## Follow-up: faster solver, scroll runway, render progress and accounts

**184 tests pass** (up from 163). The engine numbers below were measured on the same
RTX 5060 Laptop GPU, `staged` offload and `channels_last` on.

- **Solver.** DDIM replaced with DPM-Solver++ 2M Karras and the preset step counts
  retuned to match. Balanced 15.71 s → **11.41 s**, dress 20.27 s → **13.24 s**,
  quality 65.69 s → **36.49 s**, draft 4.71 s → **4.21 s**. A side-by-side of
  `ddim-balanced` and `dpmpp-balanced` at the same seed and resolution showed no
  visible quality loss; both reproduced the garment's printed graphic correctly. The
  switch is safe here because this diffusers build keeps `init_noise_sigma == 1.0` and
  leaves `scale_model_input` a no-op for both solvers, so latent preparation is
  unchanged. `EDGEAI_SCHEDULER` selects `dpmpp` (default), `unipc` or `ddim`.
- **Live render progress.** The denoising loop reports every step through
  `pipeline.step_callback` → `engine.step_callback` → the worker's `partial`
  snapshot. Observed in a real browser render: `3/18 → 6/18 → 11/18 → 16/18 → 18/18`,
  then `Compositing`, then the result. The Studio draws those numbers; it is not a
  timer.
- **Scroll runway.** The Discover page opens on a pinned 300vh section that swaps
  garments as you scroll. Cutouts are made in the browser from the same matte the AR
  mirror uses, so nothing new is fetched to lay out the page. Verified at 1440×1000 and
  390×844 with 0 px horizontal overflow and no page errors.
- **Accounts.** `scrypt` password hashes and SHA-256 session digests in a local SQLite
  file; per-account asset directories, looks, favourites, job records and hourly
  budgets. Verified by test: a second account gets 404 for another's asset key and
  another's job id (not 403 — the job must not be confirmed to exist), and
  `/api/session` clears only the caller's files. Verified in the browser: register →
  chip shows the account and its remaining renders → reload keeps the session → sign
  out returns to the sign-in form.

## Follow-up: portrait camera orientation

Added 16 passing camera-orientation tests and an actual browser/API check with a
synthetic sideways test frame (768×512). Preview and saved capture/editor both became
512×768 portrait without CSS rotation, stretching or cropping. Source-mode reset,
remembered preference, mobile width and no JS errors were verified. The synthetic
camera fixture is not a production source and is excluded from source archives.

At the time, the Linux sandbox result was **137 passed, 2 skipped, 1 warning**. Torch
was not installed in that sandbox instance: the offload-runtime module and one
staged-placement test were skipped. Earlier GPU/memory checks are historical, not rerun
there. No physical phone/Windows camera or GPU inference test was performed in that run.
Compilation and both JavaScript syntax checks passed. See `CAMERA_ORIENTATION.md`
and `camera-orientation-verification.json` for details and physical-rotation limits.

## Follow-up: Postgres, the hosted tier and Vercel

**209 passed, 8 skipped** on SQLite (the 8 are the Postgres suite, which needs
`TEST_DATABASE_URL`). With a real Postgres the same suite is **217 passed**: CI runs a
`postgres:16` service container and fails if those tests skip, so a skip can never be
mistaken for a pass.

Verified against **PostgreSQL 16.2** on this machine, not only reviewed:

- **One SQL, two engines.** `edgeai/db.py` reproduces the sqlite3 surface on psycopg:
  `?` and `:name` placeholders, `row["column"]` *and* `row[0]`, `executescript`. The
  catalogue's search, filters, facets, sorting, cache, looks and favourites were executed
  unchanged on Postgres — including the upsert, which returns `RETURNING id` on both.
  Three dialect bugs were found and fixed by running it: `now()::text` being read as a
  named parameter, `hit_count` being ambiguous inside `ON CONFLICT DO UPDATE`, and a
  failed statement poisoning the rest of that thread's transaction.
- **Publishing.** `scripts/publish_catalog.py` copied 120 real products from the laptop's
  catalogue into Postgres (rows + re-encoded photos), and the hosted app then served
  those searches, thumbnails, and garment selections from the database alone.
- **Uploads without a disk.** The browser journey below uploaded nothing to a filesystem:
  `PostgresStorage` held the bytes, `/api/session` cleared only the caller's rows, and
  another account's key was a 404.
- **Hosted capability gate.** With a Postgres URL and no weights, `/api/status` reports
  `deployment: {camera: false, diffusion: false, live_search: false, database: postgres,
  blob: postgres}`; `/api/jobs` and `/api/camera/open` answer **503** with a reason, and a
  live search request is downgraded to the saved catalogue rather than attempted.
- **Hosted UI, in Chromium.** Account sign-up, the disabled live-scan checkbox with its
  explanation, a search returning 7 garments with **7/7 images loaded from the database**,
  the Studio's weights banner with `Generate` disabled, and 0 px mobile overflow. No page
  errors.

## Follow-up: local mode pinned, after the hosted work

The hosted path added a Postgres backend and a capability gate. This is the other
half of that switch: proof, and a guard, that a laptop is still a laptop.

Verified on this machine, on the current code:

- `/api/status` → `deployment: {hosted: false, database: sqlite, blob: disk,
  diffusion: true, live_search: true, camera: true}`.
- **A real GPU render.** The full browser journey (saved catalogue → garment →
  person upload → garment extraction → auto mask → generate) against the real
  CatVTON engine: a 600×853 output and the "Try-on complete" toast. Rendered twice,
  before and after the storage change below.
- **A real storefront scan.** `mode: live`, `used_live: true`, 6 products fetched
  from No Nasties. Not downgraded to the saved catalogue.
- `scripts/doctor.py` → `cuda_kernel_ok: true`, `ready_for_gpu_trial: true`,
  torch 2.7.1+cu128.

Two parity fixes came out of checking:

- `Storage.image()` now applies exactly what `load_rgb()` did — EXIF orientation,
  transparency flattened onto white — so moving the asset bytes between a directory
  and a database cannot change a pixel that reaches the model. `tests/test_local_mode.py`
  asserts the two are identical pixel for pixel.
- `scripts/doctor.py` reports the OpenCV distribution that is actually installed
  (the desktop build or the headless one the server uses) instead of claiming
  "NOT INSTALLED" for whichever is missing.

`tests/test_local_mode.py` (6 tests, no GPU needed) pins the decision rather than the
hardware: no `DATABASE_URL` means sqlite, disk blobs, every capability available, a
render accepted rather than refused, `scrape_if_empty` passed through untouched, and
the operator's assets still in `data/assets`.

**238 passed, 8 skipped** on SQLite; **246 passed** with PostgreSQL 16.2.

Still not verified: a physical camera device. The capability is reported and the
routes answer, but no camera was opened during this run.

## Follow-up: Google sign-in

**240 tests pass against PostgreSQL 16.2**, 232 + 8 skipped without it (23 of them new
in `tests/test_oauth.py`).

- **Server-side authorization code + PKCE.** No JavaScript SDK and no third-party
  script: the button is a link to `/api/auth/google/start`, which sets an `HttpOnly`
  state+verifier cookie scoped to `/api/auth/google` and redirects. A callback that does
  not return the same state is refused.
- **The session token never enters a URL.** The callback mints a 60-second, single-use
  code, stored only as a SHA-256 digest; the app POSTs it for the token and strips it
  from the address bar with `history.replaceState`.
- **Identity comes from Google, not the browser.** The code is exchanged server-to-server
  with our client secret, and the profile is read from the userinfo endpoint with the
  access token that exchange returned — so no JWT/RSA verification and no new
  dependency.
- **Linking rules.** A verified Google address links to an existing password account on
  first use (both methods then work); an unverified one is refused, because otherwise it
  would let someone claim an address they do not control. Closed sign-up still signs in
  members but refuses to create accounts.
- **A Google-only account cannot be entered with a password**, and answers with the same
  generic message as a wrong password so the endpoint does not confirm which addresses
  exist.
- **In a browser**, with a dummy client id: the dialog renders the button, clicking it
  produces a real redirect to `accounts.google.com` carrying the client id, the S256
  challenge, the state and the exact `redirect_uri`, and no OAuth cookie is readable from
  JavaScript.

Still not verified:

- **A real consent screen and a real Google token.** That needs a browser and your own
  client credentials; the tests stub the two HTTP calls to Google and assert everything
  on this side of them.
- **Vercel itself.** The deployment is configured (`vercel.json`,
  `[tool.vercel] entrypoint`, `api/index.py`, `docs/VERCEL.md`) and the same ASGI app was
  run under uvicorn exactly as the function would, but no deploy was made from this
  machine: that needs the account that owns the project.
- **The Docker image** is built and booted in CI, not on this laptop (no Docker here).
- No account deletion, and no way to unlink Google from the UI.
