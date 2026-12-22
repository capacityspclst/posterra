"""Unit tests for the migration's rename rules (no cluster needed).

python3 -m pytest scripts/migrate-to-posterra
"""

import json

import migrate as m


def test_rename_rules():
    assert m.rename("loom-platform-admins") == "posterra-platform-admins"
    assert m.rename("data-loom-postgres-0") == "data-posterra-postgres-0"
    assert m.rename("loom-admin-password") == "posterra-admin-password"
    assert m.rename("LOOM_GATEWAY_KEY") == "POSTERRA_GATEWAY_KEY"
    assert m.rename("X-Loom-Trace-Id") == "X-Posterra-Trace-Id"
    assert m.rename("default-roles-loom") == "default-roles-posterra"
    assert m.rename("bloom filter") == "bloom filter"


def test_json_keys_rename_keys_not_values():
    text = json.dumps({"loom_key_id": "k1", "note": "loom_key_id stays as a value", "loom_managed": True})
    out = json.loads(m.json_keys(text))
    assert out == {"posterra_key_id": "k1", "note": "loom_key_id stays as a value", "posterra_managed": True}


def test_exact_names_whole_identifiers_only():
    names = ["loom-builders", "loom-platform-admins", "loom-admin"]
    text = json.dumps(["loom-builders", "loom-platform-admins", "loom-builders-extra", "my-loom-admin"])
    assert json.loads(m.exact_names(text, names)) == [
        "posterra-builders",
        "posterra-platform-admins",
        "loom-builders-extra",
        "my-loom-admin",
    ]
    assert m.exact_names("owner loom-admin.", names) == "owner posterra-admin."


def test_service_addresses():
    services = ["loom-ollama", "loom-mock-saas", "loom-litellm"]
    assert m.service_addresses("http://loom-ollama:11434", services) == "http://posterra-ollama:11434"
    assert m.service_addresses("http://loom-mock-saas/graph", services) == "http://posterra-mock-saas/graph"
    assert m.service_addresses("http://loom-mock-saas", services) == "http://posterra-mock-saas"
    assert (
        m.service_addresses("loom-litellm.loom.svc.cluster.local:4000", services)
        == "posterra-litellm.posterra.svc.cluster.local:4000"
    )
    # someone else's host that merely starts the same way is left alone
    assert (
        m.service_addresses("http://loom-ollama-backup.example.com", services)
        == "http://loom-ollama-backup.example.com"
    )


def test_studio_flow_renames_our_components_only():
    flow = {
        "nodes": [
            {
                "id": "LoomModel-14a33",
                "data": {
                    "type": "LoomModelComponent",
                    "id": "LoomModel-14a33",
                    "node": {
                        "template": {
                            "code": {
                                "value": "from loom_client import call\n"
                                "class LoomModelComponent: url = os.environ['LOOM_GATEWAY_URL']"
                            },
                            "prompt": {"value": "Summarise the loom weaving notes"},
                        }
                    },
                },
            },
            {
                "id": "ChatInput-aaaaa",
                "data": {"type": "ChatInput", "node": {"template": {"code": {"value": "x = 'loom'"}}}},
            },
        ],
        "edges": [
            {
                "source": "LoomModel-14a33",
                "sourceHandle": "{œdataTypeœ:œLoomModelœ,œidœ:œLoomModel-14a33œ}",
                "target": "ChatInput-aaaaa",
            }
        ],
    }
    out = m.studio_flow(json.loads(json.dumps(flow)))
    node = out["nodes"][0]
    assert node["id"] == "PosterraModel-14a33" and node["data"]["type"] == "PosterraModelComponent"
    code = node["data"]["node"]["template"]["code"]["value"]
    assert "posterra_client" in code and "PosterraModelComponent" in code and "POSTERRA_GATEWAY_URL" in code
    assert node["data"]["node"]["template"]["prompt"]["value"] == "Summarise the loom weaving notes"
    assert out["nodes"][1]["data"]["node"]["template"]["code"]["value"] == "x = 'loom'"  # not ours: untouched
    assert out["edges"][0]["source"] == "PosterraModel-14a33" and "LoomModel" not in out["edges"][0]["sourceHandle"]


def test_secret_keys_renamed_values_kept():
    data = {"loom-admin-password": "YWJj", "litellm-master-key": "c2stbG9vbS1tYXN0ZXI="}
    assert m.secret_data(data) == {"posterra-admin-password": "YWJj", "litellm-master-key": "c2stbG9vbS1tYXN0ZXI="}


