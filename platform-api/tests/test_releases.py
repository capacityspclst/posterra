"""Release history: the CHANGELOG parser, version consistency, and GET /api/releases."""

import json
import re
import tomllib
from pathlib import Path

import httpx
import jwt
import pytest

from posterra_platform import __version__, db, releases
from posterra_platform.config import Settings, get_settings
from posterra_platform.main import create_app

ROOT = Path(__file__).resolve().parents[2]

SAMPLE = """# Changelog

Intro text that is not a release.

## Unreleased

## 1.2.0 - 2027-01-15 · Faster models

One line summary
that wraps.

### Added

- **Thing** one. (#12)
- Thing two that wraps
  onto a second line. (#13)

### Fixed

- A bug. (#14)

## [1.1.0] - 2026-12-01

### Changed

- Something.
"""


def test_parse_sample():
    rels = releases.parse(SAMPLE)
    assert [r.version for r in rels] == ["Unreleased", "1.2.0", "1.1.0"]
    r = rels[1]
    assert (r.date, r.title, r.summary) == ("2027-01-15", "Faster models", "One line summary that wraps.")
    assert [s.name for s in r.sections] == ["Added", "Fixed"]
    assert r.sections[0].items == ["**Thing** one. (#12)", "Thing two that wraps onto a second line. (#13)"]
    assert rels[2].date == "2026-12-01" and rels[2].title == "" and rels[2].sections[0].items == ["Something."]
    # An empty Unreleased section isn't shown
    assert [r["version"] for r in releases.as_json(rels)] == ["1.2.0", "1.1.0"]


def test_changelog_is_valid_and_newest_first():
    rels = [r for r in releases.parse((ROOT / "CHANGELOG.md").read_text()) if r.version != releases.UNRELEASED]
    assert rels, "CHANGELOG.md has no releases"
    for r in rels:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", r.date), f"{r.version} has no date"
        assert r.sections and all(s.items for s in r.sections), f"{r.version} has an empty section"
    keys = [tuple(int(x) for x in r.version.split(".")) for r in rels]
    assert keys == sorted(keys, reverse=True), "releases must be newest first"
    assert len(set(keys)) == len(keys), "a version appears twice"


def test_versions_match_latest_release():
    """Bump every one of these together when cutting a release (docs/runbooks/releasing.md)."""
    latest = next(r.version for r in releases.parse((ROOT / "CHANGELOG.md").read_text()) if r.version != "Unreleased")
    chart = (ROOT / "deploy/helm/posterra/Chart.yaml").read_text()
    values = (ROOT / "deploy/helm/posterra/values.yaml").read_text()
    platform_tag = re.search(r"repository: \S*/platform-api\n\s+tag: \"([^\"]+)\"", values)
    found = {
        "posterra_platform.__version__": __version__,
        "platform-api/pyproject.toml": tomllib.loads((ROOT / "platform-api/pyproject.toml").read_text())["project"][
            "version"
        ],
        "portal/package.json": json.loads((ROOT / "portal/package.json").read_text())["version"],
        "Chart.yaml version": re.search(r"^version: (\S+)", chart, re.M)[1],
        "Chart.yaml appVersion": re.search(r'^appVersion: "([^"]+)"', chart, re.M)[1],
        "values.yaml platform.image.tag": platform_tag[1] if platform_tag else "",
    }
    assert found == dict.fromkeys(found, latest)


def test_console_offers_the_current_posterra_code():
    """The console's Coding tools page links this version's release; bump it with the extension."""
    page = (ROOT / "portal/src/pages/CodingTools.tsx").read_text()
    offered = re.search(r'POSTERRA_CODE_VERSION = "([^"]+)"', page)
    extension = json.loads((ROOT / "clients/vscode/package.json").read_text())["version"]
    assert offered and offered[1] == extension


@pytest.fixture
async def client(tmp_path):
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/api.db", auth_insecure_dev=True)
    db.init_engine(settings.database_url)
    await db.create_schema()
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://console") as c:
        yield c


async def test_releases_api(client):
    assert (await client.get("/api/releases")).status_code == 401
    tok = jwt.encode({"sub": "ann", "preferred_username": "ann", "roles": ["posterra-builder"]}, "x", algorithm="HS256")
    r = await client.get("/api/releases", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200
    body = r.json()
    assert body["current"] == __version__
    # Notes under Unreleased (shown first when there are any) don't change the current version.
    shipped = [r for r in body["releases"] if r["version"] != releases.UNRELEASED]
    assert shipped[0]["version"] == __version__
    assert {"version", "date", "title", "summary", "sections"} <= set(shipped[0])
