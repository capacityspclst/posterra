"""Title and notes of a Posterra release, from its section of CHANGELOG.md.

Used by the release workflow to create the GitHub release:

    python3 scripts/release_notes.py 0.8.0 title.txt > notes.md
"""

import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parents[1] / "CHANGELOG.md"


def section(text: str, version: str) -> tuple[str, str]:
    """The title and body under `## <version> - <date> · <title>`, up to the next release."""
    match = re.search(rf"^## {re.escape(version)} - [0-9-]+ · ([^\n]+)\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not match:
        raise SystemExit(f"No section for {version} in CHANGELOG.md")
    return match.group(1).strip(), match.group(2).strip()


if __name__ == "__main__":
    title, notes = section(CHANGELOG.read_text(encoding="utf-8"), sys.argv[1])
    Path(sys.argv[2]).write_text(title + "\n", encoding="utf-8")
    print(notes)
