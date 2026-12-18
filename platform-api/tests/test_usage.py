"""AI usage outside Posterra: provider pulls, OpenTelemetry pushes, CSV imports,
and the comparison with Posterra's own gateway record."""

import gzip
import json
import os
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

from posterra_platform import config, db
from posterra_platform.usage import csv_import, otlp, pull

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "u1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}
BUILDER = {
    "Authorization": "Bearer "
    + jwt.encode({"sub": "u2", "preferred_username": "bo", "realm_access": {"roles": ["posterra-builder"]}}, "x")
}
TODAY = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
D0, D1 = TODAY.strftime("%Y-%m-%d"), (TODAY - timedelta(days=1)).strftime("%Y-%m-%d")


class FakeProviders:
    """OpenAI's and Anthropic's organisation usage and cost reports."""

    def __init__(self):
        self.calls: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        p, q = req.url.path, req.url.params
        if req.url.host == "api.openai.com":
            if req.headers.get("authorization") != "Bearer sk-admin-openai":
                return httpx.Response(401, json={"error": {"message": "bad key"}})
            t0, t1 = int(TODAY.timestamp()) - 86400, int(TODAY.timestamp())
            if p == "/v1/organization/usage/completions":
                assert q.get_list("group_by") == ["model", "api_key_id"] and q["bucket_width"] == "1d"
                if q.get("page") != "p2":  # two pages
                    result = {
                        "model": "gpt-5",
                        "api_key_id": "key_marketing",
                        "input_tokens": 1000,
                        "output_tokens": 500,
                        "num_model_requests": 10,
                    }
                    data = [{"start_time": t0, "results": [result]}]
                    return httpx.Response(200, json={"data": data, "has_more": True, "next_page": "p2"})
                result = {
                    "model": "gpt-5",
                    "api_key_id": "key_marketing",
                    "input_tokens": 2000,
                    "output_tokens": 0,
                    "num_model_requests": 5,
                }
                data = [{"start_time": t1, "results": [result]}]
                return httpx.Response(200, json={"data": data, "has_more": False, "next_page": None})
            if p == "/v1/organization/costs":
                data = [
                    {
                        "start_time": t0,
                        "results": [{"amount": {"value": 1.5, "currency": "usd"}, "line_item": "gpt-5, input"}],
                    },
                    {
                        "start_time": t1,
                        "results": [{"amount": {"value": 0.5, "currency": "usd"}, "line_item": "gpt-5, input"}],
                    },
                ]
                return httpx.Response(200, json={"data": data, "has_more": False, "next_page": None})
        if req.url.host == "api.anthropic.com":
            assert req.headers.get("x-api-key") == "sk-ant-admin"
            if p == "/v1/organizations/usage_report/messages":
                assert q.get_list("group_by[]") == ["model", "api_key_id"]
                result = {
                    "model": "claude-opus-5-5",
                    "api_key_id": "apikey_posterra",
                    "uncached_input_tokens": 100,
                    "cache_read_input_tokens": 50,
                    "cache_creation": {"ephemeral_1h_input_tokens": 10, "ephemeral_5m_input_tokens": 5},
                    "output_tokens": 35,
                }
                data = [{"starting_at": f"{D0}T00:00:00Z", "ending_at": f"{D0}T23:59:59Z", "results": [result]}]
                return httpx.Response(200, json={"data": data, "has_more": False})
            if p == "/v1/organizations/cost_report":
                result = {"amount": "300.0", "currency": "USD", "description": "Claude Opus 5.5 Usage - Input Tokens"}
                data = [{"starting_at": f"{D0}T00:00:00Z", "results": [result]}]
                return httpx.Response(200, json={"data": data, "has_more": False})
        return httpx.Response(404)


@pytest.fixture
async def api(tmp_path):
    os.environ.update(
        POSTERRA_AUTH_INSECURE_DEV="true",
        POSTERRA_ENCRYPTION_KEY="k",
        POSTERRA_CONSOLE_PUBLIC_URL="https://console.acme",
    )
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/u.db")
    await db.create_schema()
    fake = FakeProviders()
    pull.set_transport(httpx.MockTransport(fake))
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        client.fake = fake
        yield client
    pull.set_transport(None)
    os.environ.pop("POSTERRA_CONSOLE_PUBLIC_URL", None)
    config.get_settings.cache_clear()


