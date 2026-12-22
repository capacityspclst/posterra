from typing import Any

from lfx.custom.custom_component.component import Component
from lfx.inputs.inputs import DropdownInput, MessageTextInput
from lfx.schema.message import Message
from lfx.template.field.base import Output
from posterra_client import PosterraError, flow_id_of, published_agents, run_agent, session_id_of

NONE = "No published agents yet"


class PosterraAgentCallComponent(Component):
    """A Studio component that asks another published agent and returns its answer. As
    a tool, it lets agents work as a team.
    """

    display_name = "Posterra Agent Call"
    description = "Ask another published agent. Give it to an agent as a tool to build a team of agents."
    icon = "users"
    name = "PosterraAgentCall"

    inputs = [
        DropdownInput(
            name="agent",
            display_name="Agent",
            info="Agents published in Posterra.",
            options=[NONE],
            value=NONE,
            refresh_button=True,
            real_time_refresh=True,
        ),
        MessageTextInput(
            name="message",
            display_name="Message",
            info="What to send. When an agent uses this as a tool, the agent writes the message.",
            tool_mode=True,
        ),
    ]

    outputs = [Output(display_name="Answer", name="answer", method="call_agent")]

    def update_build_config(self, build_config: dict, field_value: Any, field_name: str | None = None) -> dict:
        """Offer the published agents to call."""
        if field_name in (None, "agent"):
            try:
                agents = published_agents()
            except PosterraError:
                agents = []
            own = flow_id_of(self)
            options = [f"{a['name']} · {a['flow_id'][:8]}" for a in agents if a["flow_id"] != own]
            build_config["agent"]["options"] = options or [NONE]
            if build_config["agent"].get("value") not in build_config["agent"]["options"]:
                build_config["agent"]["value"] = build_config["agent"]["options"][0]
        return build_config

    def _posterra_target(self) -> str:
        """The flow id of the agent picked, if it is still published."""
        choice = (self.agent or "").strip()
        if not choice or choice == NONE:
            raise ValueError("Pick a published agent to call.")
        prefix = choice.rsplit("·", 1)[-1].strip()
        for a in published_agents():
            if a["flow_id"].startswith(prefix):
                return a["flow_id"]
        raise ValueError(f"{choice} is no longer published.")

    def call_agent(self) -> Message:
        """Send the message to the agent picked and return its answer. An agent can't
        call itself.
        """
        text = (self.message or "").strip()
        if not text:
            raise ValueError("There is no message to send.")
        try:
            target = self._posterra_target()
            if target == flow_id_of(self):
                raise ValueError("An agent can't call itself.")
            answer = run_agent(target, text, flow_id_of(self), session_id_of(self))
        except PosterraError as exc:
            raise ValueError(str(exc)) from exc
        self.status = answer[:200]
        return Message(text=answer)
