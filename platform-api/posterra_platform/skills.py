"""The organisation's skill library: skill folders checked as Posterra Code
checks them, kept as versions, reviewed, and served to coding-tools keys
(docs/posterra-code-next.md, ADR-0023).

A skill is a folder in the Agent Skills format (https://agentskills.io): a
SKILL.md whose front matter holds only the standard's fields, then the
instructions, and optional files. Posterra's settings go in posterra.yaml
beside it. The checks here follow clients/vscode/src/skills/format.ts, so a
skill accepted here loads in the extension; tests run both on the extension's
built-in skills.

Skills are instructions for an agent, so the library treats them as code:
every version is reviewed before anyone gets it (platform admins' own
versions excepted, as with agents), and each version says which groups get it.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
import stat
import unicodedata
import zipfile
from dataclasses import dataclass, field
from typing import Any

import yaml

MAX_FILES = 100
MAX_FILE = 512 * 1024
MAX_TOTAL = 1024 * 1024
MAX_SKILL_MD = 100_000
MAX_YAML = 20_000
MAX_PATH = 200
MAX_NAME = 64
MAX_DESCRIPTION = 1024
MAX_COMPATIBILITY = 500
MAX_GROUPS = 50

ALLOWED_FIELDS = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
LEVELS = ("guided", "standard", "expert")
ROLES = ("plan", "act", "fast")
CHOICE_SOURCES = ("failing-tests", "open-files", "changed-files")
ICONS = ("book", "search", "beaker", "wrench", "plus", "sparkle", "eye", "commit")
ATTACHMENTS = ("git-diff",)
POSTERRA_KEYS = {"title", "icon", "ask", "attach", "roles", "tools", "level", "read_only", "cost_hint_usd", "match"}
ASK_KEYS = {"id", "question", "choices", "optional", "placeholder"}
GROUP_RE = re.compile(r"^[^\x00-\x1f]{1,200}$")
_FRONT = re.compile(r"^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(\r?\n|$)")
_SEGMENT = re.compile(r"^[^\x00-\x1f\\:*?\"<>|]+$")


class SkillError(ValueError):
    """The files aren't a usable skill: the message lists every problem."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


# ------------------------------------------------------------------ files
def clean_path(raw: str) -> str | None:
    """A file's path inside the skill folder, or None if it isn't safe: no
    absolute paths, no .. or empty segments, no backslashes or control
    characters, so a client can write it under the skill's folder."""
    p = raw or ""
    if not p or "\\" in p or p.startswith("/") or len(p) > MAX_PATH:
        return None
    parts = p.split("/")
    if any(s in ("", ".", "..") or not _SEGMENT.match(s) for s in parts):
        return None
    return p


def strip_top_folder(files: dict[str, bytes]) -> dict[str, bytes]:
    """A zip or folder upload often has the skill one folder down
    (fix-failing-test/SKILL.md): use that folder as the skill's root."""
    if "SKILL.md" in files or not files:
        return files
    tops = {p.split("/", 1)[0] for p in files}
    if len(tops) == 1 and all("/" in p for p in files):
        top = tops.pop()
        return {p[len(top) + 1 :]: b for p, b in files.items()}
    return files


def check_files(raw: list[tuple[str, bytes]]) -> dict[str, bytes]:
    """The files as a skill folder, after the limits and path checks."""
    problems: list[str] = []
    out: dict[str, bytes] = {}
    if len(raw) > MAX_FILES:
        raise SkillError([f"A skill can have at most {MAX_FILES} files; this has {len(raw)}."])
    total = 0
    for path, data in raw:
        p = clean_path(path)
        if p is None:
            problems.append(f"'{path[:80]}' isn't a safe file path inside the skill")
            continue
        if p in out:
            problems.append(f"'{p}' is there twice")
            continue
        if len(data) > MAX_FILE:
            problems.append(f"'{p}' is larger than {MAX_FILE // 1024} KB")
            continue
        total += len(data)
        out[p] = data
    if total > MAX_TOTAL:
        problems.append(f"the files add up to more than {MAX_TOTAL // 1024} KB")
    if problems:
        raise SkillError(problems)
    return strip_top_folder(out)


def from_b64(files: list[dict[str, str]]) -> list[tuple[str, bytes]]:
    """Uploaded files as (path, bytes), or SkillError naming a file that isn't valid
    base64.
    """
    out = []
    for f in files:
        try:
            out.append((str(f.get("path") or ""), base64.b64decode(str(f.get("content_b64") or ""), validate=True)))
        except (binascii.Error, ValueError) as exc:
            raise SkillError([f"'{str(f.get('path'))[:80]}' isn't valid base64"]) from exc
    return out