async def posterra_calls(provider: str, cost: float, tokens: int, n: int = 1, at: datetime = TODAY):
    async with db.sessions()() as s:
        for i in range(n):
            s.add(
                db.PromptRecord(
                    record_id=f"{provider}-{i}-{cost}",
                    received_at=at,
                    provider=provider,
                    model="m",
                    prompt_tokens=tokens,
                    completion_tokens=0,
                    cost=cost,
                )
            )
        await s.commit()


def span(model: str, provider: str, inp: int, out: int, user: str = "", ts: datetime | None = None, cost=None):
    attrs = [
        {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
        {"key": "gen_ai.provider.name", "value": {"stringValue": provider}},
        {"key": "gen_ai.request.model", "value": {"stringValue": model}},
        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": str(inp)}},
        {"key": "gen_ai.usage.output_tokens", "value": {"intValue": str(out)}},
        {"key": "gen_ai.prompt", "value": {"stringValue": "secret prompt text"}},
    ]
    if user:
        attrs.append({"key": "enduser.id", "value": {"stringValue": user}})
    if cost is not None:
        attrs.append({"key": "gen_ai.usage.cost", "value": {"doubleValue": cost}})
    t = int((ts or datetime.now(UTC)).timestamp() * 1e9)
    return {
        "traceId": "ab" * 16,
        "spanId": "cd" * 8,
        "name": f"chat {model}",
        "startTimeUnixNano": str(t),
        "attributes": attrs,
    }


def export(*spans, service="kong-ai-gateway"):
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
                "scopeSpans": [{"spans": list(spans) + [{"name": "GET /health", "attributes": []}]}],
            }
        ]
    }


# ------------------------------------------------------------------ parsers
def test_otlp_rows_and_protobuf():
    rows, n = otlp.rows(export(span("gpt-5", "openai", 10, 5, "dana"), span("gpt-5", "openai", 1, 1, "dana")))
    assert n == 2 and len(rows) == 1
    assert rows[0] | {} == {
        **rows[0],
        "provider": "openai",
        "model": "gpt-5",
        "principal": "dana",
        "requests": 2,
        "input_tokens": 11,
        "output_tokens": 6,
        "cost_known": False,
    }
    # older convention names, and the service name when there's no user
    legacy = export(
        {
            "startTimeUnixNano": "0",
            "attributes": [
                {"key": "gen_ai.system", "value": {"stringValue": "az.ai.openai"}},
                {"key": "gen_ai.response.model", "value": {"stringValue": "gpt-4o"}},
                {"key": "gen_ai.usage.prompt_tokens", "value": {"intValue": "7"}},
            ],
        }
    )
    [row], _ = otlp.rows(legacy)
    assert row["provider"] == "az.ai.openai" and row["principal"] == "kong-ai-gateway" and row["input_tokens"] == 7

    from google.protobuf import json_format
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2

    msg = json_format.ParseDict(
        export(span("claude-x", "anthropic", 3, 4)), trace_service_pb2.ExportTraceServiceRequest()
    )
    decoded = otlp.decode(msg.SerializeToString(), "application/x-protobuf")
    [row], n = otlp.rows(decoded)
    assert n == 1 and row["model"] == "claude-x" and row["output_tokens"] == 4
    with pytest.raises(otlp.OtlpError):
        otlp.decode(b"\xff\xff", "application/x-protobuf")


def test_csv_import_formats():
    text = (
        "date;provider;model;team;input_tokens;output_tokens;cost\n"
        f"{D1};azure;gpt-4o;sales;100;50;$1.25\n"
        f"{D1}T10:00:00Z;azure;gpt-4o;sales;10;5;0.25\n"
    )
    [row], n = csv_import.parse(text)
    assert n == 2 and row["day"] == D1 and row["principal"] == "sales" and row["cost_usd"] == 1.5
    assert row["input_tokens"] == 110 and row["requests"] == 2 and row["cost_known"]
    with pytest.raises(csv_import.ImportError_, match="date column"):
        csv_import.parse("model,cost\nx,1\n")


