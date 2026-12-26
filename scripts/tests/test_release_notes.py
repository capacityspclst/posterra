"""scripts/release_notes.py: the GitHub release gets one version's title and notes."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("release_notes", Path(__file__).resolve().parents[1] / "release_notes.py")
release_notes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_notes)

CHANGELOG = """# Changelog

## Unreleased

- Something new.

## 0.8.0 - 2026-12-30 · Easy start

A summary.

### Added

- **One command.** It installs.

## 0.7.2 - 2026-12-21 · Tested on a real install

Older notes.
"""


def test_one_versions_title_and_notes():
    title, notes = release_notes.section(CHANGELOG, "0.8.0")
    assert title == "Easy start"
    assert notes == "A summary.\n\n### Added\n\n- **One command.** It installs."


def test_the_last_section_runs_to_the_end():
    assert release_notes.section(CHANGELOG, "0.7.2") == ("Tested on a real install", "Older notes.")


def test_a_missing_version_stops_the_release():
    with pytest.raises(SystemExit, match="No section for 0.9.0"):
        release_notes.section(CHANGELOG, "0.9.0")


def test_every_release_in_the_real_changelog_has_a_title_and_notes():
    text = release_notes.CHANGELOG.read_text(encoding="utf-8")
    for version in ("0.7.2", "0.7.1", "0.7.0"):
        title, notes = release_notes.section(text, version)
        assert title and "\n" not in title
        assert notes and "\n## " not in notes
