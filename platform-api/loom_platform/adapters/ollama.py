"""Model server adapter: Ollama's REST API (pull, list, delete, loaded models)."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx


class Ollama:
    """A small client for an Ollama server: its version, the models it has and has
    loaded, and deleting one.
    """

    def __init__(self, url: str, transport: httpx.AsyncBaseTransport | None = None):
        self.url = url.rstrip("/")
        self._transport = transport

    def _client(self, timeout: float | None = 15) -> httpx.AsyncClient:
        """An HTTP client for the Ollama server."""
        return httpx.AsyncClient(base_url=self.url, timeout=timeout, transport=self._transport)

    async def version(self) -> str:
        """Ollama's version string."""
        async with self._client(5) as c:
            r = await c.get("/api/version")
            r.raise_for_status()
            return r.json().get("version", "")

    async def tags(self) -> list[dict[str, Any]]:
        """The models Ollama has pulled."""
        async with self._client() as c:
            r = await c.get("/api/tags")
            r.raise_for_status()
            return r.json().get("models") or []

    async def loaded(self) -> list[dict[str, Any]]:
        """The models Ollama has in memory now."""
        async with self._client() as c:
            r = await c.get("/api/ps")
            r.raise_for_status()
            return r.json().get("models") or []

    async def pull(self, name: str, progress: Callable[[str], Awaitable[None]] | None = None) -> None:
        """Pull a model, reporting progress lines ("pulling 42%")."""
        last = ""
        async with self._client(None) as c:
            async with c.stream("POST", "/api/pull", json={"model": name, "stream": True}) as r:
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    msg = json.loads(line)
                    if msg.get("error"):
                        raise RuntimeError(msg["error"])
                    text = msg.get("status", "")
                    if msg.get("total") and msg.get("completed") is not None:
                        text = f"downloading {int(100 * msg['completed'] / msg['total'])}%"
                    if progress and text != last:
                        last = text
                        await progress(text)

    async def delete(self, name: str) -> None:
        """Delete a model from Ollama. A model that is already gone is not an error."""
        async with self._client() as c:
            r = await c.request("DELETE", "/api/delete", json={"model": name})
            if r.status_code not in (200, 404):
                r.raise_for_status()


async def openai_models(url: str, transport: httpx.AsyncBaseTransport | None = None) -> list[dict[str, Any]]:
    """Models served by an OpenAI-compatible server (vLLM): GET /v1/models."""
    base = url.rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    async with httpx.AsyncClient(timeout=10, transport=transport) as c:
        r = await c.get(f"{base}/models")
        r.raise_for_status()
        return r.json().get("data") or []
