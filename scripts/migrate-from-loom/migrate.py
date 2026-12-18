#!/usr/bin/env python3
"""Move a Posterra install from the old `loom` names to the Posterra names (ADR-0025).

Same cluster, in place. Nothing is copied: volumes are re-attached under their
new names in the new namespace, and Keycloak and PostgreSQL rename what they
hold. People keep their accounts, passwords, keys and history. Design and the
evidence behind each step: docs/rename-to-posterra.md.

    python3 migrate.py plan                         # what would happen; changes nothing
    python3 migrate.py run --chart <chart> --yes    # back up, rename, move, install, check
    python3 migrate.py finish --yes                 # after you've checked: remove the old namespace

`run` stops at the first failed step and prints how to undo what it did. The old
namespace and Helm release stay until `finish`, so `helm rollback` still works
until then.

Needs kubectl and helm pointed at the cluster, Python 3.10+ and nothing else.

This file is one of the places ADR-0025 lets keep the old names: it has to
recognise them.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

OLD, NEW = "loom", "posterra"
OLD_ADMIN, NEW_ADMIN = "loom-admin", "posterra-admin"
PROMETHEUS_KEEP_DAYS = 30  # founder's decision: metrics start fresh, old volume kept 30 days

# Columns that are records of what happened, or what people wrote. Never rewritten.
HISTORY_COLUMNS = {
    "audit_events": None,  # the whole table: tamper evidence
    "prompt_records": {"prompt", "response", "search_text", "error"},
    "connector_calls": {"error"},
}


# --------------------------------------------------------------------- names
def rename(name: str) -> str:
    """The new name for an old identifier, by the same rules as the code rename
    (scripts/rename/posterra_rename.py): LOOM, Loom, and loom not after a
    lower-case letter.
    """
    name = name.replace("LOOM", "POSTERRA").replace("Loom", "Posterra")
    return re.sub(r"(?<![a-z])loom", "posterra", name)


def json_keys(text: str) -> str:
    """Rename metadata keys such as "loom_key_id": in JSON text. Values are left alone."""
    return re.sub(r'"loom_([a-z0-9_]+)"(\s*:)', r'"posterra_\1"\2', text)


def exact_names(text: str, names: list[str]) -> str:
    """Rename whole identifiers from a known list (group, role, client and user
    names, service names), never parts of longer words.
    """
    if not names:
        return text
    alt = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.sub(rf"(?<![A-Za-z0-9_-])({alt})(?![A-Za-z0-9_-])", lambda m: rename(m.group(1)), text)


def service_addresses(text: str, services: list[str], namespace: str = OLD) -> str:
    """Rename in-cluster addresses: http://loom-ollama:11434 and
    loom-ollama.loom.svc(.cluster.local).
    """
    for s in sorted(services, key=len, reverse=True):
        text = re.sub(rf"(?<=//){re.escape(s)}(?=[:/.\"]|$)", rename(s), text)
        text = re.sub(rf"(?<![A-Za-z0-9-]){re.escape(s)}\.{namespace}\.svc", f"{rename(s)}.{NEW}.svc", text)
    return text


# ASCII boundaries: Langflow writes edge handles with "œ" as a quote, which \b treats as a letter.
STUDIO_IDS = re.compile(r"(?<![A-Za-z0-9_])Loom(Model|Connector|Knowledge|AgentCall)(Component)?(?![A-Za-z0-9_])")


def studio_flow(flow: dict[str, Any]) -> dict[str, Any]:
    """Rename Posterra's own Studio components inside a saved flow: their types,
    node ids, edge handles and the component code Langflow stores with each node.
    Everything else a builder wrote (prompts, names, notes) is left alone.
    """
    data = flow
    nodes = data.get("nodes") or []
    for node in nodes:
        nd = node.get("data") or {}
        if not STUDIO_IDS.search(str(nd.get("type", ""))):
            continue
        code = ((nd.get("node") or {}).get("template") or {}).get("code") or {}
        if isinstance(code.get("value"), str):
            code["value"] = rename(code["value"])  # our own code: renamed like the repository
    text = json.dumps(data, ensure_ascii=False)  # keep œ as is, or \u0153 would hide the names
    text = STUDIO_IDS.sub(lambda m: "Posterra" + m.group(1) + (m.group(2) or ""), text)
    text = re.sub(r"(?<![A-Za-z0-9_])extra\.loom\.loom_", "extra.posterra.posterra_", text)  # Langflow's module path
    text = re.sub(
        r"(?<![A-Za-z0-9_])LOOM_([A-Z0-9_]+)", r"POSTERRA_\1", text
    )  # global variable names (LOOM_GATEWAY_KEY)
    return json.loads(text)


def secret_data(data: dict[str, str]) -> dict[str, str]:
    """A Secret's data under the new key names (loom-admin-password ->
    posterra-admin-password). Values are copied as they are, so no password changes.
    """
    return {rename(k): v for k, v in data.items()}


def values_text(text: str) -> str:
    """Helm values under the new names: settings, group names, hostnames such as
    console.loom.localtest.me, Secret names.
    """
    return rename(text)


# ------------------------------------------------------------------ plumbing
@dataclass
class Ctx:
    old_ns: str = OLD
    new_ns: str = NEW
    old_release: str = OLD
    new_release: str = NEW
    chart: str = ""
    backup: Path = field(default_factory=lambda: Path.home() / f"posterra-migration-{dt.datetime.now():%Y%m%d-%H%M%S}")
    dry: bool = True
    done: list[str] = field(default_factory=list)  # steps finished, for the undo advice


def sh(args: list[str], *, input: str | None = None, check: bool = True, quiet: bool = False) -> str:
    """Run a command and return its output. Raises with the command's own error."""
    r = subprocess.run(args, input=input, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{shlex.join(args)} failed:\n{(r.stderr or r.stdout).strip()[:2000]}")
    if not quiet and r.stderr.strip() and r.returncode != 0:
        print(r.stderr.strip(), file=sys.stderr)
    return r.stdout


def kubectl(ctx: Ctx, ns: str, *args: str, input: str | None = None, check: bool = True) -> str:
    return sh(["kubectl", "-n", ns, *args], input=input, check=check)


def step(ctx: Ctx, title: str) -> bool:
    """Announce a step. Returns False in plan mode (the caller then only describes it)."""
    print(f"\n== {title}")
    return not ctx.dry


def psql(ctx: Ctx, db: str, sql: str) -> str:
    """Run SQL as the PostgreSQL superuser inside the old install's database pod."""
    return kubectl(
        ctx,
        ctx.old_ns,
        "exec",
        "-i",
        f"{ctx.old_release}-postgres-0",
        "--",
        "sh",
        "-c",
        f'psql -v ON_ERROR_STOP=1 -U "${{POSTGRES_USER:-postgres}}" -d {db} -At',
        input=sql,
    )


def secret(ctx: Ctx, ns: str, name: str) -> dict[str, str]:
    """A Secret's data (base64 values), or {} when it doesn't exist."""
    out = kubectl(ctx, ns, "get", "secret", name, "-o", "json", check=False)
    return json.loads(out).get("data", {}) if out.strip() else {}


def b64d(v: str) -> str:
    return base64.b64decode(v).decode()


# ------------------------------------------------------------------- steps
def preflight(ctx: Ctx) -> None:
    step(ctx, "Check the cluster")
    for tool in ("kubectl", "helm"):
        sh([tool, "version", "--client"] if tool == "kubectl" else [tool, "version"], quiet=True)
    releases = json.loads(sh(["helm", "list", "-n", ctx.old_ns, "-o", "json"]))
    found = [r for r in releases if r["name"] == ctx.old_release]
    if not found:
        raise RuntimeError(f"no Helm release {ctx.old_release} in namespace {ctx.old_ns}")
    print(f"   found Helm release {ctx.old_release} in namespace {ctx.old_ns}: {found[0]['chart']}")
    if sh(["kubectl", "get", "ns", ctx.new_ns, "--ignore-not-found"]).strip():
        raise RuntimeError(f"namespace {ctx.new_ns} already exists; this migration creates it")
    if not ctx.dry and not ctx.chart:
        raise RuntimeError("give --chart: the Posterra chart to install (a path or oci://…/charts/posterra)")


def back_up(ctx: Ctx) -> None:
    if not step(ctx, f"Back up to {ctx.backup} (only you can read it)"):
        print("   pg_dumpall (every database, Keycloak's included), every Secret and the Helm values")
        return
    ctx.backup.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(ctx.backup, 0o700)
    dump = kubectl(
        ctx,
        ctx.old_ns,
        "exec",
        f"{ctx.old_release}-postgres-0",
        "--",
        "sh",
        "-c",
        'pg_dumpall -U "${POSTGRES_USER:-postgres}"',
    )
    (ctx.backup / "pg_dumpall.sql").write_text(dump)
    (ctx.backup / "secrets.json").write_text(kubectl(ctx, ctx.old_ns, "get", "secret", "-o", "json"))
    (ctx.backup / "values.yaml").write_text(sh(["helm", "-n", ctx.old_ns, "get", "values", ctx.old_release]))
    for f in ctx.backup.iterdir():
        os.chmod(f, 0o600)
    print(f"   {len(dump) // 1_000_000} MB of databases, secrets and values saved")
    ctx.done.append("backup")


KC_RENAME = r"""
import json, os, sys, httpx
url, realm, new = os.environ["KC"], os.environ["OLD_REALM"], os.environ["NEW_REALM"]
c = httpx.Client(base_url=url, timeout=60)
tok = c.post("/realms/master/protocol/openid-connect/token", data={"grant_type": "password",
      "client_id": "admin-cli", "username": os.environ["KC_USER"], "password": os.environ["KC_PASSWORD"]})
tok.raise_for_status()
H = {"Authorization": "Bearer " + tok.json()["access_token"]}
def ok(r):
    if r.status_code >= 300: sys.exit(f"{r.request.method} {r.request.url.path}: {r.status_code} {r.text[:300]}")
    return r
import re
def ren(n): return json.loads(os.environ["MAP"]).get(n, n)
def ren_url(u):  # hostnames such as console.loom.localtest.me
    return re.sub(r"(?<![a-z])loom", "posterra", u.replace("Loom", "Posterra"))
R = f"/admin/realms/{realm}"
out = {"groups": [], "roles": [], "clients": [], "users": []}
for cl in ok(c.get(f"{R}/clients", headers=H)).json():
    body = dict(cl)
    body["clientId"] = ren(cl["clientId"])
    for k in ("redirectUris", "webOrigins"):
        body[k] = [ren_url(u) for u in cl.get(k) or []]
    if body != cl:
        ok(c.put(f"{R}/clients/{cl['id']}", headers=H, json=body))
        out["clients"].append(cl["clientId"])
for role in ok(c.get(f"{R}/roles", headers=H)).json():
    if ren(role["name"]) != role["name"]:
        ok(c.put(f"{R}/roles-by-id/{role['id']}", headers=H, json={**role, "name": ren(role["name"])}))
        out["roles"].append(role["name"])
for g in ok(c.get(f"{R}/groups", headers=H, params={"max": 1000})).json():
    if ren(g["name"]) != g["name"]:
        full = ok(c.get(f"{R}/groups/{g['id']}", headers=H)).json()
        ok(c.put(f"{R}/groups/{g['id']}", headers=H, json={**full, "name": ren(g["name"])}))
        out["groups"].append(g["name"])
mappers = ok(c.get(f"{R}/clients", headers=H)).json()
for cl in mappers:
    for m in cl.get("protocolMappers") or []:
        cfg = dict(m.get("config") or {})
        new_cfg = {k: ren(v) if isinstance(v, str) else v for k, v in cfg.items()}
        if new_cfg != cfg:
            path = f"{R}/clients/{cl['id']}/protocol-mappers/models/{m['id']}"
            ok(c.put(path, headers=H, json={**m, "config": new_cfg}))
realm_rep = ok(c.get(R, headers=H)).json()
ok(c.put(R, headers=H, json={"editUsernameAllowed": True}))
try:
    for u in ok(c.get(f"{R}/users", headers=H, params={"max": 100000, "briefRepresentation": "false"})).json():
        if ren(u["username"]) != u["username"]:
            ok(c.put(f"{R}/users/{u['id']}", headers=H, json={**u, "username": ren(u["username"])}))
            out["users"].append(u["username"])
finally:
    ok(c.put(R, headers=H, json={"editUsernameAllowed": bool(realm_rep.get("editUsernameAllowed"))}))
ok(c.put(R, headers=H, json={"realm": new}))
print(json.dumps(out))
"""


def keycloak_names(ctx: Ctx) -> list[str]:
    """Every old name Keycloak holds that the migration renames (for the data step)."""
    names = [OLD_ADMIN, f"{OLD}-builder", "service-account-loom-platform-api", "default-roles-loom"]
    for g in ("viewers", "builders", "workspace-owners", "reviewers", "platform-admins", "compliance-officers"):
        names.append(f"{OLD}-{g}")
    for r in ("viewer", "builder", "workspace-owner", "reviewer", "platform-admin", "compliance"):
        names.append(f"{OLD}-{r}")
    for c in ("oauth2-proxy", "platform-api", "langfuse"):
        names.append(f"{OLD}-{c}")
    return names


def keycloak(ctx: Ctx) -> None:
    if not step(ctx, f"Rename in Keycloak: realm {OLD} -> {NEW}, clients, roles, groups, {OLD_ADMIN} -> {NEW_ADMIN}"):
        print("   in place, through Keycloak's admin API: passwords, client secrets and ids stay")
        return
    s = secret(ctx, ctx.old_ns, f"{ctx.old_release}-secrets")
    names = keycloak_names(ctx)
    mapping = {n: rename(n) for n in names}
    # redirect URIs and the group-paths claim name carry the old name too
    mapping.update({"loom_group_paths": "posterra_group_paths"})
    env = {
        "KC": f"http://{ctx.old_release}-keycloak:8080",
        "OLD_REALM": OLD,
        "NEW_REALM": NEW,
        "KC_USER": "kcadmin",
        "KC_PASSWORD": b64d(s["keycloak-admin-password"]),
        "MAP": json.dumps(mapping),
    }
    # The Platform API's image has Python and httpx, and can reach Keycloak inside the namespace.
    args = ["exec", "-i", f"deploy/{ctx.old_release}-platform-api", "-c", "platform-api", "--", "env"]
    args += [f"{k}={v}" for k, v in env.items()] + ["python", "-"]
    out = kubectl(ctx, ctx.old_ns, *args, input=KC_RENAME)
    print("   renamed:", out.strip().splitlines()[-1])
    ctx.done.append("keycloak")


def stop_old(ctx: Ctx, keep: tuple[str, ...] = ()) -> None:
    """Scale the old release to zero, except the workloads named in keep."""
    for kind in ("deployment", "statefulset"):
        for name in kubectl(ctx, ctx.old_ns, "get", kind, "-o", "name").split():
            if not any(name.endswith(f"/{ctx.old_release}-{k}") for k in keep):
                kubectl(ctx, ctx.old_ns, "scale", name, "--replicas=0")
    for kind in ("deployment", "statefulset"):
        for name in kubectl(ctx, ctx.old_ns, "get", kind, "-o", "name").split():
            if not any(name.endswith(f"/{ctx.old_release}-{k}") for k in keep):
                kubectl(ctx, ctx.old_ns, "rollout", "status", name, "--timeout=10m", check=False)
    kubectl(
        ctx,
        ctx.old_ns,
        "wait",
        "--for=delete",
        "pod",
        "-l",
        "app.kubernetes.io/component!=postgres",
        "--timeout=10m",
        check=False,
    )


def platform_columns(ctx: Ctx, db: str) -> list[tuple[str, str]]:
    """The Platform database's text and JSON columns that aren't history."""
    rows = psql(
        ctx,
        db,
        """select table_name, column_name from information_schema.columns
        where table_schema = 'public' and data_type in ('text', 'character varying', 'json', 'jsonb');""",
    )
    out = []
    for line in rows.splitlines():
        t, c = line.split("|")
        hist = HISTORY_COLUMNS.get(t, set())
        if t in HISTORY_COLUMNS and (hist is None or c in hist):
            continue
        out.append((t, c))
    return out


def database(ctx: Ctx) -> None:
    if not step(ctx, "Rename in PostgreSQL"):
        print(f"   database and role {OLD}_platform -> {NEW}_platform (SCRAM passwords survive a rename)")
        print(f"   column prompt_records.{OLD}_key_id; group, role and user names and in-cluster addresses")
        print("   in configuration columns; metadata keys in the gateway's keys, spend logs and models;")
        print("   Posterra's own components in Studio flows. Audit trail, prompts and responses untouched.")
        return
    stop_old(ctx, keep=("postgres",))
    ctx.done.append("stopped")
    names = keycloak_names(ctx)
    services = kubectl(ctx, ctx.old_ns, "get", "svc", "-o", "jsonpath={.items[*].metadata.name}").split()
    psql(
        ctx,
        "postgres",
        f"""
        select pg_terminate_backend(pid) from pg_stat_activity where datname = '{OLD}_platform';
        alter database {OLD}_platform rename to {NEW}_platform;
        alter role {OLD}_platform rename to {NEW}_platform;""",
    )
    db = f"{NEW}_platform"
    psql(
        ctx,
        db,
        f"""
        do $$ begin
          if exists (select 1 from information_schema.columns
                     where table_name = 'prompt_records' and column_name = '{OLD}_key_id') then
            alter table prompt_records rename column {OLD}_key_id to {NEW}_key_id;
          end if;
        end $$;""",
    )
    # Configuration data: whole old names, in-cluster addresses, metadata keys.
    psql(ctx, db, _platform_sql(ctx, db, names, services))
    psql(ctx, "litellm", _litellm_sql())
    _langflow(ctx)
    ctx.done.append("database")


def _platform_sql(ctx: Ctx, db: str, names: list[str], services: list[str]) -> str:
    """UPDATE statements for configuration columns, built here (in Python, with the
    same rules as the unit tests) and sent as literal values: each row is read,
    renamed and written back only if it changed.
    """
    rows_sql = []
    for t, c in platform_columns(ctx, db):
        # Pull the rows that mention the old name at all; rename them here.
        out = psql(
            ctx,
            db,
            f'''select json_build_object('id', ctid::text, 'v', "{c}"::text)
            from "{t}" where "{c}"::text ilike '%{OLD}%';''',
        )
        for line in out.splitlines():
            row = json.loads(line)
            v = row["v"]
            new = json_keys(service_addresses(exact_names(v, names), services))
            if new != v:
                if "$posterra$" in new:
                    raise RuntimeError(f"{t}.{c} holds the text $posterra$; rename that row by hand")
                rows_sql.append(
                    f'update "{t}" set "{c}" = $posterra${new}$posterra$::{_coltype(ctx, db, t, c)} '
                    f"where ctid = '{row['id']}';"
                )
    return "begin;\n" + "\n".join(rows_sql) + "\ncommit;\n"


_TYPES: dict[tuple[str, str], str] = {}


def _coltype(ctx: Ctx, db: str, t: str, c: str) -> str:
    """A column's SQL type, for casting the renamed text back."""
    if (t, c) not in _TYPES:
        _TYPES[(t, c)] = psql(
            ctx,
            db,
            f"""select case when data_type in ('json','jsonb') then data_type
            else 'text' end from information_schema.columns where table_name = '{t}' and column_name = '{c}';""",
        ).strip()
    return _TYPES[(t, c)]


def _litellm_sql() -> str:
    """Rename metadata keys in the gateway's tables (JSON keys only, values untouched)."""
    key = r'"loom_([a-z0-9_]+)"(\s*:)'
    rep = r'"posterra_\1"\2'
    stmts = ["begin;"]
    for table, col in (
        ("LiteLLM_VerificationToken", "metadata"),
        ("LiteLLM_SpendLogs", "metadata"),
        ("LiteLLM_ProxyModelTable", "model_info"),
        ("LiteLLM_TeamTable", "metadata"),
    ):
        stmts.append(
            f'update "{table}" set "{col}" = regexp_replace("{col}"::text, $re${key}$re$, $re${rep}$re$, \'g\')::jsonb '
            f'where "{col}"::text like \'%"loom\\_%\';'
        )
    stmts.append("commit;")
    return "\n".join(stmts)


def _langflow(ctx: Ctx) -> None:
    """Rename Posterra's components in every saved Studio flow."""
    out = psql(
        ctx,
        "langflow",
        """select json_build_object('id', id::text, 'data', data)
        from flow where data::text like '%Loom%';""",
    )
    stmts = ["begin;"]
    for line in out.splitlines():
        row = json.loads(line)
        new = json.dumps(studio_flow(row["data"]))
        stmts.append(f"update flow set data = $posterra${new}$posterra$::json where id = '{row['id']}';")
    # Global variables (one LOOM_GATEWAY_KEY and _URL per Studio user); values are encrypted and stay.
    stmts.append("update variable set name = 'POSTERRA_' || substr(name, 6) where name like 'LOOM\\_%';")
    stmts.append("commit;")
    psql(ctx, "langflow", "\n".join(stmts))
    print(f"   {len(stmts) - 2} Studio flows renamed")


def volumes(ctx: Ctx) -> None:
    if not step(ctx, f"Move the volumes to namespace {ctx.new_ns} (re-attached, not copied)"):
        print(f"   Prometheus starts fresh; its old volume is kept, unattached, for {PROMETHEUS_KEEP_DAYS} days")
        return
    stop_old(ctx)
    sh(["kubectl", "create", "namespace", ctx.new_ns])
    delete_after = (dt.date.today() + dt.timedelta(days=PROMETHEUS_KEEP_DAYS)).isoformat()
    claims = json.loads(kubectl(ctx, ctx.old_ns, "get", "pvc", "-o", "json"))["items"]
    for pvc in claims:
        old_name, pv = pvc["metadata"]["name"], pvc["spec"]["volumeName"]
        sh(["kubectl", "patch", "pv", pv, "-p", '{"spec":{"persistentVolumeReclaimPolicy":"Retain"}}'])
        if "prometheus" in old_name:
            sh(
                [
                    "kubectl",
                    "label",
                    "pv",
                    pv,
                    f"posterra.io/delete-after={delete_after}",
                    "posterra.io/was=old-prometheus-metrics",
                    "--overwrite",
                ]
            )
            kubectl(ctx, ctx.old_ns, "delete", "pvc", old_name, "--wait=true")
            print(f"   kept {pv} (old metrics) until {delete_after}")
            continue
        kubectl(ctx, ctx.old_ns, "delete", "pvc", old_name, "--wait=true")
        sh(["kubectl", "patch", "pv", pv, "--type", "json", "-p", '[{"op":"remove","path":"/spec/claimRef"}]'])
        new_name = rename(old_name)
        spec = {
            k: pvc["spec"][k]
            for k in ("accessModes", "resources", "storageClassName", "volumeMode")
            if k in pvc["spec"]
        }
        body = {
            "apiVersion": "v1",
            "kind": "PersistentVolumeClaim",
            "metadata": {
                "name": new_name,
                "namespace": ctx.new_ns,
                "labels": {"app.kubernetes.io/managed-by": "Helm"},
                "annotations": {
                    "meta.helm.sh/release-name": ctx.new_release,
                    "meta.helm.sh/release-namespace": ctx.new_ns,
                },
            },
            "spec": {**spec, "volumeName": pv},
        }
        kubectl(ctx, ctx.new_ns, "apply", "-f", "-", input=json.dumps(body))
        print(f"   {ctx.old_ns}/{old_name} -> {ctx.new_ns}/{new_name}")
    ctx.done.append("volumes")


def secrets(ctx: Ctx) -> None:
    if not step(ctx, "Copy the Secrets under their new names"):
        print(f"   {OLD}-secrets -> {NEW}-secrets with renamed keys; TLS and CA Secrets; values unchanged")
        return
    items = json.loads(kubectl(ctx, ctx.old_ns, "get", "secret", "-o", "json"))["items"]
    for s in items:
        name = s["metadata"]["name"]
        if s.get("type") == "helm.sh/release.v1" or name.startswith("sh.helm.") or name == "default-token":
            continue
        new_name = rename(name)
        body = {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": s.get("type", "Opaque"),
            "metadata": {
                "name": new_name,
                "namespace": ctx.new_ns,
                "labels": {"app.kubernetes.io/managed-by": "Helm"},
                "annotations": {
                    "meta.helm.sh/release-name": ctx.new_release,
                    "meta.helm.sh/release-namespace": ctx.new_ns,
                },
            },
            "data": secret_data(s.get("data") or {}) if name == f"{ctx.old_release}-secrets" else (s.get("data") or {}),
        }
        kubectl(ctx, ctx.new_ns, "apply", "-f", "-", input=json.dumps(body))
        print(f"   {name} -> {new_name}")
    ctx.done.append("secrets")


def install(ctx: Ctx) -> None:
    if not step(ctx, f"Install Helm release {ctx.new_release} in namespace {ctx.new_ns}"):
        print("   with the old release's values under the new names")
        return
    values = values_text((ctx.backup / "values.yaml").read_text())
    vf = ctx.backup / "values-posterra.yaml"
    vf.write_text(values)
    os.chmod(vf, 0o600)
    sh(["helm", "install", ctx.new_release, ctx.chart, "-n", ctx.new_ns, "-f", str(vf), "--wait", "--timeout", "30m"])
    ctx.done.append("installed")


GATEWAY_REPOINT = r"""
import json, os, sys, httpx
c = httpx.Client(base_url=os.environ["GW"], headers={"Authorization": "Bearer " + os.environ["MK"]}, timeout=60)
services = json.loads(os.environ["SERVICES"])
moved = 0
for m in c.get("/model/info").json().get("data", []):
    p = m.get("litellm_params") or {}
    base = p.get("api_base") or ""
    new = base
    for old, newname in services.items():
        new = new.replace(f"//{old}:", f"//{newname}:").replace(f"//{old}/", f"//{newname}/")
    if new != base:
        r = c.post("/model/update", json={"model_id": m["model_info"]["id"], "litellm_params": {"api_base": new}})
        if r.status_code >= 300: sys.exit(f"model {m.get('model_name')}: {r.status_code} {r.text[:200]}")
        moved += 1
print(moved)
"""


def gateway(ctx: Ctx) -> None:
    if not step(ctx, "Point gateway models at the renamed services"):
        print("   through the gateway's own API (it keeps model addresses encrypted)")
        return
    services = {s: rename(s) for s in json.loads((ctx.backup / "services.json").read_text())}
    mk = b64d(secret(ctx, ctx.new_ns, f"{ctx.new_release}-secrets")["litellm-master-key"])
    args = [
        "exec",
        "-i",
        f"deploy/{ctx.new_release}-platform-api",
        "-c",
        "platform-api",
        "--",
        "env",
        f"GW=http://{ctx.new_release}-litellm:4000",
        f"MK={mk}",
        f"SERVICES={json.dumps(services)}",
        "python",
        "-",
    ]
    n = kubectl(ctx, ctx.new_ns, *args, input=GATEWAY_REPOINT).strip()
    print(f"   {n} models re-pointed")


def check(ctx: Ctx) -> None:
    if not step(ctx, "Check the new install"):
        print("   helm test (sign-in, builder, gateway, model call), then counts: users, keys, flows, records")
        return
    sh(["helm", "test", ctx.new_release, "-n", ctx.new_ns, "--timeout", "15m"])
    print("   helm test passed")
    print("\nThe new install is up. Sign in once (the address of the sign-in changed), check your")
    print(f"agents and keys, then run:  python3 {sys.argv[0]} finish --yes")


def undo_advice(ctx: Ctx) -> None:
    print("\nStopped. What was done:", ", ".join(ctx.done) or "nothing")
    print(f"Backup: {ctx.backup}")
    if "volumes" in ctx.done:
        print(
            f"- Volumes: delete the claims in {ctx.new_ns}, remove each volume's claimRef and re-create the old claims"
        )
        print("  with the same volumeName (the volumes are set to Retain, so nothing was lost).")
    if "database" in ctx.done:
        print(f"- PostgreSQL: rename {NEW}_platform back, or restore pg_dumpall.sql from the backup.")
    if "keycloak" in ctx.done:
        print(f"- Keycloak: rename realm {NEW} back to {OLD} in its admin console (or restore the backup).")
    if "stopped" in ctx.done:
        print(f"- Then: helm rollback {ctx.old_release} -n {ctx.old_ns} (scales everything back up).")


def finish(ctx: Ctx) -> None:
    step(ctx, f"Remove the old release and namespace {ctx.old_ns}")
    if ctx.dry:
        print("   only after you've checked the new install; volumes now belong to the new namespace")
        return
    sh(["helm", "uninstall", ctx.old_release, "-n", ctx.old_ns], check=False)
    sh(["kubectl", "delete", "namespace", ctx.old_ns, "--wait=true", "--timeout=10m"])
    print("   removed. Old metrics volume: see `kubectl get pv -l posterra.io/was=old-prometheus-metrics`.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["plan", "run", "finish"])
    ap.add_argument("--chart", default="", help="the Posterra chart to install (path or oci://…/charts/posterra)")
    ap.add_argument("--yes", action="store_true", help="really do it (run and finish ask for this)")
    a = ap.parse_args()
    ctx = Ctx(chart=a.chart, dry=(a.command == "plan" or not a.yes))
    if a.command in ("run", "finish") and not a.yes:
        print("(add --yes to really do this; showing the plan)")
    try:
        if a.command == "finish":
            finish(ctx)
            return
        preflight(ctx)
        if not ctx.dry:
            ctx.backup.mkdir(mode=0o700, parents=True, exist_ok=True)
            svc = kubectl(ctx, ctx.old_ns, "get", "svc", "-o", "jsonpath={.items[*].metadata.name}").split()
            (ctx.backup / "services.json").write_text(json.dumps(svc))
        back_up(ctx)
        keycloak(ctx)
        database(ctx)
        volumes(ctx)
        secrets(ctx)
        install(ctx)
        gateway(ctx)
        check(ctx)
    except (RuntimeError, KeyError, subprocess.SubprocessError) as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        undo_advice(ctx)
        sys.exit(1)


if __name__ == "__main__":
    main()
