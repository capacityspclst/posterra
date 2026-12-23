#!/usr/bin/env python3
"""Move a Posterra install from the old `loom` names to the Posterra names (ADR-0025).

Same cluster, in place. Nothing is copied: volumes are re-attached under their
new names in the new namespace, and Keycloak and PostgreSQL rename what they
hold. People keep their accounts, passwords, keys and history. Design and the
evidence behind each step: docs/rename-to-posterra.md.

    python3 migrate.py plan                         # what would happen; changes nothing
    python3 migrate.py run --chart <chart> --yes    # back up, rename, move, install, check
    python3 migrate.py finish --yes                 # after you've checked: remove the old namespace
    python3 migrate.py undo --yes --backup-dir <dir> # before finish: back to the old install

`run` stops at the first failed step and says how to undo. Until `finish`, the old
namespace and Helm release stay, and `undo` puts the old install back from the
backup (databases restored, volumes back under their old names, old release
rolled back to the revision it had).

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
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

OLD, NEW = "loom", "posterra"
OLD_ADMIN, NEW_ADMIN = "loom-admin", "posterra-admin"
# The chart's default local domain is renamed with everything else. Any other
# domain is the organisation's own (DNS, certificates) and is never changed.
OLD_LOCAL_DOMAIN, NEW_LOCAL_DOMAIN = "loom.localtest.me", "posterra.localtest.me"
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
    extension and module names, the ids of their nodes (also inside edge ids and
    handles), and the component code Langflow stores with each node. Everything a
    builder wrote (prompts, names, notes, example addresses) is left alone.
    """
    data = flow
    ours = []
    for node in data.get("nodes") or []:
        nd = node.get("data") or {}
        if not STUDIO_IDS.search(str(nd.get("type", ""))):
            continue
        ours += [i for i in {node.get("id"), nd.get("id")} if isinstance(i, str) and OLD in i]
        code = ((nd.get("node") or {}).get("template") or {}).get("code") or {}
        if isinstance(code.get("value"), str):
            code["value"] = rename(code["value"])  # our own code: renamed like the repository
    text = json.dumps(data, ensure_ascii=False)  # keep œ as is, or \u0153 would hide the names
    text = STUDIO_IDS.sub(lambda m: "Posterra" + m.group(1) + (m.group(2) or ""), text)
    for old, new in STUDIO_NAMES:
        text = old.sub(new, text)
    for node_id in sorted(set(ours), key=len, reverse=True):
        # In edge ids the node id follows a "-" ("reactflow__edge-…]}-loom-14a33{…").
        text = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(node_id)}(?![A-Za-z0-9_])", rename(node_id), text)
    return json.loads(text)


# Our components' names in Langflow's metadata (ASCII boundaries: see STUDIO_IDS).
STUDIO_NAMES = [
    (re.compile(r"(?<![A-Za-z0-9_])ext:loom:"), "ext:posterra:"),  # namespaced component type
    (re.compile(r'"(extension|bundle)": "loom"'), r'"\1": "posterra"'),
    (re.compile(r"(?<![A-Za-z0-9_])extra\.loom\.loom_"), "extra.posterra.posterra_"),  # module path
    (
        re.compile(r"(?<![A-Za-z0-9_])loom_(model|knowledge|connector|agent_call|client)(?![A-Za-z0-9_])"),
        r"posterra_\1",
    ),
    (re.compile(r"(?<![A-Za-z0-9_])LOOM_([A-Z0-9_]+)"), r"POSTERRA_\1"),  # global variable names (LOOM_GATEWAY_KEY)
]


def secret_data(data: dict[str, str]) -> dict[str, str]:
    """A Secret's data under the new key names (loom-admin-password ->
    posterra-admin-password). Values are copied as they are, so no password changes.
    """
    return {rename(k): v for k, v in data.items()}


def new_domain(domain: str) -> str:
    """The base domain after the move: only the chart's default local one changes."""
    return NEW_LOCAL_DOMAIN if domain == OLD_LOCAL_DOMAIN else domain


