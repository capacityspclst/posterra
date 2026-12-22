import json

import pytest
from sqlalchemy import select

from posterra_platform import db
from posterra_platform.adapters.kube import vllm_manifests
from posterra_platform.adapters.litellm import deployment_params, plan_deployments, spend_to_tokens, tokens_to_budget
from posterra_platform.audit import _clean
from posterra_platform.auth import principal_from_claims
from posterra_platform.gateway import reconcile, seed

SEED = {
    "servers": [
        {"id": "vllm", "name": "vLLM", "kind": "openai", "url": "http://vllm:8000/v1"},
        {"id": "ollama", "name": "Ollama", "kind": "ollama", "url": "http://ollama:11434"},
    ],
    "aliases": [
        {"name": "agent-default", "type": "chat", "server": "vllm", "model": "gpt-oss-120b"},
        {"name": "agent-reasoning", "type": "chat", "server": "vllm", "model": "gpt-oss-120b"},
        {"name": "agent-fast", "type": "chat", "server": "ollama", "model": "qwen3:8b"},
        {"name": "embed-default", "type": "embedding", "server": "ollama", "model": "bge-m3"},
    ],
    "fallbacks": [{"alias": "agent-default", "to": ["agent-fast", "missing"]}],
}


class FakeGateway:
    def __init__(self):
        self.deployments = []
        self.fallbacks = None
        self.n = 0

    async def managed_deployments(self):
        return list(self.deployments)

    async def add_deployment(self, alias, params, info):
        self.n += 1
        self.deployments.append(
            {
                "model_name": alias,
                "litellm_params": params,
                "model_info": {**info, "id": f"d{self.n}", "posterra_managed": True},
            }
        )

    async def delete_deployment(self, dep_id):
        self.deployments = [d for d in self.deployments if d["model_info"]["id"] != dep_id]

    async def set_fallbacks(self, fallbacks):
        self.fallbacks = fallbacks


@pytest.fixture
async def session(tmp_path):
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    await db.create_schema()
    async with db.sessions()() as s:
        yield s


def test_deployment_params():
    assert deployment_params("ollama", "http://o:11434/", "qwen3:8b", "chat") == {
        "model": "ollama_chat/qwen3:8b",
        "api_base": "http://o:11434",
    }
    assert deployment_params("ollama", "http://o:11434", "bge-m3", "embedding")["model"] == "ollama/bge-m3"
    p = deployment_params("openai", "http://v:8000", "m", "chat")
    assert p["api_base"] == "http://v:8000/v1" and p["model"] == "hosted_vllm/m"


def test_budget_units():
    assert tokens_to_budget(0) is None
    assert tokens_to_budget(250_000) == 0.25
    assert spend_to_tokens(0.25) == 250_000


def test_plan_keeps_unchanged_and_replaces_moved():
    desired = [("a", {"model": "x", "api_base": "u"}, {"posterra_model_id": "1"})]
    actual = [
        {
            "model_name": "a",
            "litellm_params": {"model": "x", "api_base": "u"},
            "model_info": {"id": "keep", "posterra_model_id": "1"},
        },
        {
            "model_name": "a",
            "litellm_params": {"model": "old", "api_base": "u"},
            "model_info": {"id": "drop", "posterra_model_id": "0"},
        },
        {
            "model_name": "a",
            "litellm_params": {"model": "x", "api_base": "u"},
            "model_info": {"id": "dup", "posterra_model_id": "1"},
        },
    ]
    add, delete = plan_deployments(desired, actual)
    assert add == [] and sorted(delete) == ["drop", "dup"]


async def test_seed_and_reconcile(session):
    assert await seed(session, json.dumps(SEED)) is True
    assert await seed(session, json.dumps(SEED)) is False  # only once
    gw = FakeGateway()
    result = await reconcile(session, gw)
    assert result["added"] == 4
    assert gw.fallbacks == [{"agent-default": ["agent-fast"]}]  # unknown alias dropped
    # same model shared by two aliases is one model record
    models = (await session.scalars(select(db.Model))).all()
    assert len(models) == 3
    # idempotent
    assert (await reconcile(session, gw))["added"] == 0


