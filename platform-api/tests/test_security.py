"""Security hardening: cross-site writes, token algorithms and CSV exports."""

from __future__ import annotations

import httpx
import jwt
import pytest

from posterra_platform import auth, db
from posterra_platform.config import Settings, get_settings
from posterra_platform.deps import Adapters, set_adapters
from posterra_platform.ledger.export import _cell
from posterra_platform.main import create_app


@pytest.fixture
async def client(tmp_path):
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/api.db", auth_insecure_dev=True)
    db.init_engine(settings.database_url)
    await db.create_schema()
    set_adapters(Adapters(gateway=None, identity=None, kube=None, builder=None))  # type: ignore[arg-type]
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    token = jwt.encode({"sub": "ann", "preferred_username": "ann", "roles": ["posterra-platform-admin"]}, "x")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://console.posterra.example",
        headers={"X-Forwarded-Access-Token": token},
    ) as c:
        yield c


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
async def test_browser_writes_from_another_site_are_refused(client, site):
    r = await client.post("/api/agents/00000000-0000-0000-0000-000000000000/retire", headers={"Sec-Fetch-Site": site})
    assert r.status_code == 403
    assert "own pages" in r.json()["detail"]


@pytest.mark.parametrize("site", ["same-origin", "none", None])
async def test_same_origin_and_non_browser_writes_pass(client, site):
    headers = {"Sec-Fetch-Site": site} if site else {}
    r = await client.post("/api/agents/00000000-0000-0000-0000-000000000000/retire", headers=headers)
    assert r.status_code == 404  # reached the endpoint: there is no such agent


async def test_cross_site_reads_still_work(client):
    r = await client.get("/api/me", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 200


async def test_symmetric_tokens_are_refused(monkeypatch):
    settings = Settings(oidc_issuer="https://auth", oidc_jwks_url="https://auth/certs", auth_insecure_dev=False)

    async def jwks(_settings, force=False):
        return [{"kty": "oct", "kid": "k", "k": "c2VjcmV0", "alg": "HS256"}]

    monkeypatch.setattr(auth, "_jwks", jwks)
    token = jwt.encode({"sub": "x", "iss": "https://auth", "exp": 9999999999}, "secret", headers={"kid": "k"})
    with pytest.raises(ValueError, match="unsupported"):
        await auth.verify_token(token, settings)


def test_csv_cells_that_look_like_formulas_are_neutralised():
    assert _cell('=HYPERLINK("http://x","y")') == '\'=HYPERLINK("http://x","y")'
    assert _cell("+1") == "'+1" and _cell("@SUM(A1)") == "'@SUM(A1)" and _cell("-2") == "'-2"
    assert _cell("Acme") == "Acme" and _cell(-2.5) == -2.5 and _cell("") == ""


def test_default_studio_catalog_fetches_no_web_addresses():
    """Flows read text written by others, so nothing approved by default may
    fetch an address that text could choose. Admins approve these themselves,
    together with networkPolicy.studio.internet."""
    import json
    from pathlib import Path

    from posterra_platform.routers.studio import DEFAULT_CATALOG

    fetchers = {"URLComponent", "APIRequest", "WebSearch", "RSSReaderComponent", "SearchAPI", "Webhook"}
    assert not fetchers & set(DEFAULT_CATALOG["components"])
    flows = Path(__file__).resolve().parents[2] / "deploy/helm/posterra/flows"
    for template in DEFAULT_CATALOG["templates"]:
        flow = json.loads((flows / f"{template.replace('_', '-')}.json").read_text())
        types = {n["data"].get("type") for n in flow["data"]["nodes"] if "data" in n}
        assert not fetchers & types, template
        approved = set(DEFAULT_CATALOG["components"]) | {"note"}
        assert {t for t in types if not t.startswith("ext:posterra:")} <= approved, template
