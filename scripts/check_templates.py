#!/usr/bin/env python3
"""Check the starter templates (deploy/helm/posterra/flows/*.json):

- every template only uses components in the default approved Studio catalog
  (platform-api/posterra_platform/routers/studio.py), except the opt-in templates
  below, which admins approve together with the components they name,
- Posterra components carry the current code from deploy/helm/posterra/studio/components,
  so Studio doesn't flag them as outdated (run scripts/build_templates.py),
- links survive loading in Studio: a link from a node whose outputs share one
  handle must come from the node's selected output, or Studio drops it.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
studio = ast.parse((ROOT / "platform-api/posterra_platform/routers/studio.py").read_text())
catalog = next(
    ast.literal_eval(node.value)
    for node in ast.walk(studio)
    if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "DEFAULT_CATALOG"
)
allowed = set(catalog["components"])
# Shipped, but not approved by default: each needs these components, which
# fetch web addresses, so an admin approves both on the Studio page after
# allowing Studio to reach the internet (networkPolicy.studio.internet).
OPT_IN = {"summarize_a_web_page": {"URLComponent"}}
COMPONENTS = ROOT / "deploy/helm/posterra/studio/components"
POSTERRA_FILES = {
    "ext:posterra:PosterraModelComponent@extra": "posterra_model.py",
    "ext:posterra:PosterraKnowledgeComponent@extra": "posterra_knowledge.py",
    "ext:posterra:PosterraAgentCallComponent@extra": "posterra_agent_call.py",
    "ext:posterra:PosterraConnectorComponent@extra": "posterra_connector.py",
}


def problems(flow: dict) -> list[str]:
    """What is wrong with a template flow: Posterra components whose code is older than
    the component files, and links Studio would drop because they come from an
    output that isn't selected.
    """
    out = []
    nodes = {n["id"]: n for n in flow["data"]["nodes"]}
    for n in nodes.values():
        name = POSTERRA_FILES.get(n["data"].get("type", ""))
        if name and n["data"]["node"]["template"]["code"]["value"] != (COMPONENTS / name).read_text():
            out.append(f"{n['id']} has outdated code for {name}")
    for e in flow["data"]["edges"]:
        src = nodes[e["source"]]["data"]
        outputs = src["node"].get("outputs") or []
        name = e["data"]["sourceHandle"]["name"]
        shared = len(outputs) > 1 and not any(o.get("group_outputs") for o in outputs)
        selected = src.get("selected_output") or (outputs[0]["name"] if outputs else None)
        if shared and name != selected:
            out.append(f"link {e['source']}.{name} -> {e['target']} is dropped by Studio (selected output: {selected})")
    return out


failed = False
for path in sorted((ROOT / "deploy/helm/posterra/flows").glob("*.json")):
    flow = json.loads(path.read_text())
    used = {n["data"]["type"] for n in flow["data"]["nodes"] if n.get("type") == "genericNode"}
    bad = sorted(t for t in used if t not in allowed and not t.startswith("ext:posterra:"))
    key = flow["name"].lower().replace(" ", "_")
    if key in OPT_IN:
        if key in catalog["templates"] or OPT_IN[key] & allowed:
            print(f"{path.name}: opt-in template {key} or its components are approved by default")
            failed = True
            continue
        bad = sorted(set(bad) - OPT_IN[key])
    if bad:
        print(f"{path.name}: not in the approved catalog: {', '.join(bad)}")
        failed = True
    elif key not in catalog["templates"] and key not in OPT_IN:
        print(f"{path.name}: template {key} is not approved by default")
        failed = True
    elif issues := problems(flow):
        print(f"{path.name}: " + "; ".join(issues))
        failed = True
    else:
        print(f"{path.name}: ok ({len(used)} components{', opt-in' if key in OPT_IN else ''})")
sys.exit(1 if failed else 0)