def values_text(text: str, domain: str = OLD_LOCAL_DOMAIN) -> str:
    """Helm values under the new names: settings, group names, Secret names, and the
    base domain only if it is the chart's default local one.
    """
    out = rename(text)
    if new_domain(domain) == domain and rename(domain) != domain:
        out = out.replace(rename(domain), domain)  # an organisation's domain that says loom
    return out


# ------------------------------------------------------------------ plumbing
@dataclass
class Ctx:
    old_ns: str = OLD
    new_ns: str = NEW
    old_release: str = OLD
    new_release: str = NEW
    chart: str = ""
    values: list[str] = field(default_factory=list)  # extra values files, after the renamed ones
    old_revision: int = 0
    domain: str = OLD_LOCAL_DOMAIN  # the old install's base domain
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


def mark(ctx: Ctx, what: str) -> None:
    """Record a finished step, in memory and in the backup folder (for undo)."""
    ctx.done.append(what)
    (ctx.backup / "progress.json").write_text(json.dumps(ctx.done))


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
    ctx.old_revision = int(found[0]["revision"])
    computed = json.loads(sh(["helm", "get", "values", ctx.old_release, "-n", ctx.old_ns, "--all", "-o", "json"]))
    ctx.domain = computed["global"]["baseDomain"]
    print(
        f"   base domain {ctx.domain}"
        + (f" -> {new_domain(ctx.domain)}" if new_domain(ctx.domain) != ctx.domain else " (kept)")
    )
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
    release = {"revision": ctx.old_revision, "old_ns": ctx.old_ns, "old_release": ctx.old_release, "domain": ctx.domain}
    (ctx.backup / "release.json").write_text(json.dumps(release))
    (ctx.backup / "values.yaml").write_text(
        sh(["helm", "-n", ctx.old_ns, "get", "values", ctx.old_release, "-o", "yaml"])
    )
    computed = json.loads(sh(["helm", "-n", ctx.old_ns, "get", "values", ctx.old_release, "--all", "-o", "json"]))
    (ctx.backup / "values-addons.yaml").write_text(addon_values(computed))
    for f in ctx.backup.iterdir():
        os.chmod(f, 0o600)
    print(f"   {len(dump) // 1_000_000} MB of databases, secrets and values saved")
    mark(ctx, "backup")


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
def ren_url(u):  # the realm's path, and the base domain only if it is the default local one
    u = u.replace(f"/realms/{realm}/", f"/realms/{new}/")
    return u.replace(os.environ["OLD_DOMAIN"], os.environ["NEW_DOMAIN"])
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
        new_u = {**u, "username": ren(u["username"])}
        if u.get("email"):
            new_u["email"] = ren(u["email"])  # only the chart's demo addresses are in the map
        if new_u != u:
            ok(c.put(f"{R}/users/{u['id']}", headers=H, json=new_u))
            out["users"].append(u["username"])
finally:
    ok(c.put(R, headers=H, json={"editUsernameAllowed": bool(realm_rep.get("editUsernameAllowed"))}))
