"""Read agent definitions from the platforms where agents are built.

Most agent platforms don't send telemetry anywhere Posterra can see, but every
one keeps a definition of each agent: who made it, which models and tools it
uses, what it can reach and who can talk to it. Posterra reads those on a
schedule, so the inventory stays current without exports. Each agent is marked
with how much Posterra knows about it (``telemetry``: ``config`` for these).

- **Copilot Studio**: each Power Platform environment's Dataverse Web API
  (``GET {env}/api/data/v9.2/bots``, and ``botcomponents`` for each agent's
  topics, actions and knowledge), signed in as an Entra ID app (client
  credentials) that is an application user in the environment.
- **Salesforce Agentforce**: ``SELECT FIELDS(STANDARD) FROM BotDefinition``
  over the REST query API, signed in with the OAuth client credentials flow of
  a connected app (or an access token), and the creators' emails from ``User``.
- **Databricks**: Mosaic AI agent endpoints from
  ``GET /api/2.0/serving-endpoints`` (endpoints whose task starts with
  ``agent/`` or whose name starts with ``agents_``, as Agent Framework names
  them), with a personal access token or a service principal (OAuth M2M).
- **ServiceNow**: AI Agent Studio agents in ``sn_aia_agent`` over the Table API,
  with their tools from ``sn_aia_agent_tool_m2m``.
- **Amazon Bedrock**: Bedrock Agents (``POST /agents/`` on
  ``bedrock-agent.{region}.amazonaws.com``, then ``GET /agents/{id}/`` for the
  model and the draft's action groups) and AgentCore runtimes
  (``POST /runtimes/`` on ``bedrock-agentcore-control.{region}.amazonaws.com``),
  signed with AWS Signature Version 4 as a read-only IAM user. The owner comes
  from an ``owner`` tag when there is one.
- **Google Vertex AI**: Agent Engine agents (``reasoningEngines`` in each
  location of a project), signed in as a service account with a JSON key.
- **Azure AI Foundry**: each project's agents (``GET {project}/agents``,
  api-version ``v1``, audience ``https://ai.azure.com``), signed in as an Entra
  ID app with access to the project.

Field names that a platform doesn't document are read defensively: a missing
field leaves that detail empty rather than failing the read.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

MAX_PAGES = 50
_transport: httpx.AsyncBaseTransport | None = None

PLATFORMS = {
    "copilot-studio": "Microsoft Copilot Studio",
    "salesforce": "Salesforce Agentforce",
    "databricks": "Databricks Mosaic AI",
    "servicenow": "ServiceNow AI agents",
    "bedrock": "Amazon Bedrock",
    "vertex": "Google Vertex AI",
    "foundry": "Azure AI Foundry",
}
# What each platform signs in with (secrets are stored encrypted)
SECRETS = {
    "copilot-studio": ("client_secret",),
    "salesforce": ("client_secret",),
    "databricks": ("token",),
    "servicenow": ("password",),
    "bedrock": ("secret_access_key",),
    "vertex": ("service_account_json",),
    "foundry": ("client_secret",),
}


class DiscoveryError(RuntimeError):
    """A platform couldn't be read. The message says what to fix and is shown to the
    admin.
    """


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Tests route platform calls to fakes."""
    global _transport
    _transport = transport


async def _send(client: httpx.AsyncClient, method: str, url: str, platform: str, **kw: Any) -> Any:
    """Call a platform's API and return its JSON, or DiscoveryError naming the platform
    and what went wrong (unreachable, refused credentials, other status, not JSON).
    """
    name = PLATFORMS[platform]
    try:
        r = await client.request(method, url, timeout=30, **kw)
    except httpx.HTTPError as exc:
        raise DiscoveryError(f"Couldn't reach {name} at {httpx.URL(url).host} ({exc.__class__.__name__}).") from exc
    if r.status_code in (401, 403):
        raise DiscoveryError(f"{name} refused the credentials ({r.status_code}). Check the app's access.")
    if r.status_code >= 400:
        raise DiscoveryError(f"{name} answered {r.status_code}: {r.text[:200]}")
    try:
        return r.json()
    except ValueError as exc:
        raise DiscoveryError(f"{name} didn't answer with JSON.") from exc


