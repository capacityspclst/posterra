#!/usr/bin/env python3
"""Rename every `loom` identifier in the repository to `posterra` (ADR-0025).

Run from the repository root, on a clean tree:

    python3 scripts/rename/posterra_rename.py            # rewrite files and paths
    python3 scripts/rename/posterra_rename.py --check    # list what is left, change nothing

It is mechanical and repeatable, so it can be run again on a newer base (for
example the 0.7.2 tag) instead of rebasing a 250-file diff. Hand-made follow-ups
(compatibility with names already issued, such as `loom_ingest_` tokens) are
separate commits after it; see docs/rename-to-posterra.md.

What it keeps, as ADR-0025 allows: ADR-0021 and ADR-0025 (and the rename's own
record, docs/rename-to-posterra.md), the release notes of
versions that shipped under the old names, and the migration that moves an
install from the old names (scripts/migrate-to-posterra/), which must recognise
them. This script is in that set too.

Rules, by letter case, so that words such as "bloom" are left alone:
- LOOM  -> POSTERRA   (settings such as LOOM_DATABASE_URL)
- Loom  -> Posterra   (classes, alert names, headers such as X-Loom-Trace-Id)
- loom  -> posterra   unless a lower-case letter comes right before it
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

KEEP_FILES = {
    "docs/adr/0021-rename-to-posterra.md",
    "docs/adr/0025-easy-start-and-posterra-everywhere.md",
    "docs/rename-to-posterra.md",  # the rename's own record: its tables name both sides
}
KEEP_DIRS = ("scripts/rename/", "scripts/migrate-to-posterra/")
CHANGELOG = "CHANGELOG.md"

UPPER = re.compile(r"LOOM")
TITLE = re.compile(r"Loom")
LOWER = re.compile(r"(?<![a-z])loom")


def rename_text(text: str) -> str:
    """Apply the three case rules to a piece of text."""
    text = UPPER.sub("POSTERRA", text)
    text = TITLE.sub("Posterra", text)
    return LOWER.sub("posterra", text)


def changelog(text: str) -> str:
    """Rename only what's above the first released version, and keep the intro's
    'called Loom up to 0.4.0', which is history.
    """
    m = re.search(r"^## \d", text, re.M)
    head, released = (text[: m.start()], text[m.start() :]) if m else (text, "")
    lines = []
    for line in head.splitlines(keepends=True):
        lines.append(line if "called Loom up to" in line else rename_text(line))
    return "".join(lines) + released


def tracked() -> list[str]:
    """Every file git tracks."""
    return subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True, text=True).stdout.split("\0")[:-1]


def kept(path: str) -> bool:
    """Files the rename must not change."""
    return path in KEEP_FILES or path.startswith(KEEP_DIRS)


def rewrite_contents(paths: list[str], check: bool) -> int:
    """Rewrite file contents. Returns how many files changed (or would change)."""
    changed = 0
    for p in paths:
        if kept(p):
            continue
        f = Path(p)
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue  # binary files (images, fonts) carry no identifiers
        new = changelog(text) if p == CHANGELOG else rename_text(text)
        if new != text:
            changed += 1
            if check:
                n = len(UPPER.findall(text)) + len(TITLE.findall(text)) + len(LOWER.findall(text))
                print(f"{n:5d}  {p}")
            else:
                f.write_text(new, encoding="utf-8")
    return changed


def rename_paths(paths: list[str], check: bool) -> int:
    """git mv every file whose path names loom. Returns how many moved."""
    moved = 0
    for p in paths:
        if kept(p):
            continue
        new = rename_text(p)
        if new != p:
            moved += 1
            if check:
                print(f"  mv  {p} -> {new}")
            else:
                Path(new).parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["git", "mv", p, new], check=True)
    return moved


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="list what would change; change nothing")
    args = ap.parse_args()
    if not Path(".git").exists():
        sys.exit("run from the repository root")
    paths = tracked()
    n_files = rewrite_contents(paths, args.check)
    n_moved = rename_paths(tracked() if not args.check else paths, args.check)
    verb = "would change" if args.check else "changed"
    print(f"{verb} {n_files} files, {'would move' if args.check else 'moved'} {n_moved} paths")
    if args.check and (n_files or n_moved):
        sys.exit(1)


if __name__ == "__main__":
    main()