ok(c.put(R, headers=H, json={"realm": new}))
print(json.dumps(out))
"""


def keycloak_names(ctx: Ctx) -> list[str]:
    """Every old name Keycloak holds that the migration renames (for the data step)."""
    names = [OLD_ADMIN, f"{OLD}-builder", "service-account-loom-platform-api", "default-roles-loom"]
    names += [f"admin@{OLD}.local", f"builder@{OLD}.local"]  # the chart's demo accounts' addresses
    for g in ("viewers", "builders", "workspace-owners", "reviewers", "platform-admins", "compliance-officers"):
        names.append(f"{OLD}-{g}")
    for r in ("viewer", "builder", "workspace-owner", "reviewer", "platform-admin", "compliance"):
        names.append(f"{OLD}-{r}")
    for c in ("oauth2-proxy", "platform-api", "langfuse"):
        names.append(f"{OLD}-{c}")
    return names


# Secrets never go on a command line (any local user can read those with ps): the
# settings travel on standard input as the first line, the script after it.
POD_PYTHON = "import json, os, sys; os.environ.update(json.loads(sys.stdin.readline())); exec(sys.stdin.read())"


def pod_python(ctx: Ctx, ns: str, release: str, script: str, env: dict[str, str]) -> str:
    """Run Python in the Platform API pod (it has httpx and reaches the namespace's services)."""
    args = ["exec", "-i", f"deploy/{release}-platform-api", "-c", "platform-api", "--", "python", "-c", POD_PYTHON]
    return kubectl(ctx, ns, *args, input=json.dumps(env) + "\n" + script)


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
        "OLD_DOMAIN": ctx.domain,
        "NEW_DOMAIN": new_domain(ctx.domain),
    }
    out = pod_python(ctx, ctx.old_ns, ctx.old_release, KC_RENAME, env)
    print("   renamed:", out.strip().splitlines()[-1])
    mark(ctx, "keycloak")


def stop_old(ctx: Ctx, keep: tuple[str, ...] = ()) -> None:
    """Scale the old release to zero, except the workloads named in keep."""
    for kind in ("deployment", "statefulset"):
        for name in kubectl(ctx, ctx.old_ns, "get", kind, "-o", "name").split():
            if not any(name.endswith(f"/{ctx.old_release}-{k}") for k in keep):
                kubectl(ctx, ctx.old_ns, "scale", name, "--replicas=0")
    # Wait for the workloads' pods to go. Finished pods (the smoke test) don't count.
    for _ in range(120):
        left = [
            p["metadata"]["name"]
            for p in json.loads(kubectl(ctx, ctx.old_ns, "get", "pod", "-o", "json"))["items"]
            if any(o["kind"] in ("ReplicaSet", "StatefulSet") for o in p["metadata"].get("ownerReferences", []))
            and not any(p["metadata"]["name"].startswith(f"{ctx.old_release}-{k}") for k in keep)
        ]
        if not left:
            return
        time.sleep(5)
    raise RuntimeError(f"pods still running after 10 minutes: {', '.join(left)}")


def platform_columns(ctx: Ctx, db: str) -> dict[str, dict[str, str]]:
    """The Platform database's text and JSON columns that aren't history, by table,
    with the type to cast renamed text back to.
    """
    rows = psql(
        ctx,
        db,
        """select table_name, column_name, data_type from information_schema.columns
        where table_schema = 'public' and data_type in ('text', 'character varying', 'json', 'jsonb');""",
    )
    out: dict[str, dict[str, str]] = {}
    for line in rows.splitlines():
        t, c, typ = line.split("|")
        hist = HISTORY_COLUMNS.get(t, set())
        if t in HISTORY_COLUMNS and (hist is None or c in hist):
            continue
        out.setdefault(t, {})[c] = typ if typ in ("json", "jsonb") else "text"
    return out


def row_updates(
    table: str,
    types: dict[str, str],
    rows: list[dict[str, Any]],
    names: list[str],
    services: list[str],
    domain: str = "",
) -> list[str]:
    """One UPDATE per row that changes, setting every renamed column at once.

    Rows are found by ctid, which changes when a row is updated, so a second
    statement for the same row would find nothing: everything goes in one.
    """
    stmts = []
    for row in rows:
        sets = []
        for c, typ in types.items():
            v = row["v"].get(c)
            if v is None:
                continue
            new = json_keys(service_addresses(exact_names(v, names), services))
            if domain and new_domain(domain) != domain:
                new = new.replace(domain, new_domain(domain))  # public addresses on the default local domain
            if new != v:
                if "$posterra$" in new:
                    raise RuntimeError(f"{table}.{c} holds the text $posterra$; rename that row by hand")
                sets.append(f'"{c}" = $posterra${new}$posterra$::{typ}')
        if sets:
            stmts.append(f"update \"{table}\" set {', '.join(sets)} where ctid = '{row['id']}';")
    return stmts


