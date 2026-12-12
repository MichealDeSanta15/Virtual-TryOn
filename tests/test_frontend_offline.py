"""The built frontend must not depend on any third-party host at runtime.

This is a product promise, not a nicety: the AR mirror is advertised as working
on a trusted LAN with no internet. A stray `fonts.googleapis.com` link or a CDN
import in the bundle would break that on every load, and it is invisible to a
TypeScript build.

The check reads the *built* output, so it catches what actually ships rather
than what the source intends.

Two kinds of URL are treated differently:

* a **load** (`src=`, `href=`, `import()`, `fetch()`, CSS `url()`) is a real
  dependency and must be local;
* a **mention** inside a string, comment or error message is not fetched, so a
  library's doc link (React's error decoder) is not a violation.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "edgeai" / "web" / "dist"

# Contexts that cause the browser to actually request a URL.
LOAD_PATTERNS = [
    re.compile(r"""\bsrc\s*=\s*["'](https?://[^"']+)"""),
    re.compile(r"""\bhref\s*=\s*["'](https?://[^"']+)"""),
    re.compile(r"""\bimport\s*\(\s*["'](https?://[^"']+)"""),
    re.compile(r"""\bfetch\s*\(\s*["'](https?://[^"']+)"""),
    re.compile(r"""url\(\s*["']?(https?://[^)"']+)"""),
    re.compile(r"""@import\s+(?:url\()?["']?(https?://[^)"']+)"""),
]


def built_files():
    if not DIST.is_dir():
        pytest.skip("frontend not built (edgeai/web/dist missing)")
    return [p for p in DIST.rglob("*") if p.is_file()]


def test_no_third_party_loads_in_built_assets():
    offenders = []
    for path in built_files():
        if path.suffix not in {".html", ".css", ".js"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in LOAD_PATTERNS:
            for url in pattern.findall(text):
                if url.startswith(("http://127.0.0.1", "http://localhost")):
                    continue
                offenders.append((path.relative_to(DIST).as_posix(), url[:70]))
    assert not offenders, f"third-party runtime loads: {offenders[:10]}"


# Hosts a bundle may mention without fetching. Keep this list short and
# justified; a new entry is a decision, not a convenience.
MENTIONABLE = {
    "www.w3.org",       # SVG/XML namespace identifiers inside inline data URIs
    "reactjs.org",      # React error-decoder link inside a thrown message
    "schema.org",       # structured-data vocabulary
}


def test_no_unexpected_third_party_hosts_are_mentioned():
    pattern = re.compile(r"https?://([A-Za-z0-9.\-]+)")
    unexpected = set()
    for path in built_files():
        if path.suffix not in {".html", ".css", ".js"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for host in pattern.findall(text):
            if host in MENTIONABLE or host.startswith(("127.0.0.1", "localhost")):
                continue
            unexpected.add(host)
    assert not unexpected, f"review these hosts and document why they are safe: {sorted(unexpected)}"


def test_fonts_are_served_locally():
    css = DIST / "fonts" / "fonts.css"
    assert css.is_file(), "self-hosted fonts.css missing from the build"

    text = css.read_text(encoding="utf-8")
    urls = re.findall(r"url\('([^']+)'\)", text)
    assert urls, "fonts.css declares no sources"
    assert all(u.startswith("/fonts/") for u in urls), urls

    # Every declared file must exist in the build, or the page flashes unstyled.
    for url in urls:
        target = DIST / url.lstrip("/")
        assert target.is_file(), f"{url} declared but not built"
        assert target.stat().st_size > 1000, f"{url} looks truncated"


def test_index_html_has_no_cdn_links():
    index = DIST / "index.html"
    assert index.is_file()
    html = index.read_text(encoding="utf-8")
    assert "fonts.googleapis.com" not in html
    assert "fonts.gstatic.com" not in html
    assert "/fonts/fonts.css" in html, "index.html must reference the local stylesheet"


def test_pose_assets_are_vendored():
    model = ROOT / "edgeai" / "web" / "models" / "pose_landmarker_lite.task"
    wasm_dir = ROOT / "edgeai" / "web" / "wasm"
    assert model.is_file() and model.stat().st_size > 1_000_000, \
        "pose model must be vendored (the mirror cannot fetch it from a CDN)"
    assert any(wasm_dir.glob("*.wasm")), "MediaPipe wasm runtime missing"
    assert any(wasm_dir.glob("*.js")), "MediaPipe js glue missing"