async def test_switch_alias_adds_before_removing(session):
    await seed(session, json.dumps(SEED))
    gw = FakeGateway()
    await reconcile(session, gw)
    fast = next(d for d in gw.deployments if d["model_name"] == "agent-fast")["model_info"]["posterra_model_id"]
    alias = await session.get(db.Alias, "agent-default")
    alias.model_ids = [fast]
    await session.commit()
    result = await reconcile(session, gw)
    assert result == {"added": 1, "removed": 1, "fallbacks": [{"agent-default": ["agent-fast"]}]}
    default = [d for d in gw.deployments if d["model_name"] == "agent-default"]
    assert len(default) == 1 and default[0]["litellm_params"]["model"] == "ollama_chat/qwen3:8b"


async def test_not_ready_models_are_left_out(session):
    await seed(session, json.dumps(SEED))
    m = (await session.scalars(select(db.Model).where(db.Model.served_name == "bge-m3"))).one()
    m.status = "pulling"
    await session.commit()
    gw = FakeGateway()
    await reconcile(session, gw)
    assert "embed-default" not in {d["model_name"] for d in gw.deployments}


def test_principal_roles_and_groups():
    p = principal_from_claims(
        {
            "sub": "1",
            "preferred_username": "dana",
            "roles": ["posterra-builder"],
            "groups": ["/workspaces/claims", "posterra-builders", "support"],
            "posterra_group_paths": ["/workspaces/support", "/unrelated/support"],
        }
    )
    assert p.has("posterra-builder") and not p.has("posterra-platform-admin")
    assert p.groups == {"workspaces/claims", "workspaces/support", "posterra-builders", "support"}


def test_audit_never_stores_secrets():
    assert _clean(
        {
            "api_key": "sk-1",
            "nested": {"password": "x"},
            "changes": [{"token": "synthetic", "token_id": "id"}, [{"client_secret": "synthetic"}]],
            "name": "ok",
        }
    ) == {
        "api_key": "***",
        "nested": {"password": "***"},
        "changes": [{"token": "***", "token_id": "id"}, [{"client_secret": "***"}]],
        "name": "ok",
    }


def test_vllm_manifests():
    objs = vllm_manifests(
        release="posterra",
        model_id="abcdef123456",
        source="Qwen/Qwen3-8B",
        served_name="qwen3-8b",
        image="vllm:x",
        settings={"gpu_memory_utilization": 0.3, "max_model_len": 8192, "tool_parser": "hermes", "gpus": 1},
    )
    kinds = [o["kind"] for o in objs]
    assert kinds == ["PersistentVolumeClaim", "Deployment", "Service"]
    dep = objs[1]
    args = dep["spec"]["template"]["spec"]["containers"][0]["args"]
    assert "--gpu-memory-utilization" in args and "0.3" in args and "--enable-auto-tool-choice" in args
    assert dep["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"]["nvidia.com/gpu"] == 1
    assert dep["metadata"]["name"] == "posterra-vllm-qwen3-8b-abcdef"


def test_chat_text_reads_first_chat_message():
    from posterra_platform.adapters.langflow import chat_text

    result = {"outputs": [{"outputs": [{"results": {"message": {"text": "Hello from the agent"}}}]}]}
    assert chat_text(result) == "Hello from the agent"
    assert chat_text({"outputs": []}) == ""


def test_catalog_defaults_keep_raw_providers_out():
    from posterra_platform.config import Settings
    from posterra_platform.routers.studio import configured

    cat = configured(Settings(studio_catalog=""))
    assert "LanguageModelComponent" not in cat["components"]
    assert "CustomComponent" not in cat["components"]
    assert cat["providers"] == ["openai-compatible"]
    custom = configured(Settings(studio_catalog='{"components": ["ChatInput"]}'))
    assert custom["components"] == ["ChatInput"] and custom["templates"]
