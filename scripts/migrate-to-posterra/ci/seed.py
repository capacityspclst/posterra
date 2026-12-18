"""Give an install under the old names what a team's install holds, through the same
paths people use, before the migration test moves it.

    python3 seed.py --console https://console.example --gateway https://gateway.example \
        --admin-password-file PW --old-src DIR --state STATE_DIR

- The admin creates alice (builders) and bob (platform admins) in the console; each
  signs in and sets a password.
- alice asks for a coding-tools key, the admin approves it and alice collects it.
- alice makes a gateway call with it (a prompt record and spend under old metadata).
- Studio flows are saved from the release's own templates and run once.

Writes STATE_DIR/seed.json (passwords and the key: only the owner can read it).
"""

from __future__ import annotations

import argparse
import json
import secrets
import time
from pathlib import Path

from common import Console, chat, in_cluster, langflow, private, secret

# Flows saved as a builder would save them from the templates: every component of ours.
FLOWS = {
    "Migration test: email triage": "email-triage.json",
    "Migration test: agent team": "agent-team.json",
    "Migration test: IT help desk": "it-help-desk.json",
    "Migration test: ask your documents": "ask-your-documents.json",
}
# The ones that run without a picked connection or an uploaded file.
RUNNABLE = ["Migration test: email triage", "Migration test: agent team"]


KEYCLOAK_JOIN = r"""
import json, os, secrets, httpx
c = httpx.Client(base_url=os.environ["KC"], timeout=60)
t = c.post("/realms/master/protocol/openid-connect/token", data={"grant_type": "password", "client_id": "admin-cli",
           "username": "kcadmin", "password": os.environ["PW"]}).json()["access_token"]
H = {"Authorization": "Bearer " + t}
R = "/admin/realms/" + os.environ["REALM"]
u = c.get(R + "/users", headers=H, params={"username": os.environ["WHO"], "exact": "true"}).json()[0]
g = next(g for g in c.get(R + "/groups", headers=H).json() if g["name"] == os.environ["GROUP"])
c.put(f"{R}/users/{u['id']}/groups/{g['id']}", headers=H).raise_for_status()
pw = secrets.token_urlsafe(16)
c.put(f"{R}/users/{u['id']}/reset-password", headers=H,
      json={"type": "password", "value": pw, "temporary": True}).raise_for_status()
print(json.dumps({"id": u["id"], "temporary_password": pw}))
"""


def keycloak_join(ns: str, release: str, who: str, group: str) -> dict:
    return in_cluster(
        ns,
        release,
        KEYCLOAK_JOIN,
        KC=f"http://{release}-keycloak:8080",
        PW=secret(ns, release, "keycloak-admin-password"),
        REALM=ns,
        WHO=who,
        GROUP=group,
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--console", required=True)
    ap.add_argument("--gateway", required=True)
    ap.add_argument("--ns", default="loom")
    ap.add_argument("--release", default="loom")
    ap.add_argument("--admin", default="loom-admin")
    ap.add_argument("--admin-password-file", required=True)
    ap.add_argument("--old-src", required=True, help="the old release's source (its chart has the templates)")
    ap.add_argument("--model", default="team-chat")
    ap.add_argument("--state", required=True)
    a = ap.parse_args()
    state = {"admin": a.admin, "admin_password": Path(a.admin_password_file).read_text().strip(), "users": {}}

    admin = Console(a.console)
    print("admin signs in at", admin.sign_in(a.admin, state["admin_password"]))
    people = {}
    for name, group in (("alice", f"{a.ns}-builders"), ("bob", f"{a.ns}-platform-admins")):
        body = {"username": name, "email": f"{name}@example.test", "first_name": name.title(), "last_name": "Test"}
        status, made = admin.call("POST", "/api/users", {**body, "roles": [group]})
        if status == 502 and "403" in str(made):
            # 0.7.1 and earlier: Keycloak refused the platform-admins group (fixed in
            # 0.7.2) and left the user without groups. Do what an admin did then.
            made = keycloak_join(a.ns, a.release, name, group)
            print(f"{name}: the console could not add {group} (fixed in 0.7.2); joined in Keycloak instead")
        elif status >= 300:
            raise SystemExit(f"POST /api/users: {status} {str(made)[:300]}")
        password = secrets.token_urlsafe(18)
        people[name] = Console(a.console)
        people[name].sign_in(name, made["temporary_password"], new_password=password)
        state["users"][name] = {"id": made["id"], "password": password, "group": group}
        print(f"{name} created in {group}, signed in and set a password")

    # The admin adds the in-cluster Ollama server and its model, and an alias for it.
    url = f"http://{a.release}-ollama:11434"
    servers = admin.ok("GET", "/api/models")["servers"]
    server = next((s for s in servers if s.get("url") == url), None) or admin.ok(
        "POST", "/api/models/servers", {"name": "In-cluster Ollama", "kind": "ollama", "url": url}
    )
    model = next((m for m in server.get("models", []) if m.get("source") == "qwen2.5:0.5b"), None) or admin.ok(
        "POST", "/api/models", {"server_id": server["id"], "source": "qwen2.5:0.5b"}
    )
    for _ in range(120):
        found = [
            m for s in admin.ok("GET", "/api/models")["servers"] for m in s.get("models", []) if m["id"] == model["id"]
        ]
        if found and found[0].get("status") == "ready":
            break
        time.sleep(5)
    else:
        raise SystemExit(f"the model did not become ready: {found}")
    admin.ok("PUT", f"/api/gateway/aliases/{a.model}", {"type": "chat", "model_ids": [model["id"]]})
    print(f"admin added the in-cluster model server, its model and alias {a.model}")

    alice = people["alice"]
    req = alice.ok(
        "POST",
        "/api/my-ai/coding-tools/requests",
        {"tool": "Posterra Code", "purpose": "Migration test: a key made before the move", "models": [a.model]},
    )
    admin.ok("POST", f"/api/key-requests/{req['id']}/approve", {"note": "migration test"})
    key = alice.ok("POST", f"/api/my-ai/coding-tools/requests/{req['id']}/collect")["key"]
    state["alice_key"] = key
    print("alice's key request approved by the admin and collected")
    print("gateway call with alice's key:", chat(a.gateway, key, a.model, "Say hello in five words.")[:80])

    templates = Path(a.old_src) / "deploy" / "helm" / "loom" / "flows"
    flows = {name: json.loads((templates / f).read_text())["data"] for name, f in FLOWS.items()}
    # The builder picks the admin's alias in each model component, and keeps answers short:
    # the test model is tiny and runs on the runner's CPU, so an agent left to loop and
    # write freely can take many minutes. The move must keep these settings too.
    for data in flows.values():
        for node in data["nodes"]:
            template = ((node.get("data") or {}).get("node") or {}).get("template") or {}
            if "LoomModel" in str(node["data"].get("type")) and "model_name" in template:
                template["model_name"]["value"] = a.model
                if "max_tokens" in template:
                    template["max_tokens"]["value"] = 200
            if node["data"].get("type") == "Agent" and "max_iterations" in template:
                template["max_iterations"]["value"] = 3
    out = langflow(a.ns, a.release, {}, create=flows, run_created=RUNNABLE)
    state["flows"], ran = out["created"], out["ran"]
    for name, answer in ran.items():
        print(f"{name}: {answer[:80]}")
        if answer.startswith("FAILED"):
            raise SystemExit(f"{name} did not run before the move")
    state["runnable"] = RUNNABLE
    state["model"] = a.model
    private(Path(a.state) / "seed.json", state)
    print("seeded")


if __name__ == "__main__":
    main()