def from_zip(data: bytes) -> list[tuple[str, bytes]]:
    """The files in a zip, refusing links and anything over the limits
    before reading it (sizes come from the zip's own directory, and each
    read is capped again in case they lie)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise SkillError(["That file isn't a zip archive."]) from exc
    infos = [i for i in z.infolist() if not i.is_dir()]
    # Ignore what macOS and Windows add to archives.
    infos = [i for i in infos if not i.filename.startswith("__MACOSX/") and not i.filename.endswith(".DS_Store")]
    if len(infos) > MAX_FILES:
        raise SkillError([f"A skill can have at most {MAX_FILES} files; the zip has {len(infos)}."])
    if sum(i.file_size for i in infos) > MAX_TOTAL:
        raise SkillError([f"The zip's files add up to more than {MAX_TOTAL // 1024} KB."])
    out = []
    for i in infos:
        if stat.S_ISLNK(i.external_attr >> 16):
            raise SkillError([f"'{i.filename[:80]}' is a link; skills can only hold plain files."])
        if i.flag_bits & 0x1:
            raise SkillError(["The zip is encrypted."])
        with z.open(i) as f:
            content = f.read(MAX_FILE + 1)
        if len(content) > MAX_FILE:
            raise SkillError([f"'{i.filename[:80]}' is larger than {MAX_FILE // 1024} KB"])
        out.append((i.filename, content))
    return out


def digest(files: dict[str, bytes]) -> str:
    """One hash for the whole folder: each path with the hash of its bytes."""
    h = hashlib.sha256()
    for p in sorted(files):
        h.update(p.encode() + b"\0" + hashlib.sha256(files[p]).hexdigest().encode() + b"\n")
    return h.hexdigest()


def encode(files: dict[str, bytes]) -> dict[str, str]:
    """Files as base64 for storage, sorted by path."""
    return {p: base64.b64encode(b).decode() for p, b in sorted(files.items())}


def decode(stored: dict[str, str]) -> dict[str, bytes]:
    """Stored base64 files as bytes."""
    return {p: base64.b64decode(b) for p, b in (stored or {}).items()}


def file_list(files: dict[str, bytes]) -> list[dict[str, Any]]:
    """Each file's path and size, for the console."""
    return [{"path": p, "size": len(b)} for p, b in sorted(files.items())]


# ------------------------------------------------------------------ SKILL.md
def parse_skill_md(text: str) -> tuple[dict[str, Any], str]:
    """SKILL.md's YAML front matter and body, or SkillError saying what is wrong with
    it.
    """
    t = text.lstrip("﻿")
    m = _FRONT.match(t)
    if not m:
        raise SkillError(["SKILL.md must start with YAML front matter between --- lines"])
    try:
        meta = yaml.safe_load(m.group(1))
    except yaml.YAMLError as exc:
        first = str(exc).split("\n")[0]
        raise SkillError([f"SKILL.md front matter isn't valid YAML: {first}"]) from exc
    if not isinstance(meta, dict):
        raise SkillError(["SKILL.md front matter must be a YAML mapping"])
    return meta, t[m.end() :].strip()


def validate_meta(meta: dict[str, Any]) -> list[str]:
    """The standard's checks, as skills-ref validate makes them."""
    errors: list[str] = []
    extra = sorted(str(k) for k in meta if k not in ALLOWED_FIELDS)
    if extra:
        errors.append(f"unexpected front-matter fields: {', '.join(extra)} (Posterra's settings go in posterra.yaml)")
    raw = meta.get("name")
    if not isinstance(raw, str) or not raw.strip():
        errors.append("'name' must be a non-empty string")
    else:
        name = unicodedata.normalize("NFKC", raw.strip())
        if len(name) > MAX_NAME:
            errors.append(f"name '{name}' is longer than {MAX_NAME} characters")
        if name != name.lower():
            errors.append(f"name '{name}' must be lowercase")
        if name.startswith("-") or name.endswith("-"):
            errors.append("name can't start or end with a hyphen")
        if "--" in name:
            errors.append("name can't contain two hyphens in a row")
        if not all(c.isalnum() or c == "-" for c in name):
            errors.append(f"name '{name}' may only have letters, digits and hyphens")
    d = meta.get("description")
    if not isinstance(d, str) or not d.strip():
        errors.append("'description' must be a non-empty string")
    elif len(d) > MAX_DESCRIPTION:
        errors.append(f"description is longer than {MAX_DESCRIPTION} characters")
    if "compatibility" in meta:
        c = meta["compatibility"]
        if not isinstance(c, str):
            errors.append("'compatibility' must be a string")
        elif len(c) > MAX_COMPATIBILITY:
            errors.append(f"compatibility is longer than {MAX_COMPATIBILITY} characters")
    return errors