def database(ctx: Ctx) -> None:
    if not step(ctx, "Rename in PostgreSQL"):
        print(f"   database and role {OLD}_platform -> {NEW}_platform (SCRAM passwords survive a rename)")
        print(f"   column prompt_records.{OLD}_key_id; group, role and user names and in-cluster addresses")
        print("   in configuration columns; metadata keys in the gateway's keys, spend logs and models;")
        print("   Posterra's own components in Studio flows. Audit trail, prompts and responses untouched.")
        return
    stop_old(ctx, keep=("postgres",))
    mark(ctx, "stopped")
    # The new release serves the same hostnames: the old Ingresses must go, or the
    # ingress controller keeps routing to stopped services (503).
    (ctx.backup / "ingresses.yaml").write_text(kubectl(ctx, ctx.old_ns, "get", "ingress", "-o", "yaml"))
    kubectl(ctx, ctx.old_ns, "delete", "ingress", "--all")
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
    _langfuse(ctx)
    mark(ctx, "database")


def _platform_sql(ctx: Ctx, db: str, names: list[str], services: list[str]) -> str:
    """UPDATE statements for configuration columns, built here (in Python, with the
    same rules as the unit tests) and sent as literal values: each row that mentions
    the old name is read, renamed and written back only if it changed.
    """
    stmts = []
    for t, types in platform_columns(ctx, db).items():
        keys = ", ".join(f"'{c}'" for c in types)
        vals = ", ".join(f'"{c}"::text' for c in types)
        where = " or ".join(f"\"{c}\"::text ilike '%{OLD}%'" for c in types)
        out = psql(
            ctx,
            db,
            f"""select json_build_object('id', ctid::text, 'v', json_object(array[{keys}], array[{vals}]))
            from "{t}" where {where};""",
        )
        rows = [json.loads(line) for line in out.splitlines()]
        stmts += row_updates(t, types, rows, names, services, ctx.domain)
    return "begin;\n" + "\n".join(stmts) + "\ncommit;\n"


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


def _langfuse(ctx: Ctx) -> None:
    """Langfuse links a Keycloak sign-in to its user by email: rename the demo
    addresses the Keycloak step renamed. Real people's addresses are left alone.
    """
    dbs = psql(ctx, "postgres", "select datname from pg_database;").split()
    if "langfuse" not in dbs or not psql(ctx, "langfuse", "select to_regclass('public.users');").strip():
        return
    stmts = [
        f"update users set email = '{who}@{NEW}.local' where email = '{who}@{OLD}.local';"
        for who in ("admin", "builder")
    ]
    psql(ctx, "langfuse", "\n".join(["begin;", *stmts, "commit;"]))


def volumes(ctx: Ctx) -> None:
    if not step(ctx, f"Move the volumes to namespace {ctx.new_ns} (re-attached, not copied)"):
        print(f"   Prometheus starts fresh; its old volume is kept, unattached, for {PROMETHEUS_KEEP_DAYS} days")
        return
    stop_old(ctx)
    sh(["kubectl", "create", "namespace", ctx.new_ns])
    delete_after = (dt.date.today() + dt.timedelta(days=PROMETHEUS_KEEP_DAYS)).isoformat()
    claims = json.loads(kubectl(ctx, ctx.old_ns, "get", "pvc", "-o", "json"))["items"]
    moved = []
    for pvc in claims:
        old_name, pv = pvc["metadata"]["name"], pvc["spec"]["volumeName"]
        spec = {
            k: pvc["spec"][k]
            for k in ("accessModes", "resources", "storageClassName", "volumeMode")
            if k in pvc["spec"]
        }
        sh(["kubectl", "patch", "pv", pv, "-p", '{"spec":{"persistentVolumeReclaimPolicy":"Retain"}}'])
        moved.append(
            {"old": old_name, "new": rename(old_name), "pv": pv, "spec": spec, "kept": "prometheus" in old_name}
        )
        (ctx.backup / "volumes.json").write_text(json.dumps(moved))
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
        new_name = rename(old_name)
        claim(ctx, ctx.new_ns, ctx.new_release, new_name, pv, spec)
        print(f"   {ctx.old_ns}/{old_name} -> {ctx.new_ns}/{new_name}")
    mark(ctx, "volumes")


