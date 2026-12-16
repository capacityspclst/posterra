"""Builder adapter: Langflow's API.

Calls that act for a person forward that person's Keycloak token, which
Langflow accepts through its external sign-in (ADR-0006). Langflow then
applies its own ownership checks, so the Platform API cannot see or change a
flow the person could not.
"""

from __future__ import annotations

from typing import Any

import httpx


class BuilderError(RuntimeError):
    """Studio refused or failed a request, with a message to show."""


class Langflow:
    """Posterra's client for Studio (Langflow): reads flows as the signed-in person and
    manages the component catalog policy as Studio's admin.
    """

    def __init__(
        self,
        url: str,
        transport: httpx.AsyncBaseTransport | None = None,
        superuser: str = "",
        superuser_password: str = "",
    ):
        self.url = url.rstrip("/")
        self._transport = transport
        self._su = (superuser, superuser_password)
        self._su_token = ""

    def _client(self, token: str) -> httpx.AsyncClient:
        """An HTTP client that calls Studio as the person whose token this is."""
        return httpx.AsyncClient(
            base_url=self.url,
            headers={"X-Forwarded-Access-Token": token},
            timeout=30,
            transport=self._transport,
        )

    async def flow(self, token: str, flow_id: str) -> dict[str, Any] | None:
        """A flow as this person sees it, or None if they can't open it."""
        async with self._client(token) as c:
            r = await c.get(f"/api/v1/flows/{flow_id}")
        if r.status_code in (403, 404):
            return None
        if r.status_code >= 400:
            raise BuilderError(f"Studio refused to read the agent: {r.status_code}")
        return r.json()

    async def create_api_key(self, token: str, name: str) -> str:
        """Create a Langflow API key for the signed-in person (for calling their agent's endpoint)."""
        async with self._client(token) as c:
            r = await c.post("/api/v1/api_key/", json={"name": name})
        if r.status_code >= 400:
            raise BuilderError(f"Studio could not create an API key: {r.status_code} {r.text[:200]}")
        return r.json().get("api_key", "")

    async def run(self, api_key: str, flow_id: str, text: str, session_id: str = "") -> str:
        """Run a published agent with its endpoint key and return the chat answer."""
        body: dict[str, Any] = {"input_value": text, "input_type": "chat", "output_type": "chat"}
        if session_id:
            body["session_id"] = session_id
        async with httpx.AsyncClient(base_url=self.url, timeout=600, transport=self._transport) as c:
            r = await c.post(f"/api/v1/run/{flow_id}", json=body, headers={"x-api-key": api_key})
        if r.status_code >= 400:
            raise BuilderError(f"The agent could not answer: {r.status_code} {r.text[:300]}")
        return chat_text(r.json())

    # ------------------------------------------------------------ admin
    # Studio's catalog policy (which components and templates builders see,
    # and which model providers the built-in model pickers offer) is a
    # superuser API. The superuser is the break-glass account from the chart.
    async def _admin(self, method: str, path: str, **kw: Any) -> httpx.Response:
        """Call Studio as its admin, signing in when needed and once more if the token
        has expired.
        """
        if not all(self._su):
            raise BuilderError("The Studio admin account is not configured.")
        async with httpx.AsyncClient(base_url=self.url, timeout=60, transport=self._transport) as c:
            for attempt in range(2):
                if not self._su_token:
                    r = await c.post("/api/v1/login", data={"username": self._su[0], "password": self._su[1]})
                    if r.status_code >= 400:
                        raise BuilderError(f"Studio refused the admin sign-in: {r.status_code}")
                    self._su_token = r.json().get("access_token", "")
                r = await c.request(method, path, headers={"Authorization": f"Bearer {self._su_token}"}, **kw)
                if r.status_code == 401 and attempt == 0:
                    self._su_token = ""
                    continue
                return r
        raise BuilderError("Studio admin sign-in failed.")

    async def components(self) -> dict[str, dict[str, Any]]:
        """Every registered component: key -> {category, name, description}."""
        r = await self._admin("GET", "/api/v1/all", params={"include_blocked": "true"})
        if r.status_code >= 400:
            raise BuilderError(f"Studio did not list its components: {r.status_code}")
        out: dict[str, dict[str, Any]] = {}
        for category, comps in r.json().items():
            if not isinstance(comps, dict) or category == "component_display_names":
                continue
            for key, spec in comps.items():
                if not isinstance(spec, dict):
                    continue
                out[key] = {
                    "category": category,
                    "name": spec.get("display_name") or key,
                    "description": spec.get("description") or "",
                    "legacy": bool(spec.get("legacy")),
                }
        return out

    async def templates(self) -> dict[str, str]:
        """Starter templates in the gallery: name_key -> name."""
        r = await self._admin("GET", "/api/v1/flows/basic_examples/", params={"include_blocked": "true"})
        if r.status_code >= 400:
            raise BuilderError(f"Studio did not list its templates: {r.status_code}")
        return {f["name_key"]: f["name"] for f in r.json() if f.get("name_key")}

    async def policy(self) -> dict[str, Any]:
        """Studio's current catalog policy: blocked components and templates, approved
        providers and its revision.
        """
        r = await self._admin("GET", "/api/v1/policy-bundle")
        if r.status_code >= 400:
            raise BuilderError(f"Studio did not return its catalog policy: {r.status_code}")
        return r.json()

    async def set_policy(
        self, blocked_components: list[str], blocked_templates: list[str], providers: list[str], reason: str
    ) -> dict[str, Any]:
        """Replace Studio's catalog policy, based on the revision just read so a change
        made in between isn't overwritten.
        """
        current = await self.policy()
        body = {
            "expected_revision": current["revision"],
            "approved_provider_ids": providers,
            "blocked_component_keys": blocked_components,
            "blocked_template_keys": blocked_templates,
            "blocked_model_keys": current.get("blocked_model_keys", []),
            "approved_integration_provider_ids": current.get("approved_integration_provider_ids", []),
            "blocked_integration_action_keys": current.get("blocked_integration_action_keys", []),
            "reason": reason[:200],
        }
        r = await self._admin("PUT", "/api/v1/policy-bundle", json=body)
        if r.status_code >= 400:
            raise BuilderError(f"Studio refused the catalog policy: {r.status_code} {r.text[:300]}")
        return r.json()

    async def health(self) -> bool:
        """Whether Studio answers its health check."""
        async with httpx.AsyncClient(base_url=self.url, timeout=5, transport=self._transport) as c:
            r = await c.get("/health")
        return r.status_code == 200


def chat_text(result: dict[str, Any]) -> str:
    """The first chat message in a Langflow /run response."""
    for run in result.get("outputs") or []:
        for out in run.get("outputs") or []:
            for res in (out.get("results") or {}).values():
                if isinstance(res, dict):
                    text = res.get("text") or (res.get("data") or {}).get("text")
                    if text:
                        return str(text)
            for msg in out.get("messages") or []:
                if msg.get("message"):
                    return str(msg["message"])
    return ""
