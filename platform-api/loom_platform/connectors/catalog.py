"""The connectors Posterra ships with."""

from __future__ import annotations

from . import mcp_remote, msgraph, rest, salesforce, servicenow, workday
from .base import Connector

CONNECTORS: dict[str, Connector] = {
    c.type: c
    for c in (
        msgraph.CONNECTOR,
        servicenow.CONNECTOR,
        workday.CONNECTOR,
        salesforce.CONNECTOR,
        rest.CONNECTOR,
        mcp_remote.CONNECTOR,
    )
}


def get(type_: str) -> Connector | None:
    """The connector of this type, or None."""
    return CONNECTORS.get(type_)
