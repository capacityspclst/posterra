"""deploy/get-posterra.sh: the one-command install refuses anything it can't check.

A local web server stands in for GitHub releases, and a stand-in cosign records
how the script asked it to check the signature (the real check needs a release
signed by the release workflow, which the install test covers after each tag).
"""

import hashlib
import http.server
import os
import re
import subprocess
import tarfile
import threading
from functools import partial
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "get-posterra.sh"
VERSION = "9.9.9"
ARCHIVE = f"posterra-{VERSION}.tar.gz"

FAKE_INSTALLER = """#!/usr/bin/env bash
printf 'ran in %s with target %s\\n' "$PWD" "${POSTERRA_TARGET:-}" > "$RESULT"
"""

FAKE_COSIGN = """#!/usr/bin/env bash
printf '%s\\n' "$@" > "$COSIGN_ARGS"
exit "${COSIGN_EXIT:-0}"
"""


@pytest.fixture
def release(tmp_path):
    """A release folder served over HTTP: archive, signature bundle and checksums."""
    src = tmp_path / "src" / f"posterra-{VERSION}"
    (src / "deploy").mkdir(parents=True)
    installer = src / "deploy" / "install.sh"
    installer.write_text(FAKE_INSTALLER)
    installer.chmod(0o755)

    served = tmp_path / "served" / f"v{VERSION}"
    served.mkdir(parents=True)
    with tarfile.open(served / ARCHIVE, "w:gz") as tar:
        tar.add(src, arcname=f"posterra-{VERSION}")
    (served / f"{ARCHIVE}.sigstore.json").write_text("{}")
    digest = hashlib.sha256((served / ARCHIVE).read_bytes()).hexdigest()
    (served / "SHA256SUMS").write_text(f"{digest}  {ARCHIVE}\n")

    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path / "served"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    handler.log_message = lambda *a: None
    threading.Thread(target=server.serve_forever, daemon=True).start()

    cosign = tmp_path / "cosign"
    cosign.write_text(FAKE_COSIGN)
    cosign.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    yield {
        "served": served,
        "work": work,
        "result": tmp_path / "result",
        "cosign_args": tmp_path / "cosign-args",
        "env": {
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "POSTERRA_DOWNLOAD_URL": f"http://127.0.0.1:{server.server_port}",
            "POSTERRA_COSIGN": str(cosign),
            "RESULT": str(tmp_path / "result"),
            "COSIGN_ARGS": str(tmp_path / "cosign-args"),
            "POSTERRA_TARGET": "vm",
        },
    }
    server.shutdown()


def run(release, *args, script=SCRIPT, **env):
    return subprocess.run(
        ["bash", str(script), *args],
        cwd=release["work"],
        env={**release["env"], **env},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_checked_release_is_unpacked_and_installed(release):
    out = run(release, POSTERRA_VERSION=VERSION)
    assert out.returncode == 0, out.stderr
    # Unpacked into posterra-<version>, and run from where the command was run.
    assert (release["work"] / f"posterra-{VERSION}" / "deploy" / "install.sh").is_file()
    assert release["result"].read_text() == f"ran in {release['work']} with target vm\n"
    args = release["cosign_args"].read_text().splitlines()
    assert args[0] == "verify-blob"
    assert args[args.index("--certificate-identity") + 1] == (
        f"https://github.com/capacityspclst/posterra/.github/workflows/release.yml@refs/tags/v{VERSION}"
    )
    assert args[args.index("--certificate-oidc-issuer") + 1] == "https://token.actions.githubusercontent.com"
    assert args[args.index("--bundle") + 1].endswith(f"{ARCHIVE}.sigstore.json")


def test_changed_archive_is_refused_before_anything_runs(release):
    (release["served"] / "SHA256SUMS").write_text(f"{'0' * 64}  {ARCHIVE}\n")
    out = run(release, POSTERRA_VERSION=VERSION)
    assert out.returncode != 0
    assert "doesn't match the release's checksum" in out.stderr
    assert not release["cosign_args"].exists()
    assert not release["result"].exists()
    assert not (release["work"] / f"posterra-{VERSION}").exists()


def test_bad_signature_is_refused_and_nothing_is_unpacked(release):
    out = run(release, POSTERRA_VERSION=VERSION, COSIGN_EXIT="1")
    assert out.returncode != 0
    assert "isn't signed by Posterra's release workflow for v9.9.9" in out.stderr
    assert not release["result"].exists()
    assert not (release["work"] / f"posterra-{VERSION}").exists()


def test_download_only_unpacks_without_installing(release):
    out = run(release, "--download-only", POSTERRA_VERSION=VERSION)
    assert out.returncode == 0, out.stderr
    assert (release["work"] / f"posterra-{VERSION}" / "deploy" / "install.sh").is_file()
    assert not release["result"].exists()


def test_a_copy_attached_to_a_release_installs_that_release(release, tmp_path):
    # The release workflow stamps the version with this exact substitution.
    text = SCRIPT.read_text()
    assert len(re.findall(r'^release=""$', text, flags=re.M)) == 1
    stamped = tmp_path / "get-posterra.sh"
    stamped.write_text(re.sub(r'^release=""$', f'release="{VERSION}"', text, flags=re.M))
    out = run(release, script=stamped)
    assert out.returncode == 0, out.stderr
    assert f"Downloading Posterra {VERSION}." in out.stderr


def test_a_folder_that_isnt_a_release_is_left_alone(release):
    (release["work"] / f"posterra-{VERSION}").mkdir()
    (release["work"] / f"posterra-{VERSION}" / "notes.txt").write_text("mine")
    out = run(release, POSTERRA_VERSION=VERSION)
    assert out.returncode != 0
    assert "isn't a Posterra release" in out.stderr
    assert (release["work"] / f"posterra-{VERSION}" / "notes.txt").read_text() == "mine"
