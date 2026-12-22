"""Gateway adapter: LiteLLM's open source management API.

Only MIT-licensed endpoints are used (models, keys, teams, spend logs,
config/update for router settings). No license key, no key tags.

Models the Platform API manages are marked with model_info.posterra_managed, so
deployments someone adds by hand in the break-glass UI are left alone.
"""

from __future__ import annotations

from typing import Any

import httpx

# Before cloud providers, budgets were counted in tokens at a nominal price of
# $1 per million tokens. Kept to convert old token budgets to dollars.
NOMINAL_COST_PER_TOKEN = 1e-6


def tokens_to_budget(tokens: int) -> float | None:
    """An old token budget in dollars at the nominal price; None for no budget."""
    return round(tokens * NOMINAL_COST_PER_TOKEN, 6) if tokens > 0 else None


def spend_to_tokens(spend: float | None) -> int:
    """Dollars spent as tokens at the nominal price, for screens that still show
    tokens.
    """
    return int(round((spend or 0.0) / NOMINAL_COST_PER_TOKEN))


class GatewayError(RuntimeError):
    """The gateway didn't answer or refused a call. The message is safe to show to an
    admin.
    """


class LiteLLM:
    """Client for the LiteLLM gateway's admin API, signed in with the master key: model
    deployments, fallbacks, keys, teams, spend logs, embeddings and readiness.
    """

    def __init__(self, base_url: str, master_key: str, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {master_key}"},
            timeout=30,
            transport=transport,
        )
        self._master_key = master_key

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()

    async def _call(self, method: str, path: str, **kw: Any) -> Any:
        """Call the admin API and return its JSON, or raise GatewayError with the
        gateway's own message.
        """
        try:
            r = await self._client.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise GatewayError(f"The gateway did not answer ({exc.__class__.__name__}).") from exc
        if r.status_code >= 400:
            raise GatewayError(f"The gateway refused {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None

    # ---- embeddings (legal discovery topic search)
    async def embed(self, model: str, inputs: list[str]) -> list[list[float]]:
        """Embeddings for the inputs from one model alias, in input order."""
        data = await self._call("POST", "/v1/embeddings", json={"model": model, "input": inputs})
        items = sorted((data or {}).get("data") or [], key=lambda d: d.get("index", 0))
        return [list(map(float, d["embedding"])) for d in items]

    # ---- admin UI sign-in
    async def ui_session_token(self, username: str = "admin") -> str:
        """A session for LiteLLM's own admin UI, from the master key (its
        built-in admin sign-in). The UI keeps it in its 'token' cookie."""
        data = await self._call("POST", "/v2/login", json={"username": username, "password": self._master_key})
        token = (data or {}).get("token") or ""
        if not token:
            raise GatewayError("The gateway did not return an admin UI session.")
        return str(token)

    # ---- health
    async def ready(self) -> dict[str, Any]:
        """The gateway's readiness check."""
        return await self._call("GET", "/health/readiness")

    # ---- models (deployments behind aliases)
    async def list_deployments(self) -> list[dict[str, Any]]:
        """Every model deployment the gateway has, with its model_info."""
        data = await self._call("GET", "/model/info")
        return list((data or {}).get("data") or [])

    async def managed_deployments(self) -> list[dict[str, Any]]:
        """The deployments Posterra created (model_info.posterra_managed), which it may
        change or delete; others are left alone.
        """
        return [d for d in await self.list_deployments() if (d.get("model_info") or {}).get("posterra_managed")]

    async def add_deployment(self, alias: str, params: dict[str, Any], info: dict[str, Any]) -> None:
        """Add a deployment behind an alias. Empty parameters are dropped."""
        params = {k: v for k, v in params.items() if v is not None}
        await self._call(
            "POST",
            "/model/new",
            json={"model_name": alias, "litellm_params": params, "model_info": {**info, "posterra_managed": True}},
        )

    async def delete_deployment(self, deployment_id: str) -> None:
        """Delete a deployment by id."""
        await self._call("POST", "/model/delete", json={"id": deployment_id})

    async def set_fallbacks(self, fallbacks: list[dict[str, list[str]]]) -> None:
        """Replace the gateway's fallback chains (alias to the aliases tried when it
        fails).
        """
        await self._call("POST", "/config/update", json={"router_settings": {"fallbacks": fallbacks}})

    # ---- keys
    async def generate_key(self, body: dict[str, Any]) -> dict[str, Any]:
        """Create a virtual key; the body is LiteLLM's /key/generate body."""
        return await self._call("POST", "/key/generate", json=body)

    async def update_key(self, body: dict[str, Any]) -> dict[str, Any]:
        """Change a virtual key's models, budget, limits or metadata in place."""
        return await self._call("POST", "/key/update", json=body)

    async def delete_keys(self, keys: list[str]) -> None:
        """Delete virtual keys."""
        await self._call("POST", "/key/delete", json={"keys": keys})

    async def key_info(self, key: str) -> dict[str, Any]:
        """A key's settings and spend."""
        data = await self._call("GET", "/key/info", params={"key": key})
        return (data or {}).get("info") or {}

    async def list_keys(self, max_pages: int | None = 50) -> list[dict[str, Any]]:
        # The gateway pages /key/list at most 100 keys per page.
        """Every virtual key with its details, page by page (at most max_pages pages of
        100).
        """
        keys: list[dict[str, Any]] = []
        page = 1
        last_page = 1
        while page <= last_page and (max_pages is None or page <= max_pages):
            data = await self._call(
                "GET", "/key/list", params={"return_full_object": "true", "size": 100, "page": page}
            )
            keys.extend((data or {}).get("keys") or [])
            if page == 1:
                last_page = int((data or {}).get("total_pages") or 1)
            page += 1
        return keys

    async def ensure_team(self, team_id: str, alias: str) -> None:
        """Create the gateway team for a workspace if it doesn't exist yet."""
        try:
            r = await self._client.get("/team/info", params={"team_id": team_id})
        except httpx.HTTPError as exc:
            raise GatewayError(f"The gateway did not answer ({exc.__class__.__name__}).") from exc
        if r.status_code == 200:
            return
        await self._call("POST", "/team/new", json={"team_id": team_id, "team_alias": alias})

    async def update_team(self, body: dict[str, Any]) -> dict[str, Any]:
        """Change a team's budget or limits."""
        return await self._call("POST", "/team/update", json=body)

    async def chat(self, body: dict[str, Any], timeout: float = 120) -> tuple[dict[str, Any], dict[str, str]]:
        """One chat completion through the gateway (shadow tests, judging).
        Returns the body and the response headers (x-litellm-response-cost)."""
        try:
            r = await self._client.post("/v1/chat/completions", json=body, timeout=timeout)
        except httpx.HTTPError as exc:
            raise GatewayError(f"The gateway did not answer ({exc.__class__.__name__}).") from exc
        if r.status_code >= 400:
            raise GatewayError(f"The gateway refused the call: {r.status_code} {_short_error(r.text[:500])}")
        return r.json(), dict(r.headers)

    async def team_info(self, team_id: str) -> dict[str, Any]:
        """A team's settings and spend."""
        data = await self._call("GET", "/team/info", params={"team_id": team_id})
        return (data or {}).get("team_info") or {}

    async def test_connection(self, params: dict[str, Any], mode: str = "chat") -> dict[str, Any]:
        """Ask LiteLLM to make one call with these params (nothing is saved).
        LiteLLM signs in to every provider, Bedrock and Vertex included."""
        try:
            r = await self._client.post(
                "/health/test_connection", json={"litellm_params": params, "mode": mode}, timeout=60
            )
        except httpx.HTTPError as exc:
            raise GatewayError(f"The gateway did not answer ({exc.__class__.__name__}).") from exc
        data = r.json() if r.content and r.headers.get("content-type", "").startswith("application/json") else {}
        ok = r.status_code < 400 and data.get("status") == "success"
        message = ""
        if not ok:
            message = str(data.get("result", {}).get("error") if isinstance(data.get("result"), dict) else "")
            message = message or str(data.get("message") or data.get("detail") or data.get("error") or r.text[:300])
        return {"ok": ok, "message": _short_error(message)}

    async def spend_logs(self, api_key: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Recent spend log rows, for one key or all of them."""
        params: dict[str, Any] = {}
        if api_key:
            params["api_key"] = api_key
        data = await self._call("GET", "/spend/logs", params=params)
        rows = data if isinstance(data, list) else (data or {}).get("data") or []
        return rows[:limit]


def deployment_params(kind: str, url: str, served_name: str, model_type: str) -> dict[str, Any]:
    """LiteLLM params for a model on a given kind of server."""
    if kind == "ollama":
        prefix = "ollama" if model_type == "embedding" else "ollama_chat"
        return {"model": f"{prefix}/{served_name}", "api_base": url.rstrip("/")}
    if kind in {"vllm-managed", "openai"}:
        base = url.rstrip("/")
        if not base.endswith("/v1"):
            base += "/v1"
        return {"model": f"hosted_vllm/{served_name}", "api_base": base, "api_key": "none"}
    raise ValueError(f"unknown model server kind {kind!r}")


def plan_deployments(
    desired: list[tuple[str, dict[str, Any], dict[str, Any]]], actual: list[dict[str, Any]]
) -> tuple[list[tuple[str, dict[str, Any], dict[str, Any]]], list[str]]:
    """Diff desired (alias, params, info) against the gateway's managed deployments.

    Returns (to_add, ids_to_delete). A deployment matches when alias, model,
    api_base, Posterra model and revision (credentials and price) are the same, so
    unchanged deployments are never touched (no gap in service while an alias
    is edited).
    """

    def key(alias: str, params: dict[str, Any], info: dict[str, Any]) -> tuple[str, ...]:
        """What makes two deployments the same: alias, model, address, Posterra model
        and revision.
        """
        return (
            alias,
            str(params.get("model")),
            str(params.get("api_base") or ""),
            str(info.get("posterra_model_id", "")),
            # credentials revision and price: a change replaces the deployment
            str(info.get("posterra_rev", "")),
        )

    want = {key(a, p, i): (a, p, i) for a, p, i in desired}
    have: dict[tuple[str, ...], str] = {}
    to_delete: list[str] = []
    for d in actual:
        info = d.get("model_info") or {}
        params = d.get("litellm_params") or {}
        k = key(d.get("model_name", ""), params, info)
        if k in want and k not in have:
            have[k] = info.get("id", "")
        else:
            to_delete.append(info.get("id", ""))
    to_add = [v for k, v in want.items() if k not in have]
    return to_add, [i for i in to_delete if i]


def _short_error(text: str) -> str:
    """Provider errors through LiteLLM are long; keep the readable part."""
    text = " ".join(text.split())
    for marker in ("Error code:", "message':", '"message":'):
        if marker in text:
            text = text[text.index(marker) :]
            break
    return text[:400]