# ------------------------------------------------------------------ posterra.yaml
def title_from_name(name: str) -> str:
    """A display title from a skill name: hyphens to spaces, first letter upper case."""
    words = name.replace("-", " ").strip()
    return words[0].upper() + words[1:] if words else name


def default_settings(name: str) -> dict[str, Any]:
    """A skill's card settings when posterra.json doesn't set them: a title from its
    name, the default icon, no questions or attachments, the plan and act roles, no
    tool list, the Guided level, not read-only, and no cost hint or file matches.
    """
    return {
        "title": title_from_name(name),
        "icon": "sparkle",
        "ask": [],
        "attach": [],
        "roles": {"plan": "plan", "edit": "act"},
        "tools": [],
        "level": "guided",
        "read_only": False,
        "cost_hint_usd": None,
        "match": [],
    }


def _one_of(v: Any, allowed: tuple[str, ...], what: str, errors: list[str]) -> str | None:
    """The value if it is one of the allowed ones; otherwise an error is added and None
    returned.
    """
    if v is None:
        return None
    if isinstance(v, str) and v in allowed:
        return v
    errors.append(f"{what} must be one of {', '.join(allowed)}")
    return None


def _strings(v: Any, what: str, errors: list[str], limit: int = 50) -> list[str]:
    """A list of non-empty strings (at most limit); otherwise an error is added and an
    empty list returned.
    """
    if v is None:
        return []
    if not isinstance(v, list) or any(not isinstance(x, str) or not x.strip() for x in v):
        errors.append(f"{what} must be a list of text")
        return []
    return [x.strip() for x in v][:limit]


def _number(x: Any) -> bool:
    """True for an int or float that isn't a bool."""
    return isinstance(x, int | float) and not isinstance(x, bool)


def parse_posterra_yaml(text: str, name: str) -> tuple[dict[str, Any], list[str]]:
    """posterra.yaml as Posterra Code reads it: unknown keys are errors."""
    settings = default_settings(name)
    errors: list[str] = []
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return settings, [f"posterra.yaml isn't valid YAML: {str(exc).splitlines()[0]}"]
    if raw is None:
        return settings, errors
    if not isinstance(raw, dict):
        return settings, ["posterra.yaml must be a YAML mapping"]
    unknown = sorted(str(k) for k in raw if k not in POSTERRA_KEYS)
    if unknown:
        errors.append(f"posterra.yaml has unknown keys: {', '.join(unknown)}")
    if "title" in raw:
        t = raw["title"]
        if isinstance(t, str) and t.strip() and len(t) <= 60:
            settings["title"] = t.strip()
        else:
            errors.append("title must be text of at most 60 characters")
    settings["icon"] = _one_of(raw.get("icon"), ICONS, "icon", errors) or settings["icon"]
    settings["level"] = _one_of(raw.get("level"), LEVELS, "level", errors) or settings["level"]
    if "read_only" in raw:
        if isinstance(raw["read_only"], bool):
            settings["read_only"] = raw["read_only"]
        else:
            errors.append("read_only must be true or false")
    if "roles" in raw:
        r = raw["roles"]
        if not isinstance(r, dict):
            errors.append("roles must be a mapping such as { plan: plan, edit: act }")
        else:
            bad = [str(k) for k in r if k not in ("plan", "edit")]
            if bad:
                errors.append(f"roles has unknown steps: {', '.join(bad)} (use plan and edit)")
            for step in ("plan", "edit"):
                settings["roles"][step] = (
                    _one_of(r.get(step), ROLES, f"roles.{step}", errors) or settings["roles"][step]
                )
    settings["tools"] = _strings(raw.get("tools"), "tools", errors)
    settings["match"] = _strings(raw.get("match"), "match", errors)
    for a in _strings(raw.get("attach"), "attach", errors):
        if a in ATTACHMENTS:
            settings["attach"].append(a)
        else:
            errors.append(f"attach: '{a}' isn't one of {', '.join(ATTACHMENTS)}")
    if "cost_hint_usd" in raw:
        c = raw["cost_hint_usd"]
        if isinstance(c, list) and len(c) == 2 and all(_number(x) and x >= 0 for x in c) and c[0] <= c[1]:
            settings["cost_hint_usd"] = [c[0], c[1]]
        else:
            errors.append("cost_hint_usd must be [low, high] in US dollars")
    if "ask" in raw:
        asks = raw["ask"]
        if not isinstance(asks, list):
            errors.append("ask must be a list of questions")
        else:
            ids: set[str] = set()
            for i, q in enumerate(asks[:5]):
                where = f"ask[{i}]"
                if not isinstance(q, dict):
                    errors.append(f"{where} must be a mapping with id and question")
                    continue
                extra = [str(k) for k in q if k not in ASK_KEYS]
                if extra:
                    errors.append(f"{where} has unknown keys: {', '.join(extra)}")
                qid = q.get("id") if isinstance(q.get("id"), str) else ""
                if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", qid or ""):
                    errors.append(f"{where}.id must be a short lowercase word")
                    qid = ""
                elif qid in ids:
                    errors.append(f"{where}.id '{qid}' is used twice")
                question = q.get("question").strip() if isinstance(q.get("question"), str) else ""
                if not question or len(question) > 200:
                    errors.append(f"{where}.question must be text of at most 200 characters")
                if "optional" in q and not isinstance(q["optional"], bool):
                    errors.append(f"{where}.optional must be true or false")
                spec: dict[str, Any] = {
                    "id": qid,
                    "question": question,
                    "choices": [],
                    "optional": q.get("optional") is True,
                }
                ch = q.get("choices")
                if isinstance(ch, str):
                    spec["from"] = _one_of(ch, CHOICE_SOURCES, f"{where}.choices", errors)
                elif ch is not None:
                    spec["choices"] = _strings(ch, f"{where}.choices", errors, 8)
                if "placeholder" in q:
                    if isinstance(q["placeholder"], str):
                        spec["placeholder"] = q["placeholder"][:120]
                    else:
                        errors.append(f"{where}.placeholder must be text")
                if qid:
                    ids.add(qid)
                if qid and question:
                    settings["ask"].append(spec)
            if len(asks) > 5:
                errors.append("ask may have at most 5 questions")
    return settings, errors