# ------------------------------------------------------------------ end to end
async def test_pull_openai_and_anthropic_and_overlap_with_posterra(api):
    r = await api.post("/api/usage/sources", json={"kind": "openai", "name": "OpenAI org"}, headers=ADMIN)
    assert r.status_code == 400  # needs the admin key
    r = await api.post(
        "/api/usage/sources",
        json={"kind": "openai", "name": "OpenAI org", "admin_key": "sk-admin-openai"},
        headers=ADMIN,
    )
    assert r.status_code == 201, r.text
    oa = r.json()
    assert oa["secret_set"] and "sk-admin-openai" not in r.text
    r = await api.post(f"/api/usage/sources/{oa['id']}/sync", json={"days": 7}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["last_outcome"] == "ok"
    # resync doesn't double count
    await api.post(f"/api/usage/sources/{oa['id']}/sync", json={"days": 7}, headers=ADMIN)

    an = (
        await api.post(
            "/api/usage/sources",
            json={"kind": "anthropic", "name": "Anthropic org", "admin_key": "sk-ant-admin", "includes_posterra": True},
            headers=ADMIN,
        )
    ).json()
    assert (await api.post(f"/api/usage/sources/{an['id']}/sync", json={}, headers=ADMIN)).status_code == 200

    # Posterra's gateway: $1 and 100 tokens through Anthropic (also billed in that org), $0.50 through OpenAI's
    # Posterra key (a different org, so not deducted)
    await posterra_calls("anthropic", 0.5, 50, n=2)
    await posterra_calls("openai", 0.5, 100)

    data = (await api.get("/api/usage?days=7", headers=ADMIN)).json()
    t = data["totals"]
    # outside: OpenAI $2.00 + Anthropic $3.00 - $1.00 Posterra's own = $4.00
    assert t["posterra"] == {"requests": 3, "tokens": 200, "cost_usd": 1.5}
    assert t["outside"]["cost_usd"] == 4.0
    assert t["outside"]["tokens"] == 3500 + 200 - 100
    assert t["share_through_posterra"]["by_cost"] == round(1.5 / 5.5, 4)
    src = {s["id"]: s for s in data["by_source"]}
    assert src[oa["id"]]["tokens"] == 3500 and src[oa["id"]]["requests"] == 15
    assert src[an["id"]]["posterra_removed"] == {"tokens": 100, "cost_usd": 1.0}
    assert data["overlap_providers"] == ["anthropic"]
    prov = {p["provider"]: p for p in data["by_provider"]}
    assert prov["anthropic"]["outside_cost_usd"] == 2.0 and prov["openai"]["posterra_cost_usd"] == 0.5
    assert data["top_principals"][0]["principal"] in ("key_marketing", "apikey_posterra")
    assert {d["day"] for d in data["daily"]} >= {D0, D1}

    # a wrong key is reported, not hidden
    await api.patch(f"/api/usage/sources/{oa['id']}", json={"admin_key": "sk-wrong"}, headers=ADMIN)
    r = await api.post(f"/api/usage/sources/{oa['id']}/sync", json={}, headers=ADMIN)
    assert r.status_code == 502 and "admin key" in r.json()["detail"]
    src = next(s for s in (await api.get("/api/usage", headers=ADMIN)).json()["sources"] if s["id"] == oa["id"])
    assert src["last_outcome"] == "failed"


async def test_otlp_ingest_with_token(api):
    r = await api.post(
        "/api/usage/sources", json={"kind": "otlp", "name": "Kong AI Gateway", "provider": "openai"}, headers=ADMIN
    )
    src = r.json()
    token = src["ingest_token"]
    assert src["ingest_url"] == "https://console.acme/ingest/usage/kong-ai-gateway" and token.startswith(
        "posterra_ingest_"
    )
    assert token not in (await api.get("/api/usage", headers=ADMIN)).text
    url = f"/ingest/usage/{src['id']}/v1/traces"

    body = json.dumps(export(span("gpt-5", "openai", 100, 20, "dana", cost=0.02))).encode()
    assert (await api.post(url, content=body, headers={"Content-Type": "application/json"})).status_code == 401
    bad = {"Authorization": "Bearer posterra_ingest_nope", "Content-Type": "application/json"}
    assert (await api.post(url, content=body, headers=bad)).status_code == 401
    good = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    assert (await api.post(url, content=body, headers=good)).status_code == 200
    # gzipped protobuf, as most OTLP exporters send it
    from google.protobuf import json_format
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2

    pb = json_format.ParseDict(
        export(span("gpt-5", "openai", 100, 20, "dana")), trace_service_pb2.ExportTraceServiceRequest()
    )
    r = await api.post(
        url,
        content=gzip.compress(pb.SerializeToString()),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/x-protobuf",
            "Content-Encoding": "gzip",
        },
    )
    assert r.status_code == 200, r.text

    data = (await api.get("/api/usage", headers=ADMIN)).json()
    [kong] = data["by_source"]
    assert kong["requests"] == 2 and kong["tokens"] == 240 and kong["cost_usd"] == 0.02
    assert data["top_principals"][0]["principal"] == "dana"
    assert "secret prompt text" not in json.dumps(data)  # only counts are kept

    # rotate: the old token stops working
    new = (await api.post(f"/api/usage/sources/{src['id']}/token", headers=ADMIN)).json()["ingest_token"]
    assert (await api.post(url, content=body, headers=good)).status_code == 401
    good["Authorization"] = f"Bearer {new}"
    assert (await api.post(url, content=body, headers=good)).status_code == 200
    # switched off
    await api.patch(f"/api/usage/sources/{src['id']}", json={"enabled": False}, headers=ADMIN)
    assert (await api.post(url, content=body, headers=good)).status_code == 403


