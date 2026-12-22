"""Render a collector destinations overlay with one destination of every type.

Used by scripts/validate_observability.sh so CI checks that what the Platform
API writes is a configuration the pinned collector accepts.

usage: python3 scripts/observability_overlay.py OUT_DIR
writes OUT_DIR/overlay.json and OUT_DIR/overlay.env (shell-quoted KEY=value lines)
"""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "platform-api"))

from posterra_platform import observability as O  # noqa: E402

SAMPLE = {
    "connection_string": "InstrumentationKey=00000000-0000-0000-0000-000000000000;IngestionEndpoint=https://example.com/",
    "realm": "us1",
    "headers": "api-key=example",
}


def sample(f: O.Field) -> str:
    """A sample value for a destination field, good enough for the CI check."""
    if f.options:
        return f.default or f.options[0]
    if f.name in SAMPLE:
        return SAMPLE[f.name]
    if f.kind == "url" or "endpoint" in f.name or f.name.endswith("url"):
        return "https://example.com/otlp"
    return f.default or "example"


def main(out: Path) -> None:
    """Render one destination of every type with sample values and write the collector
    overlay and its environment, so CI can check the collector accepts them.
    """
    dests = [
        O.Dest(
            id=f"ci-{t.type}",
            type=t.type,
            values={f.name: sample(f) for f in t.fields},
            signals=list(t.signals),
        )
        for t in O.TYPES.values()
    ]
    for d in dests:
        O.check(d)
    overlay, env = O.render(dests, True)
    out.mkdir(parents=True, exist_ok=True)
    (out / "overlay.json").write_text(json.dumps(overlay, indent=2))
    (out / "overlay.env").write_text("".join(f"export {k}={shlex.quote(v)}\n" for k, v in env.items()))
    print(f"{len(dests)} destinations, {len(overlay.get('exporters', {}))} exporters")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