def claim(ctx: Ctx, ns: str, release: str, name: str, pv: str, spec: dict[str, Any]) -> None:
    """Bind an existing volume to a new claim that the release will adopt."""
    sh(["kubectl", "patch", "pv", pv, "--type", "json", "-p", '[{"op":"remove","path":"/spec/claimRef"}]'], check=False)
    body = {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {
            "name": name,
            "namespace": ns,
            "labels": {"app.kubernetes.io/managed-by": "Helm"},
            "annotations": {"meta.helm.sh/release-name": release, "meta.helm.sh/release-namespace": ns},
        },
        "spec": {**spec, "volumeName": pv},
    }
    kubectl(ctx, ns, "apply", "-f", "-", input=json.dumps(body))


def secrets(ctx: Ctx) -> None:
    if not step(ctx, "Copy the Secrets under their new names"):
        print(f"   {OLD}-secrets -> {NEW}-secrets with renamed keys, and Secrets the chart doesn't make")
        print("   (TLS, CA, exporter settings); values unchanged")
        return
    items = json.loads(kubectl(ctx, ctx.old_ns, "get", "secret", "-o", "json"))["items"]
    for s in items:
        name = s["metadata"]["name"]
        if s.get("type") == "helm.sh/release.v1" or name.startswith("sh.helm.") or name == "default-token":
            continue
        managed = (s["metadata"].get("labels") or {}).get("app.kubernetes.io/managed-by") == "Helm"
        if managed and name != f"{ctx.old_release}-secrets":
            # Rendered by the chart (the realm import): the new release writes its own.
            # A copy would keep old keys next to the new ones, and Keycloak would import both.
            continue
        new_name = rename(name)
        meta: dict[str, Any] = {"name": new_name, "namespace": ctx.new_ns}
        if managed:
            # The generated credentials: the new release adopts them and keeps their values.
            meta["labels"] = {"app.kubernetes.io/managed-by": "Helm"}
            meta["annotations"] = {
                "meta.helm.sh/release-name": ctx.new_release,
                "meta.helm.sh/release-namespace": ctx.new_ns,
            }
        body = {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": s.get("type", "Opaque"),
            "metadata": meta,
            # Keys renamed too: loom-admin-password in the generated credentials and in the
            # installer's initial-admin Secret. TLS and CA keys (tls.crt, ca.crt) don't change.
            "data": secret_data(s.get("data") or {}),
        }
        kubectl(ctx, ctx.new_ns, "apply", "-f", "-", input=json.dumps(body))
        print(f"   {name} -> {new_name}")
    cert_manager(ctx, [s["metadata"]["name"] for s in items])
    mark(ctx, "secrets")


def cert_manager(ctx: Ctx, secret_names: list[str]) -> None:
    """Copy the installer's cert-manager Issuer and Certificate (automatic HTTPS) under
    their new names, so the certificate keeps being renewed.
    """
    found: dict[str, list[dict[str, Any]]] = {}
    for kind in ("issuers.cert-manager.io", "certificates.cert-manager.io"):
        out = sh(["kubectl", "-n", ctx.old_ns, "get", kind, "-o", "json"], check=False, quiet=True)
        found[kind] = json.loads(out)["items"] if out.strip() else []  # no cert-manager: nothing to do
    names = secret_names + [i["metadata"]["name"] for items in found.values() for i in items]
    for items in found.values():
        for item in items:
            spec = exact_names(json.dumps(item["spec"]), names)
            if new_domain(ctx.domain) != ctx.domain:
                spec = spec.replace(ctx.domain, new_domain(ctx.domain))
            body = {
                "apiVersion": item["apiVersion"],
                "kind": item["kind"],
                "metadata": {"name": rename(item["metadata"]["name"]), "namespace": ctx.new_ns},
                "spec": json.loads(spec),
            }
            kubectl(ctx, ctx.new_ns, "apply", "-f", "-", input=json.dumps(body))
            print(f"   {item['kind']} {item['metadata']['name']} -> {body['metadata']['name']}")