async def test_csv_source_delete_and_admin_only(api):
    assert (await api.get("/api/usage", headers=BUILDER)).status_code == 403
    src = (
        await api.post("/api/usage/sources", json={"kind": "csv", "name": "Azure APIM export"}, headers=ADMIN)
    ).json()
    content = f"date,model,application,input_tokens,output_tokens,cost_usd\n{D0},gpt-4o,hr-bot,1000,200,0.40\n"
    r = await api.post(f"/api/usage/sources/{src['id']}/import", json={"content": content}, headers=ADMIN)
    assert r.status_code == 200 and "1 lines" in r.json()["last_message"]
    data = (await api.get("/api/usage", headers=ADMIN)).json()
    assert data["totals"]["outside"]["cost_usd"] == 0.4 and data["totals"]["share_through_posterra"]["by_cost"] == 0.0
    r = await api.post(f"/api/usage/sources/{src['id']}/sync", json={}, headers=ADMIN)
    assert r.status_code == 400
    assert (await api.delete(f"/api/usage/sources/{src['id']}", headers=ADMIN)).status_code == 200
    data = (await api.get("/api/usage", headers=ADMIN)).json()
    assert data["sources"] == [] and data["totals"]["outside"]["cost_usd"] == 0
    assert data["totals"]["share_through_posterra"]["by_cost"] is None


async def test_ingest_rejects_gzip_bomb(api):
    src = (await api.post("/api/usage/sources", json={"kind": "otlp", "name": "gw"}, headers=ADMIN)).json()
    bomb = gzip.compress(b"\0" * (41 * 1024 * 1024))
    r = await api.post(
        f"/ingest/usage/{src['id']}/v1/traces",
        content=bomb,
        headers={"Authorization": f"Bearer {src['ingest_token']}", "Content-Encoding": "gzip"},
    )
    assert r.status_code == 413


async def test_disabled_overlap_source_does_not_reduce_unrelated_usage(api):
    overlap = await api.post(
        "/api/usage/sources",
        json={
            "kind": "anthropic",
            "name": "Disabled shared org",
            "admin_key": "sk-ant-admin",
            "includes_posterra": True,
        },
        headers=ADMIN,
    )
    assert overlap.status_code == 201
    overlap_id = overlap.json()["id"]
    response = await api.patch(f"/api/usage/sources/{overlap_id}", json={"enabled": False}, headers=ADMIN)
    assert response.status_code == 200

    outside = await api.post(
        "/api/usage/sources", json={"kind": "csv", "name": "Separate billing export"}, headers=ADMIN
    )
    assert outside.status_code == 201
    outside_id = outside.json()["id"]
    response = await api.post(
        f"/api/usage/sources/{outside_id}/import",
        json={"content": f"date,provider,model,input_tokens,output_tokens,cost_usd\n{D0},anthropic,claude,400,100,3\n"},
        headers=ADMIN,
    )
    assert response.status_code == 200
    await posterra_calls("anthropic", 1.0, 100)
    report = await api.get("/api/usage?days=7", headers=ADMIN)
    assert report.status_code == 200
    data = report.json()
    assert data["totals"]["posterra"] == {"requests": 1, "tokens": 100, "cost_usd": 1.0}
    source = next(row for row in data["by_source"] if row["id"] == outside_id)
    assert (source["tokens"], source["cost_usd"]) == (500, 3.0)

    excluded = data["totals"]["outside"]
    assert (excluded["tokens"], excluded["cost_usd"]) == (500, 3.0)
    assert data["overlap_providers"] == []


