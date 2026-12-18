"""A picture of an install for the migration test: names, counts and checksums, no
secrets. Taken before the move (old names) and after (new names), then compared by
check.py.

    python3 snapshot.py --side old --out before.json    # new: after the move
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from common import in_cluster, secret, sql

KEYCLOAK = r"""
import json, os, httpx
c = httpx.Client(base_url=os.environ["KC"], timeout=60)
t = c.post("/realms/master/protocol/openid-connect/token", data={"grant_type": "password", "client_id": "admin-cli",
           "username": "kcadmin", "password": os.environ["PW"]}).json()["access_token"]
H = {"Authorization": "Bearer " + t}
R = "/admin/realms/" + os.environ["REALM"]
users = {}
for u in c.get(R + "/users", headers=H, params={"max": 1000}).json():
    gs = sorted(g["name"] for g in c.get(f"{R}/users/{u['id']}/groups", headers=H).json())
    users[u["username"]] = {"id": u["id"], "groups": gs, "email": u.get("email", "")}
gw = httpx.Client(base_url=os.environ["GW"], headers={"Authorization": "Bearer " + os.environ["MK"]}, timeout=60)
models = sorted([m["model_name"], (m.get("litellm_params") or {}).get("api_base") or ""]
                for m in gw.get("/model/info").json()["data"])
print(json.dumps({
    "realms": sorted(r["realm"] for r in c.get("/admin/realms", headers=H).json()),
    "users": users,
    "clients": sorted(x["clientId"] for x in c.get(R + "/clients", headers=H).json()),
    "groups": sorted(g["name"] for g in c.get(R + "/groups", headers=H).json()),
    "roles": sorted(r["name"] for r in c.get(R + "/roles", headers=H).json()),
    "models": models,
}))
"""


def snapshot(ns: str, release: str) -> dict:
    realm = "loom" if release == "loom" else "posterra"
    pdb = f"{release}_platform"
    kc = in_cluster(
        ns,
        release,
        KEYCLOAK,
        KC=f"http://{release}-keycloak:8080",
        PW=secret(ns, release, "keycloak-admin-password"),
        REALM=realm,
        GW=f"http://{release}-litellm:4000",
        MK=secret(ns, release, "litellm-master-key"),
    )
    tables = sql(ns, release, pdb, "select relname from pg_stat_user_tables order by 1;").split()
    counts = {t: int(sql(ns, release, pdb, f'select count(*) from "{t}";')) for t in tables}
    first = int(sql(ns, release, pdb, "select coalesce(max(id), 0) from prompt_records;") or 0)
    lf = {
        "flows": sql(ns, release, "langflow", "select count(*) from flow;"),
        "edges": sql(
            ns,
            release,
            "langflow",
            "select coalesce(sum(json_array_length(data->'edges')), 0) from flow "
            "where data is not null and json_typeof(data->'edges') = 'array';",
        ),
        "names": sql(
            ns,
            release,
            "langflow",
            "select string_agg(name, '|' order by name) from flow where name like 'Migration test:%';",
        ),
        "mentions_old": sql(
            ns,
            release,
            "langflow",
            "select count(*) from flow where replace(lower(data::text), 'wiki/loom', '') like '%loom%';",
        ),
        "variables": sql(
            ns,
            release,
            "langflow",
            "select string_agg(distinct name, ',' order by name) from variable "
            "where name like 'LOOM%' or name like 'POSTERRA%';",
        ),
    }
    litellm = {}
    for table, col in (
        ("LiteLLM_VerificationToken", "metadata"),
        ("LiteLLM_SpendLogs", "metadata"),
        ("LiteLLM_ProxyModelTable", "model_info"),
    ):
        litellm[table] = {
            "rows": int(sql(ns, release, "litellm", f'select count(*) from "{table}";')),
            "old_keys": int(
                sql(ns, release, "litellm", f'select count(*) from "{table}" where {col}::text like \'%"loom\\_%\';')
            ),
            "new_keys": int(
                sql(
                    ns, release, "litellm", f'select count(*) from "{table}" where {col}::text like \'%"posterra\\_%\';'
                )
            ),
        }
    return {
        "keycloak": kc,
        "platform_counts": counts,
        # Records that exist now: after the move they must be byte for byte the same.
        "history": {
            "prompt_records_upto": first,
            "prompt_records": sql(
                ns,
                release,
                pdb,
                "select md5(coalesce(string_agg(coalesce(prompt::text,'')||response"
                f"||search_text||error, '|' order by id), '')) from prompt_records where id <= {first};",
            ),
            "audit_events": sql(
                ns, release, pdb, "select md5(coalesce(string_agg(t::text, '|' order by id), '')) from audit_events t;"
            ),
            "audit_rows": counts.get("audit_events", 0),
        },
        "config": {
            "key_requests": sql(
                ns,
                release,
                pdb,
                "select string_agg(groups::text || ' by ' || decided_by, ';' order by id) from key_requests;",
            ),
            "model_servers": sql(ns, release, pdb, "select string_agg(url, ';' order by id) from model_servers;"),
        },
        "langflow": lf,
        "litellm": litellm,
        "databases": sorted(
            sql(ns, release, "postgres", "select datname from pg_database where not datistemplate;").split()
        ),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--side", choices=["old", "new"], required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    ns = release = "loom" if a.side == "old" else "posterra"
    snap = snapshot(ns, release)
    Path(a.out).write_text(json.dumps(snap, indent=1, sort_keys=True))
    print(
        f"snapshot of {ns}: {len(snap['keycloak']['users'])} users, {snap['langflow']['flows']} flows, "
        f"{snap['platform_counts'].get('prompt_records', 0)} prompt records"
    )


if __name__ == "__main__":
    main()
