"""Discovery export: a ZIP with the records, a manifest of hashes and the
chain of custody, signed by this Posterra installation.

  records.jsonl   one record per line, with its content and chain hashes
  manifest.json   who, when, matter, criteria, counts, and the SHA-256 of
                  every other file
  custody.json    every discovery action on this matter so far (from the
                  audit log), ending with this export
  manifest.sig    HMAC-SHA256 of manifest.json with a key derived from the
                  installation's encryption key (proves where it came from)
  VERIFY.txt      how to check all of the above
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import zipfile
from datetime import datetime
from typing import Any

from . import __version__
from .db import PromptRecord
from .records import HASH_VERSION, HASHED_FIELDS, _ts, mask_pii, record_dict, verify_record

VERIFY = """How to verify this export
=========================

1. Files: the SHA-256 of records.jsonl and custody.json must equal the values
   under "files" in manifest.json (sha256sum records.jsonl custody.json).

2. Manifest: manifest.sig is HMAC-SHA256(manifest.json) with this Posterra
   installation's export signing key. Ask the Posterra administrators to check it
   with the Platform API (the export id is in the manifest), or recompute it if
   you hold the key.

3. Each record:
   a. content_sha256 = SHA-256 of the canonical JSON of
      {{"v": "{version}", <the fields below>}}, keys sorted, separators
      (",", ":"), UTF-8, timestamps as UTC "YYYY-MM-DDTHH:MM:SS.ffffffZ"
      (empty string if missing). Fields: {fields}.
      This check is skipped for records whose content was purged by retention
      (purged_at is set); their hashes are still those of the original.
   b. chain_sha256 = SHA-256 of (prev_chain_sha256 + content_sha256) as text.
      Every record links to the one recorded just before it in Posterra, so a
      record removed or changed after the fact breaks the chain. The full
      chain is checked in the console (Legal discovery > Integrity).

{redaction}
"""


def signing_key(encryption_key: str) -> bytes:
    """The key used to sign discovery exports, derived from the encryption key."""
    if not encryption_key:
        raise RuntimeError("POSTERRA_ENCRYPTION_KEY is not set")
    return hmac.new(encryption_key.encode(), b"posterra-discovery-export-v1", hashlib.sha256).digest()


def sign(encryption_key: str, data: bytes) -> str:
    """An HMAC-SHA256 signature of the data."""
    return hmac.new(signing_key(encryption_key), data, hashlib.sha256).hexdigest()


def _dump(obj: Any) -> bytes:
    """JSON bytes in a stable order, so the same data always hashes the same."""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, default=str).encode()


def build_export(
    *,
    export_id: str,
    matter: str,
    exported_by: str,
    exported_at: datetime,
    criteria: dict[str, Any],
    records: list[PromptRecord],
    custody: list[dict[str, Any]],
    encryption_key: str,
    redact_pii: bool = False,
) -> tuple[bytes, dict[str, Any]]:
    """Return the ZIP bytes and the manifest."""
    lines = []
    failed: list[str] = []
    for r in records:
        d = record_dict(r)
        v = verify_record(r)
        d["verified_at_export"] = v
        if not (v["link_ok"] and v["content_ok"]):
            failed.append(r.record_id)
        if redact_pii:
            for k in ("prompt", "response", "error", "meta"):
                d[k] = mask_pii(d[k])
            d["redacted_for_export"] = True
        lines.append(json.dumps(d, ensure_ascii=False, sort_keys=True, default=str))
    records_bytes = ("\n".join(lines) + ("\n" if lines else "")).encode()
    custody_bytes = _dump(custody)

    def digest(b: bytes) -> dict[str, Any]:
        """The SHA-256 and size of a file in the export."""
        return {"sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b)}

    manifest = {
        "export_id": export_id,
        "matter": matter,
        "exported_by": exported_by,
        "exported_at": _ts(exported_at),
        "source": f"Posterra Platform API {__version__}",
        "criteria": criteria,
        "record_count": len(records),
        "first_received_at": _ts(min((r.received_at for r in records), default=None)),
        "last_received_at": _ts(max((r.received_at for r in records), default=None)),
        "purged_records": sum(1 for r in records if r.purged_at),
        "records_failing_verification": failed,
        "pii_redacted": redact_pii,
        "hash": {"algorithm": "SHA-256", "record_version": HASH_VERSION, "fields": list(HASHED_FIELDS)},
        "files": {"records.jsonl": digest(records_bytes), "custody.json": digest(custody_bytes)},
        "signature": {"file": "manifest.sig", "algorithm": "HMAC-SHA256"},
    }
    manifest_bytes = _dump(manifest)
    verify_txt = VERIFY.format(
        version=HASH_VERSION,
        fields=", ".join(HASHED_FIELDS),
        redaction=(
            "Note: PII was masked in this export (emails, phone, card and SSN-like numbers), so\n"
            "content_sha256 can't be recomputed from it. Request an unredacted export to verify content."
            if redact_pii
            else ""
        ),
    ).encode()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("records.jsonl", records_bytes)
        z.writestr("custody.json", custody_bytes)
        z.writestr("manifest.json", manifest_bytes)
        z.writestr("manifest.sig", sign(encryption_key, manifest_bytes) + "\n")
        z.writestr("VERIFY.txt", verify_txt)
    manifest["manifest_sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
    return buf.getvalue(), manifest
