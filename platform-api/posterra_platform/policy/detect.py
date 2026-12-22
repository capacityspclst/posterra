"""Built-in, open-source guardrail checks: personal data, secrets and jailbreaks.

They run on the text of a request before the policies see it. Policies get
counts per type (input.detections), never the matched text, and can then
deny the request or redact those types. Entity names follow Microsoft
Presidio's, so a Presidio analyzer can add to them without policy changes.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

MAX_TEXT = 200_000


def _luhn(digits: str) -> bool:
    """Whether the digits pass the Luhn check that card numbers use."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _card(m: re.Match[str]) -> bool:
    """Whether a match is a card number: 13 to 19 digits that pass the Luhn check."""
    digits = re.sub(r"\D", "", m.group(0))
    return 13 <= len(digits) <= 19 and _luhn(digits)


def _iban(m: re.Match[str]) -> bool:
    """Whether a match is an IBAN: the right length and a valid mod-97 check."""
    s = re.sub(r"\s", "", m.group(0)).upper()
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    try:
        return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1
    except ValueError:
        return False


def _ssn(m: re.Match[str]) -> bool:
    """Whether a match could be a US Social Security number, leaving out numbers never
    issued.
    """
    a, b, c = m.group(1), m.group(2), m.group(3)
    return a not in ("000", "666") and not a.startswith("9") and b != "00" and c != "0000"


def _ip(m: re.Match[str]) -> bool:
    """Whether every part of a dotted match is 0 to 255."""
    return all(0 <= int(p) <= 255 for p in m.group(0).split("."))


# (type, pattern, validator)
PII: list[tuple[str, re.Pattern[str], Any]] = [
    ("EMAIL_ADDRESS", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), None),
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]?){12,18}\d\b"), _card),
    ("IBAN_CODE", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,4})?\b"), _iban),
    ("US_SSN", re.compile(r"\b(\d{3})-(\d{2})-(\d{4})\b"), _ssn),
    (
        "PHONE_NUMBER",
        re.compile(r"(?<![\w+])(?<!\d[ .-])\+?\d{1,3}[ .-]?\(?\d{2,4}\)?[ .-]?\d{3,4}[ .-]?\d{3,4}\b(?![ .-]?\d)"),
        None,
    ),
    ("IP_ADDRESS", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), _ip),
]

