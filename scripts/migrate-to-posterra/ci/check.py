"""Check a moved install against its picture from before the move (migration test, R3).

    python3 check.py --console https://console.example --gateway https://gateway.example \
        --state STATE_DIR --before before.json --after after.json [--finished]

People keep their accounts, passwords and keys; names change by the migration's rules;
history stays byte for byte; agents still run. With --finished (after
`migrate.py finish`), nothing in the cluster may be named loom any more, except the
old metrics volume kept on purpose. Prints every check and exits 1 if any failed.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from common import Console, chat, langflow, sql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from migrate import rename  # noqa: E402  (the migration's own naming rule)

FAILED: list[str] = []


def expect(ok: bool, what: str, detail: str = "") -> None:
    print(("ok    " if ok else "FAIL  ") + what + (f": {detail}" if detail and not ok else ""))
    if not ok:
        FAILED.append(what)


def email(address: str) -> str:
    return address.replace("@loom.local", "@posterra.local")


def compare(b: dict, a: dict) -> None:
    bk, ak = b["keycloak"], a["keycloak"]
    expect(ak["realms"] == ["master", "posterra"], "Keycloak realms are master and posterra", str(ak["realms"]))
    want_users = {rename(n) if n == "loom-admin" else n: u for n, u in bk["users"].items()}
    expect(
        sorted(ak["users"]) == sorted(want_users),
        "the same people, loom-admin now posterra-admin",
        f"{sorted(bk['users'])} -> {sorted(ak['users'])}",
    )
    for name, u in want_users.items():
        got = ak["users"].get(name) or {}
        expect(got.get("id") == u["id"], f"{name} keeps their Keycloak id")
        expect(
            got.get("groups") == sorted(rename(g) for g in u["groups"]),
            f"{name}'s groups renamed",
            f"{u['groups']} -> {got.get('groups')}",
        )
        expect(got.get("email") == email(u["email"]), f"{name}'s e-mail", f"{u['email']} -> {got.get('email')}")
    for kind in ("clients", "groups", "roles"):
        expect(ak[kind] == sorted(rename(x) for x in bk[kind]), f"Keycloak {kind} renamed", f"{ak[kind]}")
    expect(
        ak["models"] == sorted([n, rename(base)] for n, base in bk["models"]),
        "gateway models point at renamed services",
        f"{bk['models']} -> {ak['models']}",
    )

    for t, n in b["platform_counts"].items():
        got = a["platform_counts"].get(t)
        expect(got is not None and got >= n, f"platform table {t} kept its {n} rows", f"{got}")
    expect(
        a["config"]["key_requests"] == rename(b["config"]["key_requests"]),
        "key requests: groups and approver renamed",
        f"{b['config']['key_requests']} -> {a['config']['key_requests']}",
    )
    expect(
        a["config"]["model_servers"] == rename(b["config"]["model_servers"]),
        "model server addresses renamed",
        f"{a['config']['model_servers']}",
    )

    bl, al = b["langflow"], a["langflow"]
    for k in ("flows", "edges", "names"):
        expect(al[k] == bl[k], f"Studio {k} unchanged", f"{bl[k]} -> {al[k]}")
    expect(int(bl["mentions_old"]) > 0, "Studio flows used Posterra's components before the move")
    expect(al["mentions_old"] == "0", "no Studio flow mentions the old name", al["mentions_old"])
    expect(al["variables"] == rename(bl["variables"]), "Studio variables renamed", f"{al['variables']}")

    for t, bt in b["litellm"].items():
        at = a["litellm"][t]
        expect(at["rows"] >= bt["rows"], f"gateway {t} kept its rows", f"{bt['rows']} -> {at['rows']}")
        expect(at["old_keys"] == 0, f"gateway {t}: no old metadata keys", str(at["old_keys"]))
        expect(at["new_keys"] >= bt["old_keys"], f"gateway {t}: metadata keys renamed", f"{at['new_keys']}")
    expect(a["databases"] == sorted(rename(d) for d in b["databases"]), "databases renamed", str(a["databases"]))


def history(b: dict, ns: str, release: str) -> None:
    """Records from before the move: byte for byte the same."""
    upto = b["history"]["prompt_records_upto"]
    got = sql(
        ns,
        release,
        f"{release}_platform",
        "select md5(coalesce(string_agg(coalesce(prompt::text,'')||response"
        f"||search_text||error, '|' order by id), '')) from prompt_records where id <= {upto};",
    )
    expect(got == b["history"]["prompt_records"], f"prompt records 1..{upto} unchanged")
    rows = b["history"]["audit_rows"]
    got = sql(
        ns,
        release,
        f"{release}_platform",
        "select md5(coalesce(string_agg(t::text, '|' order by id), '')) "
        f"from (select * from audit_events order by id limit {rows}) t;",
    )
    expect(got == b["history"]["audit_events"], f"audit trail ({rows} events) unchanged")


def live(args: argparse.Namespace, state: dict) -> None:
    """What people do the day after: sign in, use their key, run their agents."""
    admin = Console(args.console)
    where = admin.sign_in("posterra-admin", state["admin_password"])
    expect("/realms/posterra/" in where, "sign-in goes to the posterra realm", where)
    me = admin.ok("GET", "/api/me")
    expect(me["username"] == "posterra-admin" and me["is_admin"], "posterra-admin signs in with the old password")
    expect(all(not r.startswith("loom") for r in me["roles"]), "roles carry the new names", str(me["roles"]))
    people = {}
    for name, u in state["users"].items():
        people[name] = Console(args.console)
        people[name].sign_in(name, u["password"])
        me = people[name].ok("GET", "/api/me")
        expect(me["username"] == name, f"{name} signs in with their password")
    status, _ = people["bob"].call("GET", "/api/users")
    expect(status == 200, "bob (platform admin) lists users", str(status))
    status, _ = people["alice"].call("GET", "/api/users")
    expect(status == 403, "alice (builder) may not list users", str(status))
    answer = chat(args.gateway, state["alice_key"], state["model"], "Say hello in five words.")
    expect(bool(answer.strip()), "alice's key from before the move works at the gateway")
    ran = langflow(args.ns, args.release, {n: state["flows"][n] for n in state["runnable"]})["ran"]
    for name, out in ran.items():
        expect(not out.startswith("FAILED"), f"agent runs after the move: {name}", out)


def cluster() -> None:
    """After finish: no namespace, release, object or database named loom."""
    names = subprocess.run(
        [
            "kubectl",
            "get",
            "namespace,all,configmap,secret,pvc,ingress,serviceaccount,role,rolebinding",
            "-A",
            "-o",
            "name",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    names += subprocess.run(
        ["kubectl", "get", "clusterrole,clusterrolebinding", "-o", "name"], capture_output=True, text=True, check=True
    ).stdout.split()
    left = [n for n in names if re.search(r"(?<![a-z])loom", n)]
    expect(not left, "no Kubernetes object named loom", ", ".join(left[:10]))
    releases = json.loads(
        subprocess.run(["helm", "list", "-A", "-o", "json"], capture_output=True, text=True, check=True).stdout
    )
    expect(not [r for r in releases if r["name"] == "loom"], "no Helm release loom")
    pvs = json.loads(
        subprocess.run(["kubectl", "get", "pv", "-o", "json"], capture_output=True, text=True, check=True).stdout
    )["items"]
    old = [p["metadata"]["name"] for p in pvs if (p["spec"].get("claimRef") or {}).get("namespace") == "loom"]
    kept = [
        p["metadata"]["name"]
        for p in pvs
        if (p["metadata"].get("labels") or {}).get("posterra.io/was") == "old-prometheus-metrics"
    ]
    expect(sorted(old) == sorted(kept), "only the old metrics volume is left from namespace loom", str(old))
    dns = subprocess.run(
        ["kubectl", "-n", "kube-system", "get", "configmap", "coredns-custom", "-o", "json"],
        capture_output=True,
        text=True,
    )
    if dns.returncode == 0:
        keys = sorted(json.loads(dns.stdout).get("data") or {})
        expect("loom.override" not in keys, "cluster DNS entry renamed", str(keys))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--console", required=True)
    ap.add_argument("--gateway", required=True)
    ap.add_argument("--ns", default="posterra")
    ap.add_argument("--release", default="posterra")
    ap.add_argument("--state", required=True)
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--finished", action="store_true", help="also check the cluster after migrate.py finish")
    args = ap.parse_args()
    state = json.loads((Path(args.state) / "seed.json").read_text())
    b, a = json.loads(Path(args.before).read_text()), json.loads(Path(args.after).read_text())
    compare(b, a)
    history(b, args.ns, args.release)
    live(args, state)
    if args.finished:
        cluster()
    print(f"\n{len(FAILED)} failed" if FAILED else "\nall checks passed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
