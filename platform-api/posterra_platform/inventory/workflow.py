"""Read-only projection of a saved Studio graph for Agent Fleet."""

from typing import Any

MODEL_COMPONENTS = {
    "ext:posterra:PosterraModelComponent@extra",
    "PosterraModelComponent",
    "OpenAIModel",
    "AnthropicModel",
    "AzureChatOpenAIModel",
    "OllamaModel",
    "GoogleGenerativeAIModel",
    "LanguageModel",
}
MODEL_INPUTS = {"model", "llm", "language_model"}
TOOL_INPUTS = {"tools", "tool"}


def _object(value: Any) -> dict:
    """The value if it is a dict, otherwise an empty dict."""
    return value if isinstance(value, dict) else {}


def saved_workflow(flow: dict, aliases: set[str]) -> dict:
    """A saved Studio flow as the steps and links Agent Fleet draws: notes left out,
    model components marked with their alias when it is a known one.
    """
    graph = _object(flow.get("data"))
    ids = {}
    nodes = []
    raw_nodes = graph.get("nodes")
    raw_edges = graph.get("edges")
    for raw in raw_nodes if isinstance(raw_nodes, list) else []:
        node = _object(raw)
        data = _object(node.get("data"))
        source_id = node.get("id")
        component = data.get("type")
        if (
            not isinstance(source_id, str)
            or source_id in ids
            or not isinstance(component, str)
            or component.lower() == "note"
            or node.get("type") == "noteNode"
        ):
            continue
        definition = _object(data.get("node"))
        label = definition.get("display_name")
        kind = "model" if component in MODEL_COMPONENTS else "step"
        ident = str(len(nodes))
        ids[source_id] = ident
        model_field = _object(_object(definition.get("template")).get("model_name"))
        alias = model_field.get("value")
        nodes.append(
            {
                "id": ident,
                "label": (label if isinstance(label, str) and label.strip() else component)[:120],
                "kind": kind,
                "alias": alias if kind == "model" and isinstance(alias, str) and alias in aliases else "",
            }
        )

    edges = []
    seen = set()
    by_id = {node["id"]: node for node in nodes}
    for raw in raw_edges if isinstance(raw_edges, list) else []:
        edge = _object(raw)
        source, target = edge.get("source"), edge.get("target")
        if not isinstance(source, str) or not isinstance(target, str) or source not in ids or target not in ids:
            continue
        a, b = ids[source], ids[target]
        handles = _object(edge.get("data"))
        field = _object(handles.get("targetHandle")).get("fieldName")
        output = _object(handles.get("sourceHandle")).get("name")
        label = ""
        if isinstance(field, str) and field in MODEL_INPUTS and by_id[a]["kind"] in ("model", "model_binding"):
            label = "Model input"
            if output == "model_output":
                by_id[a]["kind"] = "model_binding"
                by_id[b]["kind"] = "model"
                by_id[b]["alias"] = by_id[a]["alias"]
        elif isinstance(field, str) and field in TOOL_INPUTS:
            label = "Tool input"
        elif output in ("true_result", "false_result"):
            label = "True" if output == "true_result" else "False"
        if (a, b, label) not in seen:
            edges.append({"source": a, "target": b, "label": label})
            seen.add((a, b, label))
    return {"nodes": nodes, "edges": edges}
