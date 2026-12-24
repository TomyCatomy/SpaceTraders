"""The web UI's static files: how HQ serves them, and what they may refer to."""
import re
from pathlib import Path

import pytest
from support.hq import running_hq

UI = Path(__file__).resolve().parent.parent / "hq" / "ui"


def sources(*suffixes: str) -> list[Path]:
    """The UI's own files with these suffixes (not the vendored ones)."""
    return [p for p in sorted(UI.rglob("*")) if p.suffix in suffixes and "vendor" not in p.parts]


async def test_index_redirect_and_types():
    async with running_hq() as hq:
        redirect = await hq.http.get("/")
        assert redirect.status_code in (302, 307) and redirect.headers["location"] == "/ui/"
        index = await hq.http.get("/ui/")
        assert index.status_code == 200 and '<div id="app">' in index.text
        assert index.headers["cache-control"] == "no-cache"
        for path, mime in (("js/app.js", "text/javascript"), ("vendor/preact-htm.js", "text/javascript"),
                           ("css/tokens.css", "text/css"), ("fonts/saira.woff2", "font/woff2"),
                           ("favicon.svg", "image/svg+xml")):
            response = await hq.http.get(f"/ui/{path}")
            assert response.status_code == 200, path
            assert response.headers["content-type"].startswith(mime), path
            assert response.headers["cache-control"] == "no-cache", path
        paths = (await hq.http.get("/openapi.json")).json()["paths"]
        assert "/" not in paths and not any(p.startswith("/ui") for p in paths)


_REFERENCES = {
    ".js": r"""(?:\bfrom\s+|\bimport\s*\(?\s*)['"](\.{1,2}/[^'"]+)['"]""",
    ".css": r"""(?:url\(\s*|@import\s+)['"]?(?!data:|#)([^'")\s]+)""",
    ".html": r"""(?:src|href)=["'](?!#|data:)([^"']+)["']""",
}


@pytest.mark.parametrize("suffix", _REFERENCES)
def test_every_reference_resolves(suffix):
    found = [(path, ref) for path in sources(suffix) for ref in re.findall(_REFERENCES[suffix], path.read_text())]
    assert found
    missing = [f"{path.relative_to(UI)}: {ref}" for path, ref in found if not (path.parent / ref).is_file()]
    assert not missing


def test_nothing_is_loaded_from_other_hosts():
    remote = re.compile(r"""(?:from\s+|import\s*\(?\s*|url\(\s*|@import\s+|src=|<link[^>]*href=|fetch\(\s*|"""
                        r"""EventSource\(\s*)['"`]?(?:https?:)?//""")
    assert not [str(p) for p in sources(".js", ".css", ".html") if remote.search(p.read_text())]


def test_files_stay_small():
    long = {str(p.relative_to(UI)): n for p in sources(".js", ".css")
            if (n := len(p.read_text().splitlines())) > 150}
    assert not long


def test_raw_colours_only_in_tokens():
    colour = re.compile(r"(?<![&\w/])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b|\b(?:rgba?|hsla?|oklch)\(")
    raw = {str(p.relative_to(UI)): colour.findall(p.read_text()) for p in sources(".js", ".css", ".html")
           if p.name != "tokens.css"}  # favicon.svg stands alone: it cannot read the tokens
    assert not {name: found for name, found in raw.items() if found}


def test_tour_targets_exist():
    named = set(re.findall(r"\b(?:target|fallback|needs):\s*'([\w-]+)'", (UI / "js/tour/steps.js").read_text()))
    marked = {name for p in sources(".js") for name in re.findall(r'data-tour="([\w-]+)"', p.read_text())}
    assert named and not named - marked


def test_tour_gives_no_orders():
    tour = sorted((UI / "js/tour").glob("*.js"))
    assert tour and not [p.name for p in tour if re.search(r"\bsend\(|api\.js", p.read_text())]


def test_no_two_files_differ_only_in_case():
    """On macOS and Windows such files are one file, so a checkout there would lose one of them."""
    names = [str(p.relative_to(UI)).lower() for p in UI.rglob("*")]
    assert sorted({n for n in names if names.count(n) > 1}) == []