def cluster_dns(ctx: Ctx) -> None:
    """The VM installer's CoreDNS entry (kube-system/coredns-custom, key loom.override)
    resolves the base domain inside the cluster. Add it under the new key; `finish`
    removes the old one, `undo` the new one.
    """
    out = sh(["kubectl", "-n", "kube-system", "get", "configmap", "coredns-custom", "-o", "json"], check=False)
    data = (json.loads(out).get("data") or {}) if out.strip() else {}
    if f"{OLD}.override" not in data:
        return
    rule = data[f"{OLD}.override"]
    if new_domain(ctx.domain) != ctx.domain:
        rule = rule.replace(ctx.domain.replace(".", "\\."), new_domain(ctx.domain).replace(".", "\\."))
    patch = {"data": {f"{NEW}.override": rule}}
    sh(
        [
            "kubectl",
            "-n",
            "kube-system",
            "patch",
            "configmap",
            "coredns-custom",
            "--type",
            "merge",
            "-p",
            json.dumps(patch),
        ]
    )
    sh(["kubectl", "-n", "kube-system", "rollout", "restart", "deployment/coredns"])
    sh(["kubectl", "-n", "kube-system", "rollout", "status", "deployment/coredns", "--timeout=120s"])
    print(f"   cluster DNS: kube-system/coredns-custom key {NEW}.override added")


def drop_dns_key(key: str) -> bool:
    """Remove one key from the CoreDNS entry, if it is there. True if it was."""
    out = sh(["kubectl", "-n", "kube-system", "get", "configmap", "coredns-custom", "-o", "json"], check=False)
    if out.strip() and key in (json.loads(out).get("data") or {}):
        patch = json.dumps([{"op": "remove", "path": f"/data/{key}"}])
        sh(["kubectl", "-n", "kube-system", "patch", "configmap", "coredns-custom", "--type", "json", "-p", patch])
        sh(["kubectl", "-n", "kube-system", "rollout", "restart", "deployment/coredns"])
        sh(["kubectl", "-n", "kube-system", "rollout", "status", "deployment/coredns", "--timeout=120s"])
        return True
    return False


# Waits until names resolve three times in a row, two seconds apart, for up to two minutes.
DNS_WAIT = """
import socket, time
hosts, ok = os.environ["HOSTS"].split(), 0
for _ in range(60):
    try:
        for h in hosts:
            socket.getaddrinfo(h, 80)
        ok += 1
        if ok == 3:
            break
    except OSError:
        ok = 0
    time.sleep(2)
else:
    raise SystemExit("cluster DNS doesn't answer for: " + " ".join(hosts))
print("ok")
"""


def wait_for_cluster_dns(ctx: Ctx, ns: str, release: str) -> None:
    """After CoreDNS restarts, its new pod is Ready before every lookup works again,
    and a sign-in in that gap gets a 502 (found by the migration test). Wait until
    the release's own services and its sign-in host resolve from inside it.
    """
    computed = json.loads(sh(["helm", "get", "values", release, "-n", ns, "--all", "-o", "json"]))
    hosts = f"{release}-platform-api {release}-keycloak auth.{computed['global']['baseDomain']}"
    pod_python(ctx, ns, release, DNS_WAIT, {"HOSTS": hosts})
    print("   cluster DNS answers again")


ADDONS = ("langflow", "langfuse", "observability")


def addon_values(computed: dict) -> str:
    """The add-ons (docs/install/add-ons.md) as the old release runs them, written out.
    From 0.8 a new install starts with Essentials, and the moved install is new to its
    namespace, so without this it would lose Studio, traces and dashboards.
    """
    lines = ["# Add-ons as the old release ran them (migrate.py)"]
    for name in ADDONS:
        on = (computed.get(name) or {}).get("enabled", True) is True
        lines.append(f"{name}:\n  enabled: {'true' if on else 'false'}")
    return "\n".join(lines) + "\n"


