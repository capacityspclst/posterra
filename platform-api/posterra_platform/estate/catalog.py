"""Known AI apps and how to recognise them.

Each entry says how to spot the app (web domains in proxy logs, enterprise app
names in Entra ID) and what Posterra can do about it:

- ``gateway``: the tool or API accepts another base URL, so its traffic can
  move behind a Posterra key (budgets, policy, the legal record) with no new tool.
- ``sanction``: a SaaS product with its own service. Posterra can't carry its
  traffic; admins sanction a company plan, offer a Posterra agent instead, or block it.

Risk notes are generic prompts for the reviewer, not statements about a
vendor's terms. The catalog is data: add an entry to recognise a new app.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

CATEGORIES = {
    "assistant": "Chat assistant",
    "coding": "Coding assistant",
    "api": "Model API",
    "meetings": "Meeting notes",
    "writing": "Writing",
    "media": "Images, video and voice",
    "translation": "Translation",
    "unknown": "Possible AI app",
}

# Base exposure by kind of app (0 to 100), before what the signals add.
BASE_RISK = {
    "assistant": 40,
    "coding": 40,
    "api": 35,
    "meetings": 50,
    "writing": 35,
    "media": 25,
    "translation": 30,
    "unknown": 30,
}

CATEGORY_NOTES = {
    "assistant": "People paste work into chat assistants. Check which plan they're on and its data-use terms.",
    "coding": "Coding assistants send source code to the vendor. Check the plan's data-use terms.",
    "api": "Direct API keys bypass Posterra budgets, policy and the legal record.",
    "meetings": "Meeting bots record and transcribe calls, often with calendar access.",
    "writing": "Writing tools see whatever text people put in them.",
    "media": "Media tools may receive brand assets, voices or likenesses.",
    "translation": "Translation tools see full documents.",
    "unknown": "Its name suggests AI. Check what it does before deciding.",
}


@dataclass(frozen=True)
class AiApp:
    """A known AI app: its vendor, category and domains, the Entra ID app names it goes
    by, how to bring it under Posterra (sanction it or route it through the gateway)
    and how a person points it at Posterra.
    """

    id: str
    name: str
    vendor: str
    category: str
    domains: tuple[str, ...] = ()
    # Matched (case-insensitive, whole words) against Entra ID enterprise app names
    entra_names: tuple[str, ...] = ()
    onboard: str = "sanction"
    # How a person points the tool at Posterra: openai | anthropic | cursor | ""
    setup: str = ""
    note: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        """The app as the console shows it."""
        return {
            "id": self.id,
            "name": self.name,
            "vendor": self.vendor,
            "category": self.category,
            "category_name": CATEGORIES.get(self.category, self.category),
            "domains": list(self.domains),
            "onboard": self.onboard,
            "setup": self.setup,
            "note": self.note or CATEGORY_NOTES.get(self.category, ""),
        }


def _a(id: str, name: str, vendor: str, category: str, domains: str = "", entra: str = "", **kw: Any) -> AiApp:
    """Make an AiApp from space-separated domains and |-separated Entra ID names."""
    return AiApp(
        id=id,
        name=name,
        vendor=vendor,
        category=category,
        domains=tuple(d for d in domains.split() if d),
        entra_names=tuple(n.strip() for n in entra.split("|") if n.strip()),
        **kw,
    )


APPS: list[AiApp] = [
    # Model APIs: move behind a Posterra key
    _a("openai-api", "OpenAI API", "OpenAI", "api", "api.openai.com", onboard="gateway", setup="openai"),
    _a("anthropic-api", "Anthropic API", "Anthropic", "api", "api.anthropic.com", onboard="gateway", setup="anthropic"),
    _a(
        "gemini-api",
        "Gemini API",
        "Google",
        "api",
        "generativelanguage.googleapis.com",
        onboard="gateway",
        setup="openai",
    ),
    _a("mistral-api", "Mistral API", "Mistral AI", "api", "api.mistral.ai", onboard="gateway", setup="openai"),
    _a("groq-api", "Groq API", "Groq", "api", "api.groq.com", onboard="gateway", setup="openai"),
    _a("openrouter", "OpenRouter", "OpenRouter", "api", "openrouter.ai", onboard="gateway", setup="openai"),
    _a("deepseek-api", "DeepSeek API", "DeepSeek", "api", "api.deepseek.com", onboard="gateway", setup="openai"),
    _a(
        "together-api",
        "Together AI",
        "Together AI",
        "api",
        "api.together.xyz api.together.ai",
        onboard="gateway",
        setup="openai",
    ),
    # Coding assistants
    _a(
        "cursor",
        "Cursor",
        "Anysphere",
        "coding",
        "cursor.sh cursor.com",
        "Cursor",
        onboard="gateway",
        setup="cursor",
        note="Cursor can use your own OpenAI-compatible endpoint for chat. Some features still go to Cursor's service.",
    ),
    _a(
        "github-copilot",
        "GitHub Copilot",
        "GitHub",
        "coding",
        "githubcopilot.com copilot-proxy.githubusercontent.com",
        "GitHub Copilot",
    ),
    _a("windsurf", "Windsurf", "Windsurf", "coding", "windsurf.com codeium.com", "Windsurf|Codeium"),
    _a("tabnine", "Tabnine", "Tabnine", "coding", "tabnine.com", "Tabnine"),
    _a("replit", "Replit", "Replit", "coding", "replit.com", "Replit"),
    _a("lovable", "Lovable", "Lovable", "coding", "lovable.dev", "Lovable"),
    # Chat assistants
    _a("chatgpt", "ChatGPT", "OpenAI", "assistant", "chatgpt.com chat.openai.com", "ChatGPT|OpenAI"),
    _a("claude", "Claude", "Anthropic", "assistant", "claude.ai", "Claude|Anthropic"),
    _a("gemini", "Gemini", "Google", "assistant", "gemini.google.com bard.google.com", "Gemini"),
    _a(
        "m365-copilot",
        "Microsoft Copilot",
        "Microsoft",
        "assistant",
        "copilot.microsoft.com copilot.cloud.microsoft",
        "Microsoft 365 Copilot|Microsoft Copilot",
    ),
    _a("perplexity", "Perplexity", "Perplexity", "assistant", "perplexity.ai", "Perplexity"),
    _a("deepseek-chat", "DeepSeek Chat", "DeepSeek", "assistant", "chat.deepseek.com", "DeepSeek"),
    _a("le-chat", "Le Chat", "Mistral AI", "assistant", "chat.mistral.ai", "Le Chat|Mistral"),
    _a("poe", "Poe", "Quora", "assistant", "poe.com", "Poe"),
    _a("grok", "Grok", "xAI", "assistant", "grok.com", "Grok"),
    _a("meta-ai", "Meta AI", "Meta", "assistant", "meta.ai"),
    _a("character-ai", "Character.AI", "Character.AI", "assistant", "character.ai"),
    # Meeting notes
    _a("otter", "Otter.ai", "Otter.ai", "meetings", "otter.ai", "Otter.ai|Otter"),
    _a("fireflies", "Fireflies.ai", "Fireflies", "meetings", "fireflies.ai", "Fireflies.ai|Fireflies"),
    _a("fathom", "Fathom", "Fathom", "meetings", "fathom.video", "Fathom"),
    _a("read-ai", "Read AI", "Read AI", "meetings", "read.ai", "Read AI|Read.ai"),
    _a("tldv", "tl;dv", "tl;dv", "meetings", "tldv.io", "tl;dv|tldv"),
    # Writing
    _a("grammarly", "Grammarly", "Grammarly", "writing", "grammarly.com grammarly.io", "Grammarly"),
    _a("jasper", "Jasper", "Jasper", "writing", "jasper.ai", "Jasper"),
    _a("copy-ai", "Copy.ai", "Copy.ai", "writing", "copy.ai", "Copy.ai"),
    _a("quillbot", "QuillBot", "QuillBot", "writing", "quillbot.com", "QuillBot"),
    # Media
    _a("midjourney", "Midjourney", "Midjourney", "media", "midjourney.com", "Midjourney"),
    _a("elevenlabs", "ElevenLabs", "ElevenLabs", "media", "elevenlabs.io", "ElevenLabs"),
    _a("runway", "Runway", "Runway", "media", "runwayml.com", "Runway"),
    _a("synthesia", "Synthesia", "Synthesia", "media", "synthesia.io", "Synthesia"),
    _a("heygen", "HeyGen", "HeyGen", "media", "heygen.com", "HeyGen"),
    # Translation
    _a("deepl", "DeepL", "DeepL", "translation", "deepl.com", "DeepL"),
]

BY_ID = {a.id: a for a in APPS}

# Enterprise app names that suggest AI even when the app isn't in the catalog.
_AI_HINT = re.compile(r"\b(ai|gpt|llm|copilot|chatbot|genai|assistant|agent)\b", re.I)
# ...but not these, which say "AI" or "assistant" for other reasons.
_NOT_AI = re.compile(r"\b(azure ai|microsoft|posterra|office|outlook|teams|windows)\b", re.I)


def get(app_id: str) -> AiApp | None:
    """The known app with this id, or None."""
    return BY_ID.get(app_id)


def _domain_index() -> list[tuple[str, AiApp]]:
    # Longest domains first, so chat.deepseek.com wins over a shorter match.
    """Every known domain with its app, longest first so the most specific domain wins."""
    pairs = [(d.lower(), a) for a in APPS for d in a.domains]
    return sorted(pairs, key=lambda p: -len(p[0]))


_DOMAINS = _domain_index()
_NAMES = [(re.compile(rf"(?<![\w.]){re.escape(n)}(?![\w])", re.I), a) for a in APPS for n in a.entra_names]


def host_of(value: str) -> str:
    """The host in a URL, a host:port or a bare host, lower case."""
    v = (value or "").strip().lower()
    if "://" in v:
        v = v.split("://", 1)[1]
    v = v.split("/", 1)[0].split("?", 1)[0]
    if v.startswith("[") or v.count(":") > 1:
        return ""  # IPv6 literal: never an app domain
    return v.split(":", 1)[0].rstrip(".")


def match_host(value: str) -> AiApp | None:
    """The known app for a URL or host name, matching the domain or any subdomain of
    it.
    """
    host = host_of(value)
    if not host:
        return None
    for domain, app in _DOMAINS:
        if host == domain or host.endswith("." + domain):
            return app
    return None


def match_name(name: str) -> AiApp | None:
    """The known app whose Entra ID names match this app name."""
    for pattern, app in _NAMES:
        if pattern.search(name or ""):
            return app
    return None


def looks_like_ai(name: str) -> bool:
    """Whether an unknown app's name suggests AI (ai, gpt, copilot and the like),
    leaving out Microsoft's own apps and Posterra.
    """
    return bool(_AI_HINT.search(name or "")) and not _NOT_AI.search(name or "")