async def _token(client: httpx.AsyncClient, url: str, platform: str, **kw: Any) -> str:
    """An access token from a platform's token endpoint, or DiscoveryError."""
    body = await _send(client, "POST", url, platform, **kw)
    token = body.get("access_token") if isinstance(body, dict) else None
    if not token:
        raise DiscoveryError(f"{PLATFORMS[platform]} didn't return an access token.")
    return str(token)


def _when(value: Any) -> str:
    """An ISO time from an ISO string or epoch seconds or milliseconds."""
    if value in (None, ""):
        return ""
    if isinstance(value, int | float):
        n = float(value)
        return datetime.fromtimestamp(n / 1000 if n > 1e11 else n, UTC).isoformat()
    return str(value)


def _contains(data: Any, *needles: str) -> bool:
    """True when any of the words appears in the data, ignoring case."""
    text = data if isinstance(data, str) else json.dumps(data or "")
    return any(n.lower() in text.lower() for n in needles)


# ------------------------------------------------------------------ Copilot Studio
async def _copilot_studio(
    cfg: dict[str, Any], secret: dict[str, str], client: httpx.AsyncClient
) -> list[dict[str, Any]]:
    """Agents (bots) in each Copilot Studio (Dataverse) environment, signed in as the
    app registration.
    """
    envs = [e.strip().rstrip("/") for e in cfg.get("environments") or [] if str(e).strip()]
    if not envs:
        raise DiscoveryError("Add at least one environment URL, like https://contoso.crm.dynamics.com.")
    tenant = cfg.get("tenant_id", "")
    login = cfg.get("login_url") or "https://login.microsoftonline.com"
    agents: list[dict[str, Any]] = []
    for env in envs:
        token = await _token(
            client,
            f"{login}/{tenant}/oauth2/v2.0/token",
            "copilot-studio",
            data={
                "grant_type": "client_credentials",
                "client_id": cfg.get("client_id", ""),
                "client_secret": secret.get("client_secret", ""),
                "scope": f"{env}/.default",
            },
        )
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "OData-Version": "4.0",
            "Prefer": 'odata.include-annotations="OData.Community.Display.V1.FormattedValue"',
        }
        bots: list[dict[str, Any]] = []
        url: str | None = f"{env}/api/data/v9.2/bots?$expand=createdby($select=internalemailaddress,fullname)"
        for _ in range(MAX_PAGES):
            if not url:
                break
            body = await _send(client, "GET", url, "copilot-studio", headers=headers)
            bots += body.get("value") or []
            url = body.get("@odata.nextLink")
        host = httpx.URL(env).host
        for b in bots:
            bid = b.get("botid") or ""
            comps: list[dict[str, Any]] = []
            try:
                body = await _send(
                    client,
                    "GET",
                    f"{env}/api/data/v9.2/botcomponents?$filter=_parentbotid_value eq {bid}"
                    "&$select=name,componenttype,data,description",
                    "copilot-studio",
                    headers=headers,
                )
                comps = body.get("value") or []
            except DiscoveryError:
                comps = []  # the app can read agents but not their parts: keep what we have
            actions = [
                c
                for c in comps
                if _contains(c.get("data"), "InvokeConnectorAction", "HttpRequestAction", "InvokeFlowAction")
            ]
            knowledge = [c for c in comps if _contains(c.get("data"), "KnowledgeSource", "SearchAndSummarize")]
            auth = str(b.get("authenticationmode@OData.Community.Display.V1.FormattedValue") or "")
            creator = b.get("createdby") or {}
            published = b.get("publishedon") or b.get("published")
            agents.append(
                {
                    "id": f"{host}:{bid}",
                    "name": b.get("name") or bid,
                    "owner": creator.get("internalemailaddress") or "",
                    "environment": host,
                    "description": "",
                    "writes_to": ["Power Platform connectors"] if actions else [],
                    "data_classes": ["knowledge sources"] if knowledge else [],
                    "url": f"https://copilotstudio.microsoft.com/environments/{host}/bots/{bid}",
                    "telemetry": "config",
                    "public": auth.lower().startswith("no auth") or b.get("authenticationmode") == 1,
                    "access": auth,
                    "state": "published" if published else "draft",
                    "actions": len(actions),
                    "updated_at": _when(b.get("modifiedon")),
                }
            )
    return agents


