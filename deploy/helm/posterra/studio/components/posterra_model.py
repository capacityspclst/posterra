from typing import Any

from langchain_openai import ChatOpenAI
from lfx.base.models.model import LCModelComponent
from lfx.field_typing import LanguageModel
from lfx.field_typing.range_spec import RangeSpec
from lfx.inputs.inputs import DropdownInput, IntInput, SliderInput
from posterra_client import (
    PosterraError,
    alias_names,
    check_alias,
    flow_id_of,
    flow_key,
    gateway_url,
    session_id_of,
    trace_headers,
)

DEFAULT_ALIASES = ["agent-default", "agent-fast"]


class PosterraModelComponent(LCModelComponent):
    """A Studio language model that calls the gateway with the agent's own key, so its
    usage counts against the agent's budget and policies.
    """

    display_name = "Posterra Model"
    description = "A language model approved by your admin. Usage counts against this agent's budget."
    icon = "sparkles"
    name = "PosterraModel"
    # The gateway is an OpenAI-compatible endpoint. Studio's provider policy
    # approves only this provider, so the gateway is the only way to a model.
    model_provider_id = "openai-compatible"

    inputs = [
        *LCModelComponent.get_base_inputs(),
        DropdownInput(
            name="model_name",
            display_name="Model",
            info=(
                "Model aliases set up by your admin. They can switch the model behind an alias "
                "without you changing anything."
            ),
            options=DEFAULT_ALIASES,
            value=DEFAULT_ALIASES[0],
            refresh_button=True,
            real_time_refresh=True,
        ),
        SliderInput(
            name="temperature",
            display_name="Creativity",
            info="Lower is more focused and repeatable. Higher is more varied.",
            value=0.2,
            range_spec=RangeSpec(min=0, max=1, step=0.05),
        ),
        IntInput(
            name="max_tokens",
            display_name="Longest answer (tokens)",
            info="0 lets the model decide.",
            value=0,
            advanced=True,
            range_spec=RangeSpec(min=0, max=32000),
        ),
        IntInput(name="timeout", display_name="Timeout (seconds)", value=300, advanced=True),
    ]

    def update_build_config(self, build_config: dict, field_value: Any, field_name: str | None = None) -> dict:
        """Offer the chat aliases this installation has, keeping the choice valid."""
        if field_name in (None, "model_name"):
            options = alias_names("chat", DEFAULT_ALIASES)
            build_config["model_name"]["options"] = options
            if build_config["model_name"].get("value") not in options:
                build_config["model_name"]["value"] = options[0]
        return build_config

    def build_model(self) -> LanguageModel:  # type: ignore[type-var]
        """A chat model on the gateway with this agent's key, tagged with the agent and
        session and joined to the run's trace. Baggage isn't sent, since the gateway
        can be reached from outside.
        """
        flow_id = flow_id_of(self)
        try:
            info = flow_key(flow_id)
            check_alias(info, self.model_name)
            base_url = gateway_url()
        except PosterraError as exc:
            raise ValueError(str(exc)) from exc
        metadata = {
            "posterra_flow_id": flow_id or "",
            "posterra_key_alias": info.get("key_alias", ""),
            "session_id": session_id_of(self) or "",
            "tags": ["posterra-studio", "published" if info.get("published") else "draft"],
        }
        return ChatOpenAI(
            model=self.model_name,
            base_url=base_url,
            api_key=info["key"],
            temperature=self.temperature,
            max_tokens=self.max_tokens or None,
            timeout=self.timeout or None,
            max_retries=1,
            streaming=bool(self.stream),
            extra_body={"metadata": metadata},
            # Joins the gateway's span to this agent run's trace. Baggage is
            # not sent to the gateway (it is reachable from outside).
            default_headers={k: v for k, v in trace_headers().items() if k != "baggage"},
        )

    def _get_exception_message(self, e: Exception) -> str:
        """A plain message for budget and model-access errors from the gateway."""
        text = str(e)
        if "budget" in text.lower():
            return "This agent has used its budget for now. Ask your admin to raise it."
        if "not allowed" in text.lower() or "key not allowed" in text.lower():
            return "This agent isn't allowed to use that model. Pick another one, or ask your admin."
        return text
