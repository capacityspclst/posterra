"""Realm setup (bootstrap) step 5: Keycloak admin console roles on Posterra groups.

Keycloak refuses to let the Platform API's service account add people to a group
that carries a realm-management role it doesn't hold. So no Posterra group may
carry one: an upgrade from 0.4.0-0.7.1 takes realm-admin off Platform admins and
gives the user-management roles instead. Checked against a real Keycloak 26.8.2
as well; this fake keeps the check in CI.
"""

import json

import httpx
import pytest

from posterra_platform import cli

ALL_RM = [
    "realm-admin",
    "manage-users",
    "view-users",
    "query-users",
    "query-groups",
    "view-realm",
    "manage-identity-providers",
    "view-clients",
    "manage-realm",
]


class FakeAdmin:
    """Keycloak admin API as the bootstrap sees it, with group client-role mappings."""

    def __init__(self, group_roles):
        self.group_roles = {g: set(r) for g, r in group_roles.items()}
        self.ids = {g: f"id-{g}" for g in self.group_roles}

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path.endswith("/openid-connect/token"):
            return httpx.Response(200, json={"access_token": "t"})
        p = path.removeprefix("/admin/realms/posterra")
        body = json.loads(request.content) if request.content else None
        if p == "/clients" and method == "GET":
            cid = request.url.params.get("clientId")
            return httpx.Response(200, json=[{"id": f"c-{cid}", "clientId": cid}])
        if p == "/clients/c-realm-management/roles":
            return httpx.Response(200, json=[{"id": r, "name": r} for r in ALL_RM])
        if p.endswith("/service-account-user"):
            return httpx.Response(200, json={"id": "sa"})
        if p == "/groups" and method == "GET":
            return httpx.Response(200, json=[{"id": i, "name": g} for g, i in self.ids.items()])
        if p.startswith("/groups/") and p.endswith("/role-mappings/clients/c-realm-management"):
            g = next(n for n, i in self.ids.items() if i == p.split("/")[2])
            if method == "GET":
                return httpx.Response(200, json=[{"id": r, "name": r} for r in sorted(self.group_roles[g])])
            names = {r["name"] for r in body}
            self.group_roles[g] = self.group_roles[g] - names if method == "DELETE" else self.group_roles[g] | names
            return httpx.Response(204)
        if p == "/roles/posterra-compliance":
            return httpx.Response(200, json={"name": "posterra-compliance"})
        if method == "GET":
            return httpx.Response(200, json=[] if p.endswith("s") or "role-mappings" in p else {})
        return httpx.Response(204)


@pytest.fixture
def run(monkeypatch):
    def go(fake, roles="view-realm,view-users,query-users,query-groups,manage-users"):
        real_init = cli.KC.__init__

        def init(self, url, user, password, realm):
            real_init(self, url, user, password, realm)
            self.c = httpx.Client(base_url=url, transport=httpx.MockTransport(fake.handler))

        monkeypatch.setattr(cli.KC, "__init__", init)
        for k, v in {
            "KC_URL": "http://kc",
            "KC_ADMIN_PASSWORD": "p",
            "PLATFORM_CLIENT_SECRET": "s",
            "CONSOLE_URL": "http://console.test",
            "KC_ADMIN_CONSOLE_GROUPS": "posterra-platform-admins",
            "KC_ADMIN_CONSOLE_ROLES": roles,
        }.items():
            monkeypatch.setenv(k, v)
        cli.ensure_keycloak()

    return go


def groups_071():
    g = {name: set() for name in cli.POSTERRA_GROUPS}
    g["posterra-platform-admins"] = {"realm-admin"}
    g["posterra-reviewers"] = {"view-users", "manage-realm"}  # an admin's hand edit in Keycloak
    return g


def test_upgrade_takes_realm_admin_off(run, capsys):
    fake = FakeAdmin(groups_071())
    run(fake)
    assert fake.group_roles["posterra-platform-admins"] == {
        "view-realm",
        "view-users",
        "query-users",
        "query-groups",
        "manage-users",
    }
    # only roles Posterra can't hand out are taken off; the rest of a hand edit stays
    assert fake.group_roles["posterra-reviewers"] == {"view-users"}
    assert "took realm-admin off the posterra-platform-admins group" in capsys.readouterr().out


def test_every_posterra_group_stays_grantable(run):
    fake = FakeAdmin(groups_071())
    run(fake)
    for g, roles in fake.group_roles.items():
        assert roles <= set(cli.REALM_MGMT_ROLES), g


def test_refuses_roles_the_service_account_lacks(run, capsys):
    fake = FakeAdmin(groups_071())
    run(fake, roles="realm-admin,view-users")
    assert fake.group_roles["posterra-platform-admins"] == {"view-users"}
    assert "not giving realm-admin" in capsys.readouterr().out


def test_second_run_changes_nothing(run, capsys):
    fake = FakeAdmin(groups_071())
    run(fake)
    capsys.readouterr()
    before = {g: set(r) for g, r in fake.group_roles.items()}
    run(fake)
    assert fake.group_roles == before
    out = capsys.readouterr().out
    assert "took" not in out and "gave the posterra-platform-admins" not in out
