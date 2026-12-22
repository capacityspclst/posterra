"""Recognise AI vendors in card and expense lines.

Card statements and expense reports name the merchant the way the card network
sends it ("OPENAI *CHATGPT SUBSCR", "ANTHROPIC CLAUDE.AI", "CURSOR USAGE").
Each rule matches those descriptors and points at an app in the AI estate
catalog, so a charge shows up as use of that app by the person who paid.

Rules are checked in order and the first match wins, so a specific descriptor
(ChatGPT) comes before the vendor's general one (OpenAI, which is then the API).
Patterns avoid words that are common outside AI (a cafe called Runway, the
Gemini crypto exchange). The list is data: add a rule to recognise a vendor.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..estate import catalog


@dataclass(frozen=True)
class Vendor:
    # The AI estate app this charge is use of (estate catalog id)
    """An AI vendor that charges can be matched to: its AI estate app and, for model
    use, its provider.
    """

    app_id: str
    name: str
    # The model provider, when the charge is for model use (AI usage's provider names)
    provider: str = ""


_RULES: list[tuple[str, str, str]] = [
    # (pattern, estate app id, provider)
    (r"chat\s*gpt", "chatgpt", "openai"),
    (r"open\s*ai", "openai-api", "openai"),
    (r"claude(\.ai|\s+ai|\s+pro|\s+max|\s+team|\s+subscription)|anthropic.{0,12}claude", "claude", "anthropic"),
    (r"anthropic", "anthropic-api", "anthropic"),
    (r"\bcursor\b|anysphere", "cursor", ""),
    (r"github.{0,12}copilot", "github-copilot", ""),
    (r"microsoft.{0,12}copilot|copilot\s+pro", "m365-copilot", ""),
    (r"windsurf|codeium", "windsurf", ""),
    (r"tabnine", "tabnine", ""),
    (r"\breplit\b", "replit", ""),
    (r"lovable", "lovable", ""),
    (r"perplexity", "perplexity", ""),
    (r"google.{0,20}gemini|gemini\s+(advanced|api|pro)", "gemini", "gcp.gemini"),
    (r"mistral", "mistral-api", "mistral_ai"),
    (r"\bgroq\b", "groq-api", "groq"),
    (r"openrouter", "openrouter", ""),
    (r"deepseek", "deepseek-api", ""),
    (r"together\s*(ai|computer)|together\.ai", "together-api", ""),
    (r"\bx\.?ai\b|\bgrok\b", "grok", "x_ai"),
    (r"poe\.com|quora.{0,6}poe", "poe", ""),
    (r"character\.?ai", "character-ai", ""),
    (r"otter\.ai|otter\s+ai", "otter", ""),
    (r"fireflies", "fireflies", ""),
    (r"fathom\s*(video|ai|\.video)", "fathom", ""),
    (r"read\.ai|read\s+ai\b", "read-ai", ""),
    (r"\btl;?dv\b", "tldv", ""),
    (r"grammarly", "grammarly", ""),
    (r"jasper\s*(\.ai|ai)", "jasper", ""),
    (r"copy\.ai", "copy-ai", ""),
    (r"quillbot", "quillbot", ""),
    (r"midjourney", "midjourney", ""),
    (r"elevenlabs|eleven\s+labs", "elevenlabs", ""),
    (r"runway\s*ml|runway\s+ai", "runway", ""),
    (r"synthesia", "synthesia", ""),
    (r"heygen", "heygen", ""),
    (r"\bdeepl\b", "deepl", ""),
]

_COMPILED = [(re.compile(p, re.I), app_id, provider) for p, app_id, provider in _RULES]


def match(*texts: str) -> Vendor | None:
    """The AI vendor in a merchant name or description, if any. The merchant
    is checked first, then the rest (an expense line's description or purpose)."""
    for text in texts:
        if not text:
            continue
        for pattern, app_id, provider in _COMPILED:
            if pattern.search(text):
                app = catalog.get(app_id)
                return Vendor(app_id=app_id, name=app.name if app else app_id, provider=provider)
    return None
