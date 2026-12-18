#!/usr/bin/env python3
"""Build the Posterra Studio starter templates (deploy/helm/posterra/flows/*.json).

Templates are generated from a running Posterra Studio so that every node carries
the exact component code of the Langflow version in use. Re-run after
upgrading Langflow or changing a Posterra component:

    STUDIO_URL=http://localhost:7860 STUDIO_TOKEN=<Keycloak access token> \
        python scripts/build_templates.py

The token is a builder's access token (Studio accepts it in the
X-Forwarded-Access-Token header, as behind oauth2-proxy). Name templates as
arguments to rebuild only those, for example `python scripts/build_templates.py
it-help-desk`.

Every template uses only approved components and the Posterra Model, so it runs
with the agent's own gateway key once published. Prompts are short and
explicit because the default models are small.
"""

from __future__ import annotations

import copy
import json
import os
import sys
import urllib.request
import uuid
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "deploy" / "helm" / "posterra" / "flows"
URL = os.environ.get("STUDIO_URL", "http://localhost:7860").rstrip("/")
TOKEN = os.environ.get("STUDIO_TOKEN", "")

POSTERRA_MODEL = "ext:posterra:PosterraModelComponent@extra"
POSTERRA_KNOWLEDGE = "ext:posterra:PosterraKnowledgeComponent@extra"
POSTERRA_AGENT_CALL = "ext:posterra:PosterraAgentCallComponent@extra"
POSTERRA_CONNECTOR = "ext:posterra:PosterraConnectorComponent@extra"
# Local testing against a Studio without Keycloak: STUDIO_AUTH_HEADER=Authorization
# and STUDIO_TOKEN="Bearer <Langflow token>".
AUTH_HEADER = os.environ.get("STUDIO_AUTH_HEADER", "X-Forwarded-Access-Token")


