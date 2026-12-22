import json
from typing import Any

from langchain_core.tools import StructuredTool
from lfx.custom.custom_component.component import Component
from lfx.inputs.inputs import DropdownInput, MessageTextInput, StrInput
from lfx.schema.data import Data
from lfx.schema.json_schema import create_input_schema_from_json_schema
from lfx.template.field.base import Output
from posterra_client import PosterraError, connections, flow_id_of, run_connector

NONE = "No connections available"


def _label(c: dict[str, Any]) -> str:
    """How a connection appears in the picker: its name and id."""
    return f"{c['name']} · {c['id']}"


class PosterraConnectorComponent(Component):
    """A Studio component for a business system connection an admin approved for this
    agent. In Tool Mode each allowed action becomes a tool; otherwise it runs one
    action with JSON arguments.
    """

    display_name = "Posterra Connector"
    description = (
        "Use a business system your admin connected, such as Entra ID, ServiceNow, Workday or Salesforce. "
        "Turn on Tool Mode and connect it to an agent: the agent gets this connection's actions as tools, and you "
        "can switch each one off under Actions."
    )
    icon = "plug"
    name = "PosterraConnector"
    # Tool Mode gives this component a Toolset output with one tool per action.
    add_tool_output = True

    inputs = [
        DropdownInput(
            name="connection",
            display_name="Connection",
            info="Connections your admin approved for this agent.",
            options=[NONE],
            value=NONE,
            refresh_button=True,
            real_time_refresh=True,
        ),
        DropdownInput(
            name="action",
            display_name="Action to run",
            info="Without an agent: the action the Result output runs.",
            options=[],
            value="",
            advanced=True,
        ),
        MessageTextInput(
            name="arguments",
            display_name="Arguments (JSON)",
            info='Without an agent: the action\'s arguments, for example {"query": "vpn"}.',
            value="{}",
            advanced=True,
        ),
        # Hidden input that only exists so the Tool Mode switch shows on the node.
        StrInput(name="tool_mode_trigger", display_name="", show=False, tool_mode=True, required=False),
    ]

    outputs = [Output(display_name="Result", name="result", method="run_action")]

    # ------------------------------------------------------------ helpers
    def _posterra_connections(self) -> list[dict[str, Any]]:
        """The connections this agent may use, with their allowed actions."""
        try:
            return connections(flow_id_of(self))
        except PosterraError as exc:
            raise ValueError(str(exc)) from exc

    def _posterra_selected(self) -> dict[str, Any]:
        """The connection picked, if this agent may still use it."""
        choice = (self.connection or "").strip()
        if not choice or choice == NONE:
            raise ValueError("Pick a connection. If the list is empty, ask your admin to approve one for this agent.")
        conn_id = choice.rsplit("·", 1)[-1].strip()
        for c in self._posterra_connections():
            if c["id"] == conn_id:
                return c
        raise ValueError(f"{choice} isn't available to this agent any more. Ask your admin.")

    def update_build_config(self, build_config: dict, field_value: Any, field_name: str | None = None) -> dict:
        """Offer the connections this agent may use, and the actions of the one picked."""
        if field_name in (None, "connection"):
            try:
                conns = connections(flow_id_of(self))
            except PosterraError:
                conns = []
            options = [_label(c) for c in conns] or [NONE]
            build_config["connection"]["options"] = options
            if build_config["connection"].get("value") not in options:
                build_config["connection"]["value"] = options[0]
            chosen = next((c for c in conns if _label(c) == build_config["connection"]["value"]), None)
            names = [a["name"] for a in chosen["actions"]] if chosen else []
            build_config["action"]["options"] = names
            if build_config["action"].get("value") not in names:
                build_config["action"]["value"] = names[0] if names else ""
        return build_config

    # ------------------------------------------------------------ tools
    async def _get_tools(self) -> list[StructuredTool]:
        """One tool per allowed action of the connection, each run through the
        Connector Hub. Write actions say they make changes, and errors come back as
        text the agent can read.
        """
        conn = self._posterra_selected()
        flow_id = flow_id_of(self)
        tools = []
        for a in conn["actions"]:

            def call(_action: str = a["name"], **kwargs: Any) -> str:
                """Run the action through the Connector Hub and return its result as JSON,
                or the error as text."""
                try:
                    result = run_connector(conn["id"], _action, kwargs, flow_id)
                except PosterraError as exc:
                    return f"Error: {exc}"
                return json.dumps(result, default=str)

            note = " This makes changes." if a["write"] else ""
            tools.append(
                StructuredTool.from_function(
                    func=call,
                    name=f"{conn['id']}_{a['name']}".replace("-", "_")[:64],
                    description=f"{a['description']} ({conn['name']}).{note}",
                    args_schema=create_input_schema_from_json_schema(a["params"]),
                    tags=[a["name"]],
                )
            )
        if not tools:
            raise ValueError(f"{conn['name']} has no actions this agent may use. Ask your admin.")
        return tools

    # ------------------------------------------------------------ direct run
    def run_action(self) -> Data:
        """Run the chosen action once with the JSON arguments given."""
        conn = self._posterra_selected()
        action = (self.action or "").strip()
        if not action:
            raise ValueError("Pick an action to run.")
        try:
            args = json.loads(self.arguments or "{}")
        except ValueError as exc:
            raise ValueError("The arguments aren't valid JSON.") from exc
        try:
            result = run_connector(conn["id"], action, args, flow_id_of(self))
        except PosterraError as exc:
            raise ValueError(str(exc)) from exc
        self.status = json.dumps(result, default=str)[:300]
        return Data(data=result if isinstance(result, dict) else {"result": result})