# ------------------------------------------------------------------ Salesforce
async def _salesforce(cfg: dict[str, Any], secret: dict[str, str], client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Agentforce agents in a Salesforce org, with a stored access token or the client
    credentials flow.
    """
    base = (cfg.get("instance_url") or "").rstrip("/")
    if not base:
        raise DiscoveryError("Add the org's My Domain URL, like https://acme.my.salesforce.com.")
    version = cfg.get("api_version") or "v62.0"
    token = secret.get("access_token") or await _token(
        client,
        f"{base}/services/oauth2/token",
        "salesforce",
        data={
            "grant_type": "client_credentials",
            "client_id": cfg.get("client_id", ""),
            "client_secret": secret.get("client_secret", ""),
        },
    )
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    async def query(soql: str) -> list[dict[str, Any]]:
        """Every row of a SOQL query, following nextRecordsUrl up to MAX_PAGES pages."""
        out: list[dict[str, Any]] = []
        url: str | None = f"{base}/services/data/{version}/query"
        params: dict[str, Any] | None = {"q": soql}
        for _ in range(MAX_PAGES):
            if not url:
                break
            body = await _send(client, "GET", url, "salesforce", params=params, headers=headers)
            out += body.get("records") or []
            nxt = body.get("nextRecordsUrl")
            url, params = (f"{base}{nxt}" if nxt else None), None
        return out

    bots = await query("SELECT FIELDS(STANDARD) FROM BotDefinition LIMIT 200")
    creators = sorted({b.get("CreatedById") for b in bots if b.get("CreatedById")})
    people: dict[str, str] = {}
    if creators:
        ids = ",".join(f"'{i}'" for i in creators if str(i).isalnum())
        try:
            for u in await query(f"SELECT Id, Email FROM User WHERE Id IN ({ids})"):
                people[u.get("Id", "")] = u.get("Email") or ""
        except DiscoveryError:
            pass  # no access to User: owners stay empty
    host = httpx.URL(base).host
    agents = []
    for b in bots:
        kind = " ".join(str(b.get(k) or "") for k in ("Type", "AgentType"))
        agents.append(
            {
                "id": f"{host}:{b.get('Id')}",
                "name": b.get("MasterLabel") or b.get("DeveloperName") or b.get("Id"),
                "owner": people.get(b.get("CreatedById") or "", ""),
                "environment": host,
                "description": b.get("Description") or "",
                "data_classes": ["customer records"],
                "url": f"{base}/lightning/setup/EinsteinCopilot/{b.get('Id')}/edit",
                "telemetry": "config",
                "platform_type": kind.strip(),
                "updated_at": _when(b.get("LastModifiedDate")),
            }
        )
    return agents


# ------------------------------------------------------------------ Databricks
def _is_agent_endpoint(e: dict[str, Any]) -> bool:
    """True for a Databricks serving endpoint that serves an agent (its task, name or
    tags say so).
    """
    task = str(e.get("task") or "")
    tags = {str(t.get("key") or "").lower() for t in e.get("tags") or []}
    return task.startswith("agent/") or str(e.get("name") or "").startswith("agents_") or "agent" in tags


async def _databricks(cfg: dict[str, Any], secret: dict[str, str], client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Agents served from a Databricks workspace, with a personal access token or a
    service principal.
    """
    host = (cfg.get("host") or "").rstrip("/")
    if not host:
        raise DiscoveryError("Add the workspace URL, like https://adb-1234567890.12.azuredatabricks.net.")
    token = secret.get("token", "")
    if cfg.get("client_id"):
        token = await _token(
            client,
            f"{host}/oidc/v1/token",
            "databricks",
            auth=(cfg["client_id"], secret.get("token", "")),
            data={"grant_type": "client_credentials", "scope": "all-apis"},
        )
    body = await _send(
        client, "GET", f"{host}/api/2.0/serving-endpoints", "databricks", headers={"Authorization": f"Bearer {token}"}
    )
    agents = []
    for e in body.get("endpoints") or []:
        if not _is_agent_endpoint(e):
            continue
        models: list[str] = []
        providers: set[str] = set()
        entities = (e.get("config") or {}).get("served_entities") or []
        for se in entities:
            if se.get("external_model"):
                em = se["external_model"]
                models.append(str(em.get("name") or ""))
                providers.add(str(em.get("provider") or "").lower())
            elif se.get("foundation_model"):
                models.append(str(se["foundation_model"].get("name") or ""))
            else:
                v = se.get("entity_version") or se.get("model_version")
                models.append(f"{se.get('entity_name') or se.get('model_name')}" + (f" v{v}" if v else ""))
        gw = e.get("ai_gateway") or {}
        logged = bool(
            (gw.get("inference_table_config") or {}).get("enabled")
            or (gw.get("usage_tracking_config") or {}).get("enabled")
        )
        agents.append(
            {
                "id": f"{httpx.URL(host).host}:{e.get('id') or e.get('name')}",
                "name": e.get("name") or "",
                "owner": e.get("creator") or "",
                "environment": httpx.URL(host).host,
                "description": e.get("description") or "",
                "models": [m for m in models if m],
                "providers": sorted(p for p in providers if p),
                "url": f"{host}/ml/endpoints/{e.get('name')}",
                "telemetry": "logged" if logged else "config",
                "state": str((e.get("state") or {}).get("ready") or "").lower(),
                "updated_at": _when(e.get("last_updated_timestamp")),
            }
        )
    return agents


# ------------------------------------------------------------------ ServiceNow
async def _servicenow(cfg: dict[str, Any], secret: dict[str, str], client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """AI agents defined in a ServiceNow instance (Now Assist AI Agent Studio), with
    basic sign-in.
    """
    base = (cfg.get("instance_url") or "").rstrip("/")
    if not base:
        raise DiscoveryError("Add the instance URL, like https://acme.service-now.com.")
    auth = (cfg.get("username", ""), secret.get("password", ""))
    headers = {"Accept": "application/json"}
    rows: list[dict[str, Any]] = []
    offset = 0
    for _ in range(MAX_PAGES):
        body = await _send(
            client,
            "GET",
            f"{base}/api/now/table/sn_aia_agent",
            "servicenow",
            params={"sysparm_limit": 500, "sysparm_offset": offset, "sysparm_display_value": "false"},
            headers=headers,
            auth=auth,
        )
        page = body.get("result") or []
        rows += page
        if len(page) < 500:
            break
        offset += 500
    tools: dict[str, int] = {}
    try:
        body = await _send(
            client,
            "GET",
            f"{base}/api/now/table/sn_aia_agent_tool_m2m",
            "servicenow",
            params={"sysparm_limit": 5000, "sysparm_fields": "agent"},
            headers=headers,
            auth=auth,
        )
        for t in body.get("result") or []:
            ref = t.get("agent")
            aid = ref.get("value") if isinstance(ref, dict) else ref
            if aid:
                tools[aid] = tools.get(aid, 0) + 1
    except DiscoveryError:
        pass  # no access to the tools table: tool counts stay empty
    host = httpx.URL(base).host
    return [
        {
            "id": f"{host}:{r.get('sys_id')}",
            "name": r.get("name") or r.get("sys_id"),
            "owner": r.get("sys_created_by") or "",
            "environment": host,
            "description": r.get("description") or "",
            "writes_to": ["ServiceNow records"] if tools.get(r.get("sys_id") or "") else [],
            "data_classes": ["IT service records"],
            "url": f"{base}/now/agent-studio/agent/{r.get('sys_id')}",
            "telemetry": "config",
            "actions": tools.get(r.get("sys_id") or "", 0),
            "platform_type": r.get("agent_type") or "",
            "updated_at": _when(r.get("sys_updated_on")),
        }
        for r in rows
        if r.get("sys_id")
    ]


# ------------------------------------------------------------------ Amazon Bedrock
def _sigv4(
    method: str, url: str, body: bytes, region: str, service: str, key_id: str, secret: str, token: str = ""
) -> dict[str, str]:
    """Headers for an AWS Signature Version 4 request."""
    u = httpx.URL(url)
    amz_date = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    day = amz_date[:8]
    headers = {"host": u.host, "x-amz-date": amz_date, "x-amz-content-sha256": hashlib.sha256(body).hexdigest()}
    if token:
        headers["x-amz-security-token"] = token
    # Services other than S3 sign the path as sent, encoded once more
    path = quote(u.raw_path.decode().split("?")[0] or "/", safe="/-_.~")
    query = "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(u.params.multi_items()))
    names = sorted(headers)
    canonical = "\n".join(
        [
            method,
            path,
            query,
            "".join(f"{n}:{headers[n].strip()}\n" for n in names),
            ";".join(names),
            headers["x-amz-content-sha256"],
        ]
    )
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = f"AWS4{secret}".encode()
    for part in (day, region, service, "aws4_request"):
        k = hmac.new(k, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={';'.join(names)}, Signature={sig}"
    )
    del headers["host"]
    return headers


async def _bedrock(cfg: dict[str, Any], secret: dict[str, str], client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Bedrock agents in each AWS region, with AWS keys signed by SigV4."""
    regions = [r.strip() for r in cfg.get("regions") or [] if str(r).strip()]
    if not regions:
        raise DiscoveryError("Add at least one AWS region, like us-east-1.")
    key_id, key = cfg.get("access_key_id", ""), secret.get("secret_access_key", "")

    async def call(region: str, host: str, service: str, method: str, path: str, payload: Any = None) -> Any:
        """A SigV4-signed call to an AWS API in one region."""
        url = f"https://{host}{path}"
        body = json.dumps(payload).encode() if payload is not None else b""
        headers = _sigv4(method, url, body, region, service, key_id, key, secret.get("session_token", ""))
        if payload is not None:
            headers["content-type"] = "application/json"
        return await _send(client, method, url, "bedrock", content=body, headers=headers)

    agents: list[dict[str, Any]] = []
    for region in regions:
        host = f"bedrock-agent.{region}.amazonaws.com"
        summaries: list[dict[str, Any]] = []
        token: str | None = None
        for _ in range(MAX_PAGES):
            body = await call(
                region,
                host,
                "bedrock",
                "POST",
                "/agents/",
                {"maxResults": 100, **({"nextToken": token} if token else {})},
            )
            summaries += body.get("agentSummaries") or []
            token = body.get("nextToken")
            if not token:
                break
        for a in summaries:
            aid = a.get("agentId") or ""
            detail: dict[str, Any] = {}
            groups: list[dict[str, Any]] = []
            tags: dict[str, Any] = {}
            try:
                detail = (await call(region, host, "bedrock", "GET", f"/agents/{aid}/")).get("agent") or {}
                groups = (
                    await call(
                        region,
                        host,
                        "bedrock",
                        "POST",
                        f"/agents/{aid}/agentversions/DRAFT/actiongroups/",
                        {"maxResults": 100},
                    )
                ).get("actionGroupSummaries") or []
                if detail.get("agentArn"):
                    tags = (
                        await call(region, host, "bedrock", "GET", f"/tags/{quote(detail['agentArn'], safe='')}")
                    ).get("tags") or {}
            except DiscoveryError:
                pass  # can list agents but not read them: keep the summary
            model = str(detail.get("foundationModel") or "")
            enabled = [g for g in groups if str(g.get("actionGroupState") or "ENABLED").upper() == "ENABLED"]
            agents.append(
                {
                    "id": f"{region}:{aid}",
                    "name": a.get("agentName") or aid,
                    "owner": str(tags.get("owner") or tags.get("Owner") or ""),
                    "environment": region,
                    "description": a.get("description") or "",
                    "models": [model.rsplit("/", 1)[-1]] if model else [],
                    "providers": ["bedrock"],
                    "writes_to": ["AWS Lambda action groups"] if enabled else [],
                    "url": f"https://{region}.console.aws.amazon.com/bedrock/home?region={region}#/agents/{aid}",
                    "telemetry": "config",
                    "state": str(a.get("agentStatus") or "").lower(),
                    "actions": len(enabled),
                    "platform_type": "Bedrock Agent" + (" with guardrail" if a.get("guardrailConfiguration") else ""),
                    "updated_at": _when(a.get("updatedAt")),
                }
            )
        # AgentCore: agents people host themselves on Bedrock
        ac_host = f"bedrock-agentcore-control.{region}.amazonaws.com"
        token = None
        try:
            for _ in range(MAX_PAGES):
                q = "?maxResults=100" + (f"&nextToken={quote(token, safe='')}" if token else "")
                body = await call(region, ac_host, "bedrock-agentcore", "POST", f"/runtimes/{q}")
                for r in body.get("agentRuntimes") or []:
                    rid = r.get("agentRuntimeId") or ""
                    agents.append(
                        {
                            "id": f"{region}:{rid}",
                            "name": r.get("agentRuntimeName") or rid,
                            "owner": "",
                            "environment": region,
                            "description": r.get("description") or "",
                            "providers": ["bedrock"],
                            "url": f"https://{region}.console.aws.amazon.com/bedrock-agentcore/home?region={region}#/agents/{rid}",
                            "telemetry": "config",
                            "state": str(r.get("status") or "").lower(),
                            "platform_type": "AgentCore runtime",
                            "updated_at": _when(r.get("lastUpdatedAt")),
                        }
                    )
                token = body.get("nextToken")
                if not token:
                    break
        except DiscoveryError:
            pass  # AgentCore isn't in this region, or the user can't read it
    return agents


# ------------------------------------------------------------------ Google Vertex AI
async def _google_token(sa: dict[str, Any], client: httpx.AsyncClient) -> str:
    """An access token for a Google service account from its JSON key (a signed JWT
    exchanged at the token URI).
    """
    import jwt as pyjwt

    uri = sa.get("token_uri") or "https://oauth2.googleapis.com/token"
    now_s = int(time.time())
    try:
        assertion = pyjwt.encode(
            {
                "iss": sa["client_email"],
                "scope": "https://www.googleapis.com/auth/cloud-platform",
                "aud": uri,
                "iat": now_s,
                "exp": now_s + 3600,
            },
            sa["private_key"],
            algorithm="RS256",
            headers={"kid": sa.get("private_key_id", "")},
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise DiscoveryError("The service account key isn't a valid JSON key file.") from exc
    return await _token(
        client,
        uri,
        "vertex",
        data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
    )


async def _vertex(cfg: dict[str, Any], secret: dict[str, str], client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Vertex AI agents (Agent Engine reasoning engines) in each location of a Google
    Cloud project.
    """
    try:
        sa = json.loads(secret.get("service_account_json") or "")
    except ValueError as exc:
        raise DiscoveryError("Paste the service account's JSON key.") from exc
    if not isinstance(sa, dict):
        raise DiscoveryError("Paste the service account's JSON key.")
    project = cfg.get("project_id") or sa.get("project_id") or ""
    locations = [x.strip() for x in cfg.get("locations") or [] if str(x).strip()] or ["us-central1"]
    if not project:
        raise DiscoveryError("Add the Google Cloud project ID.")
    headers = {"Authorization": f"Bearer {await _google_token(sa, client)}"}
    agents: list[dict[str, Any]] = []
    for loc in locations:
        base = f"https://{loc}-aiplatform.googleapis.com/v1/projects/{project}/locations/{loc}/reasoningEngines"
        page = ""
        for _ in range(MAX_PAGES):
            body = await _send(
                client,
                "GET",
                base,
                "vertex",
                params={"pageSize": 100, **({"pageToken": page} if page else {})},
                headers=headers,
            )
            for e in body.get("reasoningEngines") or []:
                eid = str(e.get("name") or "").rsplit("/", 1)[-1]
                labels = e.get("labels") or {}
                spec = e.get("spec") or {}
                agents.append(
                    {
                        "id": f"{project}:{loc}:{eid}",
                        "name": e.get("displayName") or eid,
                        "owner": str(labels.get("owner") or "").replace("_at_", "@").replace("_dot_", "."),
                        "environment": f"{project} · {loc}",
                        "description": e.get("description") or "",
                        "providers": ["vertex"],
                        "url": f"https://console.cloud.google.com/vertex-ai/agents/locations/{loc}/agent-engines/{eid}?project={project}",
                        "telemetry": "config",
                        "platform_type": " ".join(["Agent Engine", str(spec.get("agentFramework") or "")]).strip(),
                        "updated_at": _when(e.get("updateTime")),
                    }
                )
            page = body.get("nextPageToken") or ""
            if not page:
                break
    return agents


# ------------------------------------------------------------------ Azure AI Foundry
async def _foundry(cfg: dict[str, Any], secret: dict[str, str], client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Agents in each Azure AI Foundry project, signed in as the app registration."""
    projects = [p.strip().rstrip("/") for p in cfg.get("projects") or [] if str(p).strip()]
    if not projects:
        raise DiscoveryError(
            "Add at least one project endpoint, like https://contoso.services.ai.azure.com/api/projects/sales."
        )
    login = cfg.get("login_url") or "https://login.microsoftonline.com"
    token = await _token(
        client,
        f"{login}/{cfg.get('tenant_id', '')}/oauth2/v2.0/token",
        "foundry",
        data={
            "grant_type": "client_credentials",
            "client_id": cfg.get("client_id", ""),
            "client_secret": secret.get("client_secret", ""),
            "scope": "https://ai.azure.com/.default",
        },
    )
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    agents: list[dict[str, Any]] = []
    for proj in projects:
        u = httpx.URL(proj)
        pname = u.path.rstrip("/").rsplit("/", 1)[-1]
        after = ""
        for _ in range(MAX_PAGES):
            params = {
                "api-version": cfg.get("api_version") or "v1",
                "limit": 100,
                **({"after": after} if after else {}),
            }
            body = await _send(client, "GET", f"{proj}/agents", "foundry", params=params, headers=headers)
            items = body if isinstance(body, list) else body.get("data") or body.get("value") or []
            for a in items:
                latest = ((a.get("versions") or {}).get("latest") or {}) if isinstance(a.get("versions"), dict) else {}
                definition = latest.get("definition") or a.get("definition") or {}
                model = a.get("model") or definition.get("model") or ""
                tools = a.get("tools") or definition.get("tools") or []
                kinds = [str(t.get("type") or "") for t in tools if isinstance(t, dict)]
                acting = [
                    k
                    for k in kinds
                    if k not in ("file_search", "code_interpreter", "bing_grounding", "azure_ai_search")
                ]
                meta = a.get("metadata") or latest.get("metadata") or {}
                name = a.get("name") or a.get("id") or ""
                agents.append(
                    {
                        "id": f"{u.host}:{pname}:{a.get('id') or name}",
                        "name": name,
                        "owner": str(meta.get("owner") or ""),
                        "environment": f"{u.host.split('.')[0]} · {pname}",
                        "description": a.get("description") or latest.get("description") or "",
                        "models": [str(model)] if model else [],
                        "providers": ["azure-openai"],
                        "writes_to": sorted(set(acting)),
                        "data_classes": ["knowledge sources"]
                        if set(kinds) & {"file_search", "azure_ai_search"}
                        else [],
                        "url": "https://ai.azure.com/",
                        "telemetry": "config",
                        "state": str(latest.get("status") or ""),
                        "actions": len(acting),
                        "platform_type": str(definition.get("kind") or "prompt agent"),
                        "updated_at": _when(a.get("updated_at") or latest.get("created_at") or a.get("created_at")),
                    }
                )
            more = isinstance(body, dict) and body.get("has_more")
            after = str(body.get("last_id") or "") if more else ""
            if not after:
                break
    return agents


PULLERS = {
    "copilot-studio": _copilot_studio,
    "salesforce": _salesforce,
    "databricks": _databricks,
    "servicenow": _servicenow,
    "bedrock": _bedrock,
    "vertex": _vertex,
    "foundry": _foundry,
}


async def discover(platform: str, cfg: dict[str, Any], secret: dict[str, str]) -> list[dict[str, Any]]:
    """Read the agents on a platform; DiscoveryError for platforms Posterra can't read
    yet.
    """
    if platform not in PULLERS:
        raise DiscoveryError(f"Posterra can't read agents from {platform} yet. Import an export instead.")
    async with httpx.AsyncClient(transport=_transport) as client:
        return await PULLERS[platform](cfg, secret, client)
