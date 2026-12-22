"""Steps that point a discovered tool at Posterra once it has a Posterra key."""

from __future__ import annotations

from typing import Any


def steps(setup: str, gateway_url: str, key: str, models: list[str]) -> list[dict[str, str]]:
    """How to point a tool at Posterra, step by step with the gateway URL, the key and
    the models: for Anthropic-style tools, Cursor, or any OpenAI-compatible tool.
    """
    gw = gateway_url.rstrip("/")
    model = models[0] if models else "agent-default"
    names = ", ".join(models) or model
    if setup == "anthropic":
        return [
            {
                "title": "Claude Code and the Anthropic SDKs",
                "text": f"Set these where the tool runs. Ask for a Posterra alias ({names}) as the model.",
                "code": f"export ANTHROPIC_BASE_URL={gw}\nexport ANTHROPIC_AUTH_TOKEN={key}\n"
                f"export ANTHROPIC_MODEL={model}",
            },
            _remove_old("Anthropic"),
        ]
    if setup == "cursor":
        return [
            {
                "title": "In Cursor",
                "text": "Open Settings, then Models. Paste the key as the OpenAI API key, turn on Override OpenAI "
                f"Base URL, and add the Posterra aliases ({names}) as custom models.",
                "code": f"Base URL: {gw}/v1\nAPI key:  {key}",
            },
            {
                "title": "What still goes to Cursor",
                "text": "Chat with your own key goes through Posterra. Tab completion and some agent features "
                "still use "
                "Cursor's own service: decide whether to sanction its business plan for those.",
                "code": "",
            },
        ]
    # OpenAI-compatible: the OpenAI SDKs and most tools (Continue, Cline, Aider, Open WebUI, LibreChat)
    return [
        {
            "title": "OpenAI SDKs and OpenAI-compatible tools",
            "text": f"Set these where the tool runs. Ask for a Posterra alias ({names}) as the model.",
            "code": f"export OPENAI_BASE_URL={gw}/v1\nexport OPENAI_API_KEY={key}",
        },
        {
            "title": "Python example",
            "text": "",
            "code": "from openai import OpenAI\n\n"
            f'client = OpenAI(base_url="{gw}/v1", api_key="{key}")\n'
            f'client.chat.completions.create(model="{model}", messages=[{{"role": "user", "content": "Hi"}}])',
        },
        _remove_old("provider"),
    ]


def _remove_old(vendor: str) -> dict[str, str]:
    """The last step: revoke the team's own vendor key once traffic shows on the
    Posterra key.
    """
    return {
        "title": "Then retire the old key",
        "text": f"Once traffic shows on the Posterra key, revoke the team's own {vendor} key "
        "so spend can't bypass Posterra.",
        "code": "",
    }


def sanction_steps(app: dict[str, Any]) -> list[dict[str, str]]:
    """What to do about an app Posterra can't route: move people to a company plan with
    the right data terms and mark it sanctioned.
    """
    return [
        {
            "title": "Sanction a company plan",
            "text": f"{app['name']} runs on its own service, so Posterra can't carry its traffic. If people need it, "
            "move them to a company plan with the data terms you want, and mark it sanctioned here.",
            "code": "",
        },
        {
            "title": "Or offer a Posterra agent instead",
            "text": "Build the same job in Posterra Studio (a chat assistant over your models) and point people to it. "
            "Its use then has budgets, policy and the legal record.",
            "code": "",
        },
    ]
