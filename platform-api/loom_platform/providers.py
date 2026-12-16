"""Cloud LLM provider catalog.

Each entry tells the console which fields to ask for, how to turn them into
LiteLLM deployment params, and how to list the provider's models. Adding a
provider is one entry here: no console change is needed.

Discovery talks to the provider's own model list where it has a simple one.
Providers that need request signing (Bedrock, Vertex) or that list
deployments only through a management API (Azure) offer suggested models and
a free-text model id instead; Test connection still works for them because
it runs through LiteLLM, which knows how to sign in to every provider.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass(frozen=True)
class FieldSpec:
    """One field of a provider account form: how it shows, whether it is secret or
    required, and the LiteLLM parameter it becomes.
    """

    name: str
    label: str
    # text | secret | textarea-secret | select | url
    kind: str = "text"
    required: bool = True
    placeholder: str = ""
    help: str = ""
    default: str = ""
    options: tuple[str, ...] = ()
    # LiteLLM param this field becomes (defaults to name); "" = not passed
    param: str | None = None

    @property
    def secret(self) -> bool:
        """True for fields that are stored encrypted and never shown again."""
        return self.kind in {"secret", "textarea-secret"}

    def out(self) -> dict[str, Any]:
        """This field for the console's form."""
        return {
            "name": self.name,
            "label": self.label,
            "kind": self.kind,
            "required": self.required,
            "placeholder": self.placeholder,
            "help": self.help,
            "default": self.default,
            "options": list(self.options),
            "secret": self.secret,
        }


@dataclass(frozen=True)
class Suggested:
    """A model to offer for a provider that can't list its own."""

    id: str
    type: str = "chat"
    label: str = ""