def call(path: str, body: dict | None = None) -> dict:
    """Call the running Studio's API as the builder whose token is in STUDIO_TOKEN."""
    req = urllib.request.Request(
        URL + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={AUTH_HEADER: TOKEN, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


CATALOG: dict[str, dict] = {}


def component(key: str) -> dict:
    """A copy of a component's spec from the Studio's catalog, or exit when this Studio
    doesn't have it.
    """
    for comps in CATALOG.values():
        if isinstance(comps, dict) and key in comps:
            return copy.deepcopy(comps[key])
    raise SystemExit(f"Component {key} is not in this Studio. Is the Posterra catalog loaded?")


def handle(d: dict) -> str:
    """An edge handle as Langflow writes it in the flow JSON: compact JSON with œ in
    place of quotes.
    """
    return json.dumps(d, separators=(", ", ": ")).replace('"', "œ")


class Flow:
    """A Studio flow being built in code: nodes, notes and links, written out as a
    template file the chart ships.
    """

    def __init__(self, name: str, description: str, icon: str, tags: list[str]):
        self.name, self.description, self.icon, self.tags = name, description, icon, tags
        self.nodes: list[dict] = []
        self.edges: list[dict] = []

    def node(self, key: str, x: float, y: float, values: dict | None = None, tool: bool = False) -> str:
        """Add a component at (x, y) with these field values. With tool, the component
        is switched to tool mode through Studio's API, so an agent can call it.
        Returns the node id.
        """
        spec = component(key)
        for field, value in (values or {}).items():
            spec["template"][field]["value"] = value
        if tool:
            spec = call(
                "/api/v1/custom_component/update",
                {
                    "code": spec["template"]["code"]["value"],
                    "template": spec["template"],
                    "field": "tool_mode",
                    "field_value": True,
                    "tool_mode": True,
                },
            ) | {"key": spec.get("key", key)}
        short = key.split(":")[-2] if key.startswith("ext:") else key.replace(" ", "")
        nid = f"{short}-{uuid.uuid4().hex[:5]}"
        self.nodes.append(
            {
                "id": nid,
                "type": "genericNode",
                "position": {"x": x, "y": y},
                "data": {"id": nid, "type": key, "node": spec, "showNode": True},
                "selected": False,
                "dragging": False,
            }
        )
        return nid

    def prompt(self, x: float, y: float, template: str) -> str:
        """A Prompt Template; Studio turns each {variable} into an input to connect."""
        nid = self.node("Prompt Template", x, y, {"template": template})
        node = self._node(nid)["data"]["node"]
        res = call(
            "/api/v1/validate/prompt",
            {"name": "template", "template": template, "frontend_node": node},
        )
        self._node(nid)["data"]["node"] = res["frontend_node"]
        return nid

    def note(self, text: str, x: float, y: float, width: int = 380, height: int = 260) -> None:
        """Add a sticky note at (x, y), for the explanations templates carry."""
        nid = f"note-{uuid.uuid4().hex[:5]}"
        self.nodes.append(
            {
                "id": nid,
                "type": "noteNode",
                "position": {"x": x, "y": y},
                "data": {
                    "id": nid,
                    "type": "note",
                    "node": {
                        "description": text,
                        "display_name": "",
                        "documentation": "",
                        "template": {"backgroundColor": "neutral"},
                    },
                },
                "width": width,
                "height": height,
            }
        )

    def _node(self, nid: str) -> dict:
        """A node of this flow by id."""
        return next(n for n in self.nodes if n["id"] == nid)

    def link(self, src: str, output: str, dst: str, field: str) -> None:
        """Connect an output of one node to an input field of another, with the handles
        and types Studio expects.
        """
        s, t = self._node(src), self._node(dst)
        outputs = s["data"]["node"]["outputs"]
        out = next(o for o in outputs if o["name"] == output)
        if len(outputs) > 1 and not any(o.get("group_outputs") for o in outputs):
            # Ungrouped outputs share one handle, and Studio drops links from
            # any output other than the node's selected one (the first, unless
            # selected_output says otherwise), e.g. Posterra Model -> Agent.
            s["data"]["selected_output"] = output
        tf = t["data"]["node"]["template"][field]
        sh = {"dataType": s["data"]["type"], "id": src, "name": output, "output_types": out["types"]}
        th = {"fieldName": field, "id": dst, "inputTypes": tf.get("input_types") or [], "type": tf.get("type", "str")}
        sid, tid = handle(sh), handle(th)
        self.edges.append(
            {
                "id": f"reactflow__edge-{src}{sid.replace(' ', '')}-{dst}{tid.replace(' ', '')}",
                "source": src,
                "target": dst,
                "sourceHandle": sid,
                "targetHandle": tid,
                "data": {"sourceHandle": sh, "targetHandle": th},
                "animated": False,
                "className": "",
                "selected": False,
            }
        )

    def dump(self, filename: str) -> None:
        """Write the flow as a template file in deploy/helm/posterra/flows/."""
        doc = {
            "name": self.name,
            "description": self.description,
            "icon": self.icon,
            "is_component": False,
            "tags": self.tags,
            "endpoint_name": None,
            "data": {"nodes": self.nodes, "edges": self.edges, "viewport": {"x": 40, "y": 60, "zoom": 0.7}},
        }
        (OUT / filename).write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
        print(f"wrote {filename}: {len(self.nodes)} nodes, {len(self.edges)} links")


# ---------------------------------------------------------------- templates
def ask_your_documents() -> None:
    """Template: upload files and ask questions about them, with quoted sources."""
    f = Flow(
        "Ask your documents",
        "Upload files and ask questions about them. Answers quote the passages they come from.",
        "FileText",
        ["q-a", "rag", "posterra"],
    )
    chat = f.node("ChatInput", 0, 320)
    files = f.node("File", 0, -40)
    kb = f.node(POSTERRA_KNOWLEDGE, 420, 0, {"collection": "my-documents", "top_k": 4})
    prompt = f.prompt(
        840,
        120,
        (
            "Answer the question using only the passages below. "
            "If the passages don't contain the answer, say you don't know. "
            "Mention the passage numbers you used, like [1].\n\n"
            "Passages:\n{passages}\n\nQuestion: {question}\n\nAnswer:"
        ),
    )
    model = f.node(POSTERRA_MODEL, 1260, 120, {"temperature": 0.1})
    out = f.node("ChatOutput", 1680, 160)
    f.link(files, "message", kb, "documents")
    f.link(chat, "message", kb, "query")
    f.link(kb, "passages", prompt, "passages")
    f.link(chat, "message", prompt, "question")
    f.link(prompt, "prompt", model, "input_value")
    f.link(model, "text_output", out, "input_value")
    f.note(
        "## Ask your documents\n\n1. In **Read File**, upload your PDFs, Word files or text.\n"
        "2. Open the **Playground** and ask a question.\n\n"
        "**Posterra Knowledge** indexes the files once and finds the passages that match each question. "
        "**Posterra Model** writes the answer from those passages only.\n\n"
        "When you're happy, click **Publish**.",
        -40,
        -380,
    )
    f.dump("ask-your-documents.json")


def assistant_with_tools() -> None:
    """Template: a first chat agent with a calculator and the date."""
    f = Flow(
        "Assistant with tools",
        "A chat assistant that can do math and knows today's date. A good first agent.",
        "Bot",
        ["agents", "assistants", "posterra"],
    )
    chat = f.node("ChatInput", 0, 200)
    model = f.node(POSTERRA_MODEL, 0, -160)
    agent = f.node(
        "Agent",
        440,
        0,
        {
            "system_prompt": (
                "You are a helpful assistant for our team. Answer clearly and briefly. "
                "Use the calculator for any arithmetic and the date tool for questions about today."
            ),
            "add_calculator_tool": True,
            "add_current_date_tool": True,
        },
    )
    out = f.node("ChatOutput", 900, 120)
    f.link(model, "model_output", agent, "model")
    f.link(chat, "message", agent, "input_value")
    f.link(agent, "response", out, "input_value")
    f.note(
        "## Assistant with tools\n\nThe **Agent** decides when to use its tools. Its brain is the **Posterra Model**, "
        "which goes through the Posterra gateway, so your admin controls which model answers.\n\n"
        "Change the instructions in the Agent, then try it in the **Playground**.",
        -40,
        -500,
    )
    f.dump("assistant-with-tools.json")


def email_triage() -> None:
    """Template: classify an email, rate its urgency and draft a reply."""
    f = Flow(
        "Email triage",
        "Paste an email to get its category, how urgent it is and a draft reply.",
        "Mail",
        ["classification", "content-generation", "posterra"],
    )
    chat = f.node("ChatInput", 0, 120)
    prompt = f.prompt(
        420,
        80,
        (
            "You triage incoming email for a busy team.\n"
            "Read the email and reply in exactly this format:\n\n"
            "Category: one of Question, Request, Complaint, Invoice, Spam, Other\n"
            "Urgency: High, Medium or Low, with a reason in a few words\n"
            "Summary: one sentence\n"
            "Draft reply: a short, polite reply\n\n"
            "Email:\n{email}"
        ),
    )
    model = f.node(POSTERRA_MODEL, 840, 80, {"temperature": 0.1, "model_name": "agent-fast"})
    out = f.node("ChatOutput", 1260, 120)
    f.link(chat, "message", prompt, "email")
    f.link(prompt, "prompt", model, "input_value")
    f.link(model, "text_output", out, "input_value")
    f.note(
        "## Email triage\n\nPaste an email in the **Playground**. Edit the categories in the **Prompt Template** "
        "to match your team.\n\nIt uses the fast model alias, since sorting email doesn't need the big one.",
        -40,
        -300,
    )
    f.dump("email-triage.json")


def web_page_summary() -> None:
    """Template: ask about or summarise a web page. It fetches outside addresses, so it
    is opt-in and not in the default catalog (scripts/check_templates.py).
    """
    f = Flow(
        "Summarize a web page",
        "Ask questions about a web page, or get a summary of it.",
        "Globe",
        ["web-scraping", "q-a", "posterra"],
    )
    chat = f.node("ChatInput", 0, 320)
    page = f.node("URLComponent", 0, -60, {"urls": ["https://en.wikipedia.org/wiki/Large_language_model"]})
    prompt = f.prompt(
        460,
        100,
        (
            "Here is the text of a web page:\n\n{page}\n\n"
            "Using only that page, respond to: {request}\n"
            "If the request is just 'summarize', give five short bullet points."
        ),
    )
    model = f.node(POSTERRA_MODEL, 880, 100)
    out = f.node("ChatOutput", 1300, 140)
    page_out = next(o["name"] for o in f._node(page)["data"]["node"]["outputs"] if "Message" in o["types"])
    f.link(page, page_out, prompt, "page")
    f.link(chat, "message", prompt, "request")
    f.link(prompt, "prompt", model, "input_value")
    f.link(model, "text_output", out, "input_value")
    f.note(
        "## Summarize a web page\n\nPut the page address in **URL**, then ask in the **Playground**, for example "
        "*summarize* or *what does it say about pricing?*\n\nLong pages are cut to fit small models.",
        -40,
        -420,
    )
    f.dump("summarize-a-web-page.json")


def agent_team() -> None:
    """Template: a coordinator agent that hands questions to other published agents."""
    f = Flow(
        "Agent team",
        "A coordinator agent that hands questions to your other published agents.",
        "Users",
        ["agents", "multi-agent", "posterra"],
    )
    chat = f.node("ChatInput", 0, 260)
    model = f.node(POSTERRA_MODEL, 0, -120)
    call_node = f.node(POSTERRA_AGENT_CALL, 0, 560, tool=True)
    agent = f.node(
        "Agent",
        460,
        80,
        {
            "system_prompt": (
                "You coordinate a team of specialist agents. When a question matches a specialist, "
                "ask that agent with your tool and pass its answer back. Otherwise answer yourself, briefly."
            )
        },
    )
    out = f.node("ChatOutput", 920, 180)
    f.link(model, "model_output", agent, "model")
    f.link(call_node, "component_as_tool", agent, "tools")
    f.link(chat, "message", agent, "input_value")
    f.link(agent, "response", out, "input_value")
    f.note(
        "## Agent team\n\n1. Publish one or more agents first (for example *Ask your documents*).\n"
        "2. In **Posterra Agent Call**, pick the agent to call. Add one Agent Call per specialist.\n"
        "3. Describe each specialist in the tool's description so the coordinator knows when to use it.",
        -40,
        -480,
    )
    f.dump("agent-team.json")


def it_help_desk() -> None:
    """Template: an IT help desk agent on the ServiceNow knowledge base, tickets and
    Entra ID lookups through the Connector Hub.
    """
    f = Flow(
        "IT help desk",
        "Answers IT questions from the ServiceNow knowledge base, checks tickets and looks people up in Entra ID.",
        "LifeBuoy",
        ["agents", "it", "connectors", "posterra"],
    )
    chat = f.node("ChatInput", 0, 200)
    model = f.node(POSTERRA_MODEL, 0, -160)
    tickets = f.node(POSTERRA_CONNECTOR, 0, 560, tool=True)
    people = f.node(POSTERRA_CONNECTOR, 0, 960, tool=True)
    agent = f.node(
        "Agent",
        460,
        80,
        {
            "system_prompt": (
                "You are the IT help desk. First search the knowledge base for an answer. "
                "If someone asks about a ticket, look it up. Look people up in the directory when you need "
                "their manager or groups. Only open a new incident if the person asks you to. "
                "Answer briefly and say which article or ticket you used."
            )
        },
    )
    out = f.node("ChatOutput", 920, 180)
    f.link(model, "model_output", agent, "model")
    f.link(tickets, "component_as_tool", agent, "tools")
    f.link(people, "component_as_tool", agent, "tools")
    f.link(chat, "message", agent, "input_value")
    f.link(agent, "response", out, "input_value")
    f.note(
        "## IT help desk\n\n1. In the first **Posterra Connector**, pick your ServiceNow connection, and in the "
        "second your Entra ID connection. Click the refresh button if the list is empty.\n"
        "2. Pick the **Actions** the agent may use, or leave them empty for all it's allowed.\n"
        "3. Try it in the **Playground**, for example *my VPN keeps dropping*.\n\n"
        "While the agent is a draft it can only read. Publish it to let it open incidents, "
        "if your admin allows changes.",
        -40,
        -500,
    )
    f.dump("it-help-desk.json")


def observable_chat_bot() -> None:
    """Template: a chat bot through the gateway with an observability checklist."""
    f = Flow(
        "Observable chat bot",
        "A gateway-backed chat bot with a built-in observability checklist.",
        "Bot",
        ["posterra", "bot", "observability"],
    )
    chat = f.node("ChatInput", 0, 100)
    prompt = f.prompt(
        380,
        100,
        "Answer the user's request clearly and briefly. If you lack information, say so.\n\nRequest: {request}",
    )
    model = f.node(POSTERRA_MODEL, 800, 100, {"model_name": "agent-default", "max_tokens": 256})
    out = f.node("ChatOutput", 1220, 100)
    f.link(chat, "message", prompt, "request")
    f.link(prompt, "prompt", model, "input_value")
    f.link(model, "text_output", out, "input_value")
    f.note(
        "## Verify this bot\n\n"
        "1. Try a synthetic prompt in the Playground.\n"
        "2. Publish with a clear name and the intended workspace.\n"
        "3. Call the published endpoint once and confirm that its agent key recorded usage.\n"
        "4. In Agents or Gateway, check model, tokens and cost. "
        "Open Grafana for latency or errors and Langfuse for model traces.\n\n"
        "Use the Posterra Model component to keep model calls under gateway policy and budget.",
        -20,
        -280,
        height=310,
    )
    f.dump("observable-chat-bot.json")


def draft_and_review_bot() -> None:
    """Template: draft an answer, then have a second model call review it before a
    person sees it.
    """
    f = Flow(
        "Draft and review bot",
        "Draft a response, then run a separate review model call before presenting it to a human.",
        "ClipboardCheck",
        ["posterra", "bot", "observability", "review"],
    )
    chat = f.node("ChatInput", 0, 140)
    draft_prompt = f.prompt(
        380,
        140,
        "Write a short draft for the request below. Do not invent facts.\n\nRequest: {request}",
    )
    draft = f.node(
        POSTERRA_MODEL,
        800,
        140,
        {"model_name": "agent-default", "temperature": 0.2, "max_tokens": 512},
    )
    review_prompt = f.prompt(
        1220,
        140,
        "Review the draft against the original request. Identify unsupported claims and missing requirements. "
        "Return an outcome of Ready for human review or Needs attention, followed by notes and the draft.\n\n"
        "Original request: {request}\n\nDraft: {draft}",
    )
    review = f.node(
        POSTERRA_MODEL,
        1640,
        140,
        {"model_name": "agent-default", "temperature": 0, "max_tokens": 768},
    )
    out = f.node("ChatOutput", 2060, 140)
    f.link(chat, "message", draft_prompt, "request")
    f.link(draft_prompt, "prompt", draft, "input_value")
    f.link(chat, "message", review_prompt, "request")
    f.link(draft, "text_output", review_prompt, "draft")
    f.link(review_prompt, "prompt", review, "input_value")
    f.link(review, "text_output", out, "input_value")
    f.note(
        "## Draft and review\n\n"
        "The first Posterra Model drafts. The second reviews the draft against the original request. "
        "Keep both stages on approved gateway aliases.\n\n"
        "Run a synthetic example, publish, and look for both calls under the published agent's key. "
        "Compare their token usage and duration in the model traces. "
        "Treat the review output as a recommendation for a person.",
        -20,
        -280,
        height=280,
    )
    f.dump("draft-and-review-bot.json")


TEMPLATES = {
    "ask-your-documents": ask_your_documents,
    "assistant-with-tools": assistant_with_tools,
    "email-triage": email_triage,
    "summarize-a-web-page": web_page_summary,
    "agent-team": agent_team,
    "it-help-desk": it_help_desk,
    "observable-chat-bot": observable_chat_bot,
    "draft-and-review-bot": draft_and_review_bot,
}


def main() -> None:
    """Rebuild the named templates (all of them by default) against a running Studio."""
    if not TOKEN:
        sys.exit("Set STUDIO_TOKEN to a builder's access token.")
    wanted = sys.argv[1:] or list(TEMPLATES)
    unknown = [w for w in wanted if w not in TEMPLATES]
    if unknown:
        sys.exit(f"Unknown templates: {', '.join(unknown)}. Choose from {', '.join(TEMPLATES)}.")
    CATALOG.update(call("/api/v1/all"))
    OUT.mkdir(parents=True, exist_ok=True)
    for name in wanted:
        TEMPLATES[name]()


if __name__ == "__main__":
    main()