def install(ctx: Ctx) -> None:
    if not step(ctx, f"Install Helm release {ctx.new_release} in namespace {ctx.new_ns}"):
        print("   with the old release's values under the new names")
        return
    values = values_text((ctx.backup / "values.yaml").read_text(), ctx.domain)
    cluster_dns(ctx)
    vf = ctx.backup / "values-posterra.yaml"
    vf.write_text(values)
    os.chmod(vf, 0o600)
    addons = ctx.backup / "values-addons.yaml"
    extra = (["-f", str(addons)] if addons.exists() else []) + [a for f in ctx.values for a in ("-f", f)]
    sh(
        [
            "helm",
            "install",
            ctx.new_release,
            ctx.chart,
            "-n",
            ctx.new_ns,
            "-f",
            str(vf),
            *extra,
            "--wait",
            "--timeout",
            "30m",
        ]
    )
    mark(ctx, "installed")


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
    env = {"GW": f"http://{ctx.new_release}-litellm:4000", "MK": mk, "SERVICES": json.dumps(services)}
    n = pod_python(ctx, ctx.new_ns, ctx.new_release, GATEWAY_REPOINT, env).strip()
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
    if any(d != "backup" for d in ctx.done):
        print(f"To go back to the old install:  python3 {sys.argv[0]} undo --yes --backup-dir {ctx.backup}")


def restore_databases(ctx: Ctx) -> None:
    """Put every database back as the backup has it (Keycloak's included)."""
    kubectl(ctx, ctx.old_ns, "scale", f"statefulset/{ctx.old_release}-postgres", "--replicas=1")
    kubectl(ctx, ctx.old_ns, "rollout", "status", f"statefulset/{ctx.old_release}-postgres", "--timeout=10m")
    sh(
        [
            "kubectl",
            "-n",
            ctx.old_ns,
            "wait",
            "--for=condition=Ready",
            f"pod/{ctx.old_release}-postgres-0",
            "--timeout=10m",
        ]
    )
    dbs = psql(ctx, "postgres", "select datname from pg_database where not datistemplate and datname <> 'postgres';")
    roles = psql(ctx, "postgres", "select rolname from pg_roles where rolname !~ '^pg_' and not rolsuper;")
    drop = [f'drop database "{d}" with (force);' for d in dbs.split()] + [f'drop role "{r}";' for r in roles.split()]
    psql(ctx, "postgres", "\n".join(drop))
    # The dump re-creates the roles and databases. Its CREATE ROLE for the superuser
    # fails (it exists), so this runs without ON_ERROR_STOP and checks for other errors.
    r = subprocess.run(
        [
            "kubectl",
            "-n",
            ctx.old_ns,
            "exec",
            "-i",
            f"{ctx.old_release}-postgres-0",
            "--",
            "sh",
            "-c",
            'psql -U "${POSTGRES_USER:-postgres}" -d postgres -q',
        ],
        input=(ctx.backup / "pg_dumpall.sql").read_text(),
        capture_output=True,
        text=True,
    )
    errors = [e for e in r.stderr.splitlines() if "ERROR" in e and "already exists" not in e]
    if r.returncode != 0 or errors:
        raise RuntimeError("restoring the databases failed:\n" + "\n".join(errors[:20] or [r.stderr[-2000:]]))
    print("   databases restored from the backup")