@dataclass(frozen=True)
class Provider:
    """A cloud model provider Posterra supports: its LiteLLM prefix, the fields an
    account needs, how its models are discovered, suggested models and its docs.
    """

    id: str
    name: str
    description: str
    prefix: str  # LiteLLM model prefix, e.g. "anthropic/"
    fields: tuple[FieldSpec, ...]
    # openai | anthropic | gemini | databricks | none
    discovery: str = "none"
    discovery_url: str = ""
    suggested: tuple[Suggested, ...] = ()
    docs_url: str = ""
    model_hint: str = "Model id, as the provider names it"
    tags: tuple[str, ...] = field(default_factory=tuple)

    def out(self) -> dict[str, Any]:
        """This provider for the console's Add provider form."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "fields": [f.out() for f in self.fields],
            "can_discover": self.discovery != "none",
            "suggested": [{"id": s.id, "type": s.type, "label": s.label or s.id} for s in self.suggested],
            "docs_url": self.docs_url,
            "model_hint": self.model_hint,
            "tags": list(self.tags),
        }


API_KEY = FieldSpec("api_key", "API key", "secret")

CATALOG: dict[str, Provider] = {
    p.id: p
    for p in (
        Provider(
            "anthropic",
            "Anthropic",
            "Claude models through the Anthropic API.",
            "anthropic/",
            (API_KEY,),
            discovery="anthropic",
            discovery_url="https://api.anthropic.com/v1/models",
            suggested=(
                Suggested("claude-opus-5-5", label="Claude Opus 5.5"),
                Suggested("claude-sonnet-5-5", label="Claude Sonnet 5.5"),
                Suggested("claude-haiku-5-5", label="Claude Haiku 5.5"),
            ),
            docs_url="https://docs.claude.com/en/api/overview",
            tags=("frontier",),
        ),
        Provider(
            "openai",
            "OpenAI",
            "GPT and embedding models through the OpenAI API.",
            "openai/",
            (
                API_KEY,
                FieldSpec("organization", "Organization id", required=False, placeholder="org-..."),
            ),
            discovery="openai",
            discovery_url="https://api.openai.com/v1/models",
            suggested=(
                Suggested("gpt-5"),
                Suggested("gpt-5-mini"),
                Suggested("text-embedding-3-large", "embedding"),
            ),
            docs_url="https://platform.openai.com/docs/models",
            tags=("frontier",),
        ),
        Provider(
            "azure",
            "Azure OpenAI",
            "OpenAI models deployed in your Azure subscription.",
            "azure/",
            (
                FieldSpec(
                    "api_base",
                    "Endpoint",
                    "url",
                    placeholder="https://my-resource.openai.azure.com",
                    help="Shown on the resource's Keys and Endpoint page in the Azure portal.",
                ),
                API_KEY,
                FieldSpec("api_version", "API version", default="2024-10-21"),
            ),
            model_hint="Deployment name (not the model name), as created in Azure AI Foundry",
            docs_url="https://learn.microsoft.com/azure/ai-services/openai/",
            tags=("frontier", "enterprise"),
        ),
        Provider(
            "bedrock",
            "AWS Bedrock",
            "Claude, Llama, Nova and more in your AWS account.",
            "bedrock/",
            (
                FieldSpec("aws_region_name", "Region", default="us-east-1"),
                FieldSpec("aws_access_key_id", "Access key id", "secret"),
                FieldSpec("aws_secret_access_key", "Secret access key", "secret"),
                FieldSpec(
                    "aws_session_token",
                    "Session token",
                    "secret",
                    required=False,
                    help="Only for temporary credentials.",
                ),
            ),
            suggested=(
                Suggested("anthropic.claude-opus-5-5", label="Claude Opus 5.5"),
                Suggested("anthropic.claude-sonnet-5-5", label="Claude Sonnet 5.5"),
                Suggested("anthropic.claude-haiku-5-5", label="Claude Haiku 5.5"),
                Suggested("amazon.titan-embed-text-v2:0", "embedding", "Titan Embeddings v2"),
            ),
            model_hint="Bedrock model id or inference profile id (us.… / eu.…)",
            docs_url="https://docs.aws.amazon.com/bedrock/latest/userguide/models-supported.html",
            tags=("frontier", "enterprise"),
        ),
        Provider(
            "vertex",
            "Google Vertex AI",
            "Gemini and Claude in your Google Cloud project.",
            "vertex_ai/",
            (
                FieldSpec("vertex_project", "Project id"),
                FieldSpec("vertex_location", "Location", default="global"),
                FieldSpec(
                    "vertex_credentials",
                    "Service account key (JSON)",
                    "textarea-secret",
                    help="A key for a service account with the Vertex AI User role.",
                ),
            ),
            suggested=(
                Suggested("gemini-2.5-pro"),
                Suggested("gemini-2.5-flash"),
                Suggested("claude-sonnet-5-5", label="Claude Sonnet 5.5"),
                Suggested("text-embedding-005", "embedding"),
            ),
            docs_url="https://cloud.google.com/vertex-ai/generative-ai/docs/models",
            tags=("frontier", "enterprise"),
        ),
        Provider(
            "gemini",
            "Google Gemini API",
            "Gemini models with an API key from Google AI Studio.",
            "gemini/",
            (API_KEY,),
            discovery="gemini",
            discovery_url="https://generativelanguage.googleapis.com/v1beta/models",
            suggested=(Suggested("gemini-2.5-pro"), Suggested("gemini-2.5-flash")),
            docs_url="https://ai.google.dev/gemini-api/docs/models",
            tags=("frontier",),
        ),
        Provider(
            "databricks",
            "Databricks",
            "Foundation Model APIs and your own serving endpoints.",
            "databricks/",
            (
                FieldSpec(
                    "api_base",
                    "Serving endpoints URL",
                    "url",
                    placeholder="https://<workspace>.cloud.databricks.com/serving-endpoints",
                ),
                FieldSpec(
                    "api_key", "Access token", "secret", help="A personal access token or service principal token."
                ),
            ),
            discovery="databricks",
            suggested=(
                Suggested("databricks-claude-sonnet-4-5"),
                Suggested("databricks-meta-llama-3-3-70b-instruct"),
                Suggested("databricks-gte-large-en", "embedding"),
            ),
            model_hint="Serving endpoint name",
            docs_url="https://docs.databricks.com/aws/en/machine-learning/foundation-model-apis/",
            tags=("enterprise",),
        ),
        Provider(
            "groq",
            "Groq",
            "Very fast open models on Groq hardware.",
            "groq/",
            (API_KEY,),
            discovery="openai",
            discovery_url="https://api.groq.com/openai/v1/models",
            suggested=(Suggested("llama-3.3-70b-versatile"), Suggested("openai/gpt-oss-120b")),
            docs_url="https://console.groq.com/docs/models",
        ),
        Provider(
            "mistral",
            "Mistral AI",
            "Mistral models through La Plateforme.",
            "mistral/",
            (API_KEY,),
            discovery="openai",
            discovery_url="https://api.mistral.ai/v1/models",
            suggested=(Suggested("mistral-large-latest"), Suggested("mistral-embed", "embedding")),
            docs_url="https://docs.mistral.ai/getting-started/models/",
        ),
        Provider(
            "xai",
            "xAI",
            "Grok models.",
            "xai/",
            (API_KEY,),
            discovery="openai",
            discovery_url="https://api.x.ai/v1/models",
            docs_url="https://docs.x.ai/docs/models",
        ),
        Provider(
            "openrouter",
            "OpenRouter",
            "Hundreds of models behind one key.",
            "openrouter/",
            (API_KEY,),
            discovery="openai",
            discovery_url="https://openrouter.ai/api/v1/models",
            docs_url="https://openrouter.ai/models",
        ),
        Provider(
            "openai_compatible",
            "OpenAI-compatible endpoint",
            "Together, Fireworks, a vLLM elsewhere, or any /v1 API.",
            "openai/",
            (
                FieldSpec("api_base", "Base URL", "url", placeholder="https://api.together.xyz/v1"),
                FieldSpec("api_key", "API key", "secret", required=False),
            ),
            discovery="openai",
            docs_url="",
        ),
    )
}


class ProviderError(RuntimeError):
    """An unknown provider or a provider account that can't be used. The message is
    shown to the admin.
    """


def get(provider_id: str) -> Provider:
    """A provider by id, or ProviderError."""
    p = CATALOG.get(provider_id)
    if p is None:
        raise ProviderError(f"Unknown provider {provider_id!r}.")
    return p


def split_fields(provider: Provider, values: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    """Split submitted values into (config, secrets), dropping unknown fields."""
    config: dict[str, str] = {}
    secrets: dict[str, str] = {}
    for f in provider.fields:
        v = values.get(f.name)
        if v is None or v == "":
            continue
        v = str(v).strip()
        (secrets if f.secret else config)[f.name] = v.rstrip("/") if f.kind == "url" else v
    return config, secrets


def missing_fields(provider: Provider, config: dict[str, Any], secrets: dict[str, Any]) -> list[str]:
    """The labels of required fields that have no value and no default."""
    have = {**config, **secrets}
    return [f.label for f in provider.fields if f.required and not have.get(f.name) and not f.default]


def litellm_params(
    provider: Provider,
    config: dict[str, Any],
    secrets: dict[str, Any],
    model_id: str,
) -> dict[str, Any]:
    """LiteLLM litellm_params for one model of a provider account."""
    params: dict[str, Any] = {"model": f"{provider.prefix}{model_id}"}
    for f in provider.fields:
        if f.param == "":
            continue
        v = (secrets if f.secret else config).get(f.name) or f.default
        if v:
            params[f.param or f.name] = v
    if provider.id == "openai_compatible" and "api_key" not in params:
        params["api_key"] = "none"
    return params


def hint(secret: str) -> str:
    """The last four characters of a long secret, for recognising it; nothing for short
    ones.
    """
    return secret[-4:] if len(secret) >= 12 else ""


# ------------------------------------------------------------------ discovery
_EMBED = re.compile(r"embed|bge|gte|e5-|nomic", re.I)
_SKIP = re.compile(r"whisper|tts|dall-e|image|audio|moderation|realtime|transcribe|search|guard", re.I)


def guess_type(model_id: str) -> str:
    """Whether a model id looks like an embedding model or a chat model."""
    return "embedding" if _EMBED.search(model_id) else "chat"


async def discover(
    provider: Provider,
    config: dict[str, Any],
    secrets: dict[str, Any],
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    """The provider's own model list: [{id, type, label}]. Raises ProviderError
    with a readable message when the credentials are refused."""
    if provider.discovery == "none":
        return []
    headers: dict[str, str] = {}
    url = provider.discovery_url
    key = secrets.get("api_key", "")
    if provider.discovery == "openai":
        if provider.id == "openai_compatible":
            url = config.get("api_base", "").rstrip("/") + "/models"
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if config.get("organization"):
            headers["OpenAI-Organization"] = config["organization"]
    elif provider.discovery == "anthropic":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    elif provider.discovery == "gemini":
        headers = {"x-goog-api-key": key}
    elif provider.discovery == "databricks":
        base = config.get("api_base", "").rstrip("/")
        url = base.removesuffix("/serving-endpoints") + "/api/2.0/serving-endpoints"
        headers = {"Authorization": f"Bearer {key}"}
    if not url.startswith(("http://", "https://")):
        raise ProviderError("Enter the endpoint URL first.")
    try:
        async with httpx.AsyncClient(timeout=15, transport=transport) as c:
            r = await c.get(url, headers=headers, params={"limit": 1000} if provider.discovery == "anthropic" else None)
    except httpx.HTTPError as exc:
        raise ProviderError(f"Could not reach {provider.name} ({exc.__class__.__name__}).") from exc
    if r.status_code in (401, 403):
        raise ProviderError(f"{provider.name} refused the credentials ({r.status_code}). Check the key.")
    if r.status_code >= 400:
        raise ProviderError(f"{provider.name} answered {r.status_code}: {r.text[:200]}")
    data = r.json()
    out: list[dict[str, Any]] = []
    if provider.discovery in {"openai", "anthropic"}:
        for m in data.get("data") or []:
            mid = str(m.get("id", ""))
            if mid and not _SKIP.search(mid):
                out.append({"id": mid, "type": guess_type(mid), "label": m.get("display_name") or mid})
    elif provider.discovery == "gemini":
        for m in data.get("models") or []:
            mid = str(m.get("name", "")).removeprefix("models/")
            methods = m.get("supportedGenerationMethods") or []
            if "embedContent" in methods:
                out.append({"id": mid, "type": "embedding", "label": m.get("displayName") or mid})
            elif "generateContent" in methods:
                out.append({"id": mid, "type": "chat", "label": m.get("displayName") or mid})
    elif provider.discovery == "databricks":
        for e in data.get("endpoints") or []:
            task = str(e.get("task") or "")
            if task and not task.startswith("llm/"):
                continue
            mtype = "embedding" if "embeddings" in task else "chat"
            out.append({"id": e.get("name"), "type": mtype, "label": e.get("name")})
    return sorted(out, key=lambda m: m["id"])


def alias_slug(model_id: str) -> str:
    """A valid alias name for a model id: claude-sonnet-5-5, gpt-5-mini, ..."""
    s = model_id.split("/")[-1].lower()
    s = re.sub(r"^((us|eu|apac|global)\.)?(anthropic|amazon|meta|mistral|cohere)\.", "", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return (s or "model")[:63]