async def test_overlap_is_bounded_by_source_and_day_and_applied_once(api):
    shared_ids = []
    for name in ("Shared org A", "Shared org B"):
        response = await api.post(
            "/api/usage/sources",
            json={"kind": "anthropic", "name": name, "admin_key": "sk-ant-admin", "includes_posterra": True},
            headers=ADMIN,
        )
        assert response.status_code == 201
        source_id = response.json()["id"]
        shared_ids.append(source_id)
        synced = await api.post(f"/api/usage/sources/{source_id}/sync", json={}, headers=ADMIN)
        assert synced.status_code == 200

    unrelated = await api.post("/api/usage/sources", json={"kind": "csv", "name": "Separate export"}, headers=ADMIN)
    assert unrelated.status_code == 201
    unrelated_id = unrelated.json()["id"]
    imported = await api.post(
        f"/api/usage/sources/{unrelated_id}/import",
        json={"content": f"date,provider,model,input_tokens,output_tokens,cost_usd\n{D0},anthropic,claude,400,100,3\n"},
        headers=ADMIN,
    )
    assert imported.status_code == 200
    await posterra_calls("anthropic", 80, 5000, at=TODAY - timedelta(days=1))
    await posterra_calls("anthropic", 4, 250)

    response = await api.get("/api/usage?days=7", headers=ADMIN)
    assert response.status_code == 200
    report = response.json()
    assert report["overlap_providers"] == ["anthropic"]
    sources = {source["id"]: source for source in report["by_source"]}
    first, second = (sources[source_id] for source_id in shared_ids)
    assert first["posterra_removed"] == {"tokens": 200, "cost_usd": 3.0}
    assert second["posterra_removed"] == {"tokens": 50, "cost_usd": 1.0}
    assert (sources[unrelated_id]["tokens"], sources[unrelated_id]["cost_usd"]) == (500, 3.0)
    assert report["totals"]["outside"]["tokens"] == 650
    assert report["totals"]["outside"]["cost_usd"] == 5.0
    assert report["by_provider"][0]["outside_tokens"] == 650
    assert report["by_provider"][0]["outside_cost_usd"] == 5.0
    daily = {row["day"]: row for row in report["daily"]}
    assert (daily[D0]["outside_tokens"], daily[D0]["outside_cost_usd"]) == (650, 5.0)
    assert (daily[D1]["outside_tokens"], daily[D1]["outside_cost_usd"]) == (0, 0.0)
    assert (daily[D1]["posterra_tokens"], daily[D1]["posterra_cost_usd"]) == (5000, 80.0)


async def test_enabled_overlap_source_without_rows_does_not_reduce_unrelated_usage(api):
    response = await api.post(
        "/api/usage/sources",
        json={
            "kind": "anthropic",
            "name": "Shared org awaiting sync",
            "admin_key": "sk-ant-admin",
            "includes_posterra": True,
        },
        headers=ADMIN,
    )
    assert response.status_code == 201
    await posterra_calls("anthropic", 1, 100)
    source = await api.post("/api/usage/sources", json={"kind": "csv", "name": "Independent export"}, headers=ADMIN)
    assert source.status_code == 201
    source_id = source.json()["id"]
    response = await api.post(
        f"/api/usage/sources/{source_id}/import",
        json={"content": f"date,provider,model,input_tokens,cost_usd\n{D0},anthropic,claude,500,3\n"},
        headers=ADMIN,
    )
    assert response.status_code == 200

    response = await api.get("/api/usage?days=7", headers=ADMIN)
    assert response.status_code == 200
    report = response.json()
    assert report["overlap_providers"] == []
    assert report["totals"]["outside"]["tokens"] == 500
    assert report["totals"]["outside"]["cost_usd"] == 3.0