def undo(ctx: Ctx) -> None:
    """Go back to the old install: the new release goes, the volumes return under their
    old names, the databases come back from the backup, and the old release starts again.
    """
    step(ctx, f"Undo: back to Helm release {ctx.old_release} in namespace {ctx.old_ns}")
    if not (ctx.backup / "release.json").exists():
        raise RuntimeError(f"no migration backup in {ctx.backup} (give --backup-dir)")
    rel = json.loads((ctx.backup / "release.json").read_text())
    done = json.loads((ctx.backup / "progress.json").read_text()) if (ctx.backup / "progress.json").exists() else []
    vols = json.loads((ctx.backup / "volumes.json").read_text()) if (ctx.backup / "volumes.json").exists() else []
    print(f"   steps done: {', '.join(done) or 'none'}; back to revision {rel['revision']}")
    if ctx.dry:
        return
    if sh(["helm", "status", ctx.new_release, "-n", ctx.new_ns], check=False).strip():
        sh(["helm", "uninstall", ctx.new_release, "-n", ctx.new_ns, "--wait", "--timeout", "10m"])
        print(f"   removed release {ctx.new_release}")
    for v in vols:
        if v["kept"]:
            sh(["kubectl", "label", "pv", v["pv"], "posterra.io/delete-after-", "posterra.io/was-"], check=False)
        else:
            kubectl(ctx, ctx.new_ns, "delete", "pvc", v["new"], "--ignore-not-found", "--wait=true", check=False)
        if not kubectl(ctx, ctx.old_ns, "get", "pvc", v["old"], "--ignore-not-found").strip():
            claim(ctx, ctx.old_ns, ctx.old_release, v["old"], v["pv"], v["spec"])
        print(f"   {v['pv']} -> {ctx.old_ns}/{v['old']}")
    sh(["kubectl", "delete", "namespace", ctx.new_ns, "--ignore-not-found", "--wait=true", "--timeout=10m"])
    dns_restarted = drop_dns_key(f"{NEW}.override")
    if "keycloak" in done:
        restore_databases(ctx)
    sh(["helm", "rollback", ctx.old_release, str(rel["revision"]), "-n", ctx.old_ns, "--wait", "--timeout", "30m"])
    # Pods that kept running (a failure before the stop) still cache the renamed realm.
    sh(["kubectl", "-n", ctx.old_ns, "rollout", "restart", "deployment"])
    for name in kubectl(ctx, ctx.old_ns, "get", "deployment", "-o", "name").split():
        kubectl(ctx, ctx.old_ns, "rollout", "status", name, "--timeout=15m")
    if dns_restarted:
        wait_for_cluster_dns(ctx, ctx.old_ns, ctx.old_release)
    print(f"   release {ctx.old_release} is back at revision {rel['revision']} with its Ingresses")
    print(f"   check it, then: helm test {ctx.old_release} -n {ctx.old_ns}")


def finish(ctx: Ctx) -> None:
    step(ctx, f"Remove the old release and namespace {ctx.old_ns}")
    if ctx.dry:
        print("   only after you've checked the new install; volumes now belong to the new namespace")
        return
    sh(["helm", "uninstall", ctx.old_release, "-n", ctx.old_ns], check=False)
    sh(["kubectl", "delete", "namespace", ctx.old_ns, "--wait=true", "--timeout=10m"])
    if drop_dns_key(f"{OLD}.override"):
        wait_for_cluster_dns(ctx, ctx.new_ns, ctx.new_release)
    print("   removed. Old metrics volume: see `kubectl get pv -l posterra.io/was=old-prometheus-metrics`.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["plan", "run", "finish", "undo"])
    ap.add_argument("--chart", default="", help="the Posterra chart to install (path or oci://…/charts/posterra)")
    ap.add_argument(
        "--values", action="append", default=[], help="an extra values file for the new release (repeatable)"
    )
    ap.add_argument("--backup-dir", help="where the backup goes (default ~/posterra-migration-<time>)")
    ap.add_argument("--yes", action="store_true", help="really do it (run and finish ask for this)")
    a = ap.parse_args()
    ctx = Ctx(chart=a.chart, values=a.values, dry=(a.command == "plan" or not a.yes))
    if a.backup_dir:
        ctx.backup = Path(a.backup_dir).expanduser()
    if a.command in ("run", "finish", "undo") and not a.yes:
        print("(add --yes to really do this; showing the plan)")
    try:
        if a.command == "finish":
            finish(ctx)
            return
        if a.command == "undo":
            undo(ctx)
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