def test_values_text():
    text = "baseDomain: loom.localtest.me\nplatform:\n  studio:\n    allowedGroups: [loom-builders]\n"
    assert (
        m.values_text(text)
        == "baseDomain: posterra.localtest.me\nplatform:\n  studio:\n    allowedGroups: [posterra-builders]\n"
    )


def test_litellm_sql_renames_keys_only():
    sql = m._litellm_sql()
    assert '"LiteLLM_SpendLogs"' in sql and "posterra_" in sql and "begin;" in sql


def test_history_never_rewritten():
    assert m.HISTORY_COLUMNS["audit_events"] is None
    assert {"prompt", "response"} <= m.HISTORY_COLUMNS["prompt_records"]


def test_row_updates_one_statement_per_row():
    """Two renamed columns in one row: one UPDATE (a second one by ctid would miss)."""
    rows = [
        {"id": "(0,2)", "v": {"groups": '["loom-builders"]', "decided_by": "loom-admin", "note": "loom of a weaver"}},
        {"id": "(0,3)", "v": {"groups": "[]", "decided_by": None, "note": "nothing"}},
    ]
    types = {"groups": "json", "decided_by": "text", "note": "text"}
    names = m.keycloak_names(m.Ctx())
    stmts = m.row_updates("key_requests", types, rows, names, [])
    assert stmts == [
        'update "key_requests" set "groups" = $posterra$["posterra-builders"]$posterra$::json, '
        "\"decided_by\" = $posterra$posterra-admin$posterra$::text where ctid = '(0,2)';"
    ]


def test_demo_addresses_renamed_real_ones_kept():
    names = m.keycloak_names(m.Ctx())
    assert m.exact_names("admin@loom.local", names) == "admin@posterra.local"
    assert m.exact_names("ann@loom.example.com", names) == "ann@loom.example.com"


def test_values_keep_an_organisations_domain():
    """Only the chart's default local domain is renamed; an organisation's DNS and
    certificates stay valid, even when its domain says loom."""
    text = "global:\n  baseDomain: loom.acme.com\n  tls:\n    secretName: loom-tls\n"
    out = m.values_text(text, "loom.acme.com")
    assert "baseDomain: loom.acme.com" in out and "secretName: posterra-tls" in out
    local = m.values_text("global:\n  baseDomain: loom.localtest.me\n", "loom.localtest.me")
    assert "baseDomain: posterra.localtest.me" in local
    assert m.new_domain("ai.example.com") == "ai.example.com"


def test_row_updates_domain_only_when_default():
    rows = [{"id": "(0,1)", "v": {"url": "https://console.loom.localtest.me/x"}}]
    assert m.row_updates("settings", {"url": "text"}, rows, [], [], "loom.localtest.me") == [
        'update "settings" set "url" = $posterra$https://console.posterra.localtest.me/x$posterra$::text '
        "where ctid = '(0,1)';"
    ]
    rows = [{"id": "(0,1)", "v": {"url": "https://console.loom.acme.com/x"}}]
    assert m.row_updates("settings", {"url": "text"}, rows, [], [], "loom.acme.com") == []


def test_studio_flows_from_templates_match_the_renamed_templates():
    """Flows saved from the 0.7.1 templates come out exactly as the rename tool turns
    the templates themselves (fixture: our nodes in full, others trimmed). The one
    exception is what a builder sees and may have changed: the example address."""
    import sys
    from pathlib import Path

    here = Path(__file__).parent
    sys.path.insert(0, str(here.parent / "rename"))
    import posterra_rename

    flows = json.loads((here / "fixtures" / "studio-flows-0.7.1.json").read_text())
    assert len(flows) == 4
    for name, flow in flows.items():
        old = json.dumps(flow, ensure_ascii=False)
        want = json.loads(posterra_rename.rename_text(old).replace("wiki/Posterra", "wiki/Loom"))
        got = m.studio_flow(json.loads(old))
        assert got == want, name
        text = json.dumps(got, ensure_ascii=False)
        assert "loom" not in text.lower().replace("wiki/loom", ""), name


def test_addons_carried_over_as_the_old_release_ran_them():
    """0.7 installs ran every add-on unless turned off; the move keeps exactly those."""
    out = m.addon_values({"langflow": {"enabled": True}, "langfuse": {"enabled": False}})
    assert "langflow:\n  enabled: true\n" in out
    assert "langfuse:\n  enabled: false\n" in out
    assert "observability:\n  enabled: true\n" in out  # missing means the old default, on