# ------------------------------------------------------------------ a whole skill
@dataclass
class Checked:
    """A skill that passed the checks: name, description, card settings, files, their
    hash, body size and any warnings.
    """

    name: str
    description: str
    settings: dict[str, Any]
    files: dict[str, bytes]
    sha256: str
    body_chars: int
    problems: list[str] = field(default_factory=list)


def _text(files: dict[str, bytes], path: str, limit: int) -> str | None:
    """A file's text, None when it is missing, or SkillError when it is too big or not
    UTF-8.
    """
    data = files.get(path)
    if data is None:
        return None
    if len(data) > limit:
        raise SkillError([f"{path} is larger than {limit // 1000} KB"])
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SkillError([f"{path} isn't UTF-8 text"]) from exc


def check_skill(files: dict[str, bytes], expected_name: str | None = None) -> Checked:
    """Everything Posterra Code checks before it offers a skill. Raises
    SkillError with every problem found."""
    md = _text(files, "SKILL.md", MAX_SKILL_MD)
    if md is None:
        raise SkillError(["There's no SKILL.md at the top of the skill's folder."])
    meta, body = parse_skill_md(md)
    problems = validate_meta(meta)
    name = unicodedata.normalize("NFKC", meta["name"].strip()) if isinstance(meta.get("name"), str) else ""
    if expected_name and name and name != expected_name:
        problems.append(f"SKILL.md names the skill '{name}', but this is '{expected_name}': the name can't change")
    settings = default_settings(name)
    yml = _text(files, "posterra.yaml", MAX_YAML)
    if yml is not None:
        settings, errs = parse_posterra_yaml(yml, name)
        problems += errs
    if not body:
        problems.append("SKILL.md has no instructions after the front matter")
    if problems:
        raise SkillError(problems)
    return Checked(
        name=name,
        description=str(meta["description"]).strip(),
        settings=settings,
        files=files,
        sha256=digest(files),
        body_chars=len(body),
    )


def clean_groups(groups: list[str]) -> list[str]:
    """Group names trimmed, deduplicated and sorted, or SkillError for too many groups
    or a bad name.
    """
    out = sorted({g.strip().lstrip("/") for g in groups if g and g.strip()})
    if len(out) > MAX_GROUPS:
        raise SkillError([f"A skill can be limited to at most {MAX_GROUPS} groups."])
    bad = [g for g in out if not GROUP_RE.match(g)]
    if bad:
        raise SkillError([f"'{bad[0][:60]}' isn't a group name"])
    return out


def for_groups(skill_groups: list[str] | None, groups: frozenset[str] | set[str] | list[str]) -> bool:
    """Everyone gets a skill with no groups; otherwise members of any of them."""
    wanted = set(skill_groups or [])
    return not wanted or bool(wanted & {str(g).lstrip("/") for g in groups})