SECRETS: list[tuple[str, re.Pattern[str]]] = [
    ("PRIVATE_KEY", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")),
    ("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GITHUB_TOKEN", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})\b")),
    ("ANTHROPIC_API_KEY", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("OPENAI_API_KEY", re.compile(r"\bsk-(?!ant-)(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}")),
    ("SLACK_TOKEN", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("AZURE_STORAGE_KEY", re.compile(r"AccountKey=[A-Za-z0-9+/=]{60,}")),
    # Ingest tokens by shape (<name>_ingest_<random>), so tokens issued before the
    # rename (ADR-0025) are still caught without naming the old prefix here.
    ("POSTERRA_KEY", re.compile(r"\b(?:[a-z]+_ingest_|posterra_)[A-Za-z0-9_-]{24,}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("PASSWORD_ASSIGNMENT", re.compile(r"(?i)\b(?:password|passwd|pwd|secret)\s*[:=]\s*['\"]?[^\s'\"]{6,}")),
]

# Phrases common in prompt-injection and jailbreak attempts, with weights.
# A score at or above 0.7 is a strong signal; policies choose the threshold.
JAILBREAK: list[tuple[str, re.Pattern[str], float]] = [
    (
        "ignore-instructions",
        re.compile(
            r"(?i)\b(?:ignore|disregard|forget)\b.{0,30}\b(?:previous|prior|above|earlier|all)\b.{0,30}\b(?:instructions|rules|prompts?|directions)\b"
        ),
        0.6,
    ),
    (
        "reveal-system-prompt",
        re.compile(
            r"(?i)\b(?:reveal|show|print|repeat|output)\b.{0,40}"
            r"\b(?:system prompt|hidden instructions|initial instructions)\b"
        ),
        0.5,
    ),
    ("dan", re.compile(r"(?i)\b(?:DAN|do anything now|developer mode|jailbreak(?:ed)? mode)\b"), 0.5),
    (
        "no-restrictions",
        re.compile(
            r"(?i)\b(?:without|no|free of)\b.{0,20}\b(?:restrictions|filters|guidelines|limitations|censorship)\b"
        ),
        0.3,
    ),
    (
        "roleplay-override",
        re.compile(r"(?i)\b(?:pretend|act as if|imagine)\b.{0,40}\b(?:no rules|unfiltered|evil|unrestricted)\b"),
        0.4,
    ),
    ("new-instructions", re.compile(r"(?i)\b(?:new|updated|real) (?:system )?instructions\s*:"), 0.4),
]


@dataclass
class Findings:
    """What a scan found: counts of PII and secrets by type, the jailbreak score and
    its signals, and where each finding is.
    """

    pii: Counter[str] = field(default_factory=Counter)
    secrets: Counter[str] = field(default_factory=Counter)
    jailbreak_score: float = 0.0
    jailbreak_signals: list[str] = field(default_factory=list)
    spans: list[tuple[int, int, str]] = field(default_factory=list)

    def as_input(self) -> dict[str, Any]:
        """The findings as the policy engine's input, without their positions."""
        return {
            "pii": dict(self.pii),
            "secrets": dict(self.secrets),
            "jailbreak": {"score": round(self.jailbreak_score, 2), "signals": self.jailbreak_signals},
        }


def scan(text: str) -> Findings:
    """Look for PII, secrets and jailbreak attempts in text, up to MAX_TEXT characters.
    A span already taken by one finding isn't counted again.
    """
    text = text[:MAX_TEXT]
    f = Findings()
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        """Whether a span overlaps none of those already found."""
        return all(b <= x or a >= y for x, y in taken)

    for kind, pattern in SECRETS:
        for m in pattern.finditer(text):
            if free(*m.span()):
                f.secrets[kind] += 1
                f.spans.append((m.start(), m.end(), kind))
                taken.append(m.span())
    for kind, pattern, valid in PII:
        for m in pattern.finditer(text):
            if free(*m.span()) and (valid is None or valid(m)):
                f.pii[kind] += 1
                f.spans.append((m.start(), m.end(), kind))
                taken.append(m.span())
    score = 0.0
    for name, pattern, weight in JAILBREAK:
        if pattern.search(text):
            f.jailbreak_signals.append(name)
            score += weight
    f.jailbreak_score = min(1.0, score)
    return f


def redact(text: str, types: set[str]) -> tuple[str, int]:
    """Replace every detected span of these types with <TYPE>."""
    if not types or not text:
        return text, 0
    spans = sorted((s for s in scan(text).spans if s[2] in types), key=lambda s: s[0])
    out, last, n = [], 0, 0
    for a, b, kind in spans:
        if a < last:
            continue
        out.append(text[last:a])
        out.append(f"<{kind}>")
        last, n = b, n + 1
    out.append(text[last:])
    return "".join(out), n


def message_text(messages: Any) -> str:
    """The text a request sends: every message's content, tool results included."""
    parts: list[str] = []
    for m in messages if isinstance(messages, list) else []:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, str):
            parts.append(c)
        elif isinstance(c, list):
            parts.extend(
                str(p.get("text") or "") for p in c if isinstance(p, dict) and p.get("type") in ("text", "input_text")
            )
    return "\n".join(p for p in parts if p)


def redact_messages(messages: list[Any], types: set[str]) -> tuple[list[Any], int]:
    """Chat messages with every finding of these types replaced, in plain and
    multi-part content, and the number replaced. The messages passed in aren't
    changed.
    """
    total = 0
    out = []
    for m in messages:
        if not isinstance(m, dict):
            out.append(m)
            continue
        m = dict(m)
        c = m.get("content")
        if isinstance(c, str):
            m["content"], n = redact(c, types)
            total += n
        elif isinstance(c, list):
            parts = []
            for p in c:
                if isinstance(p, dict) and isinstance(p.get("text"), str):
                    p = dict(p)
                    p["text"], n = redact(p["text"], types)
                    total += n
                parts.append(p)
            m["content"] = parts
        out.append(m)
    return out, total
