# ADR-0014: Rego policies on an OPA sidecar, with built-in detectors and replay on the prompt record

**Status:** Accepted · **Date:** 2026-11-30

## Context

The architecture names Open Policy Agent as Posterra's policy engine. The roadmap (item 4) asks for one policy language enforced at the gateway, Connector Hub actions, MCP tool calls and published agents, with guardrails (personal data, secrets, jailbreaks) as policy inputs, and for every policy to be tried on the last 30 days of real calls before it goes live. Posterra keeps every gateway call in the hash-chained prompt record (ADR-0009), which makes that replay possible.

## Decision

- **Rego v1, one module per policy.** A policy defines `deny contains reason` and `redact contains entity`. Posterra owns the package line (`posterra.policies.<name>`), so a policy can't overwrite another's rules or Posterra's own modules.
- **OPA runs as a sidecar of the Platform API**, listening on localhost only. The Platform API pushes the live modules through OPA's REST API, checks for changes every 5 seconds (so every replica's sidecar converges), and reloads them when OPA comes back empty after a restart. One query, `data.posterra.main.result`, returns every policy's answer.
- **The gateway asks the Platform API, not OPA.** A LiteLLM pre-call hook posts the call to `/internal/policy/check`. The Platform API runs the detectors, resolves where the model alias can send the call (cloud or local, fallbacks included) and asks OPA. This keeps detectors and alias data in one place and gives one enforcement API for the other points.
- **Detectors are built in and open source.** They are regular expressions with checksums (Luhn, IBAN) and a weighted phrase list for jailbreaks, and they use Presidio's entity names. Policies get counts, never matched text, so decisions and replays don't copy personal data.
- **Draft, replay, publish.** Edits are drafts. A replay evaluates the draft on the prompt record in the background, in batches of 500 per OPA query, and keeps counts and up to 200 example call ids on the policy. Publishing requires a replay of that exact draft, or an explicit override that the audit log records. Published policies run in **monitor** (log only) or **enforce** mode.
- **Fail open by default** when the Platform API can't be reached in 3 seconds, configurable per install. Failing closed would stop all model calls whenever the Platform API restarts.
- **rego-cpp for development and tests.** Without an OPA URL, the same modules run in-process on rego-cpp, in a forkserver worker process so a crash in it can't take the API down. CI runs the policy tests on both rego-cpp and a real OPA server.

## Consequences

- Admins can see a policy's exact effect on real traffic before enforcing it. Replays are as good as the record: calls whose content retention purged are counted but not checked.
- Each chat call gets one extra in-cluster hop (gateway → Platform API → OPA on localhost) when at least one policy is live. With none live, the Platform API answers at once.
- Regex detectors miss what they don't pattern-match, such as names and addresses. A Presidio analyzer can add types later without policy changes.
- rego-cpp and OPA can differ at the edges (rego-cpp has no regex flags). Production uses OPA, and the dual CI run catches drift in Posterra's own modules.

## Addendum: connector actions (#17)

- **One more point, not three.** Connector Hub actions, MCP tool calls and Studio agents' tool calls all go through `hub.invoke`, so that is the second enforcement point (`point: connector`), with `via` (`flow`, `mcp`, `console`) and `agent_stage` telling them apart. Published agents' model calls already reach the gateway point with the agent on the key.
- **Policies choose their points.** Each policy has `points` (`gateway`, `connector`), saved with the draft and applied on publish. Rules written for model calls, such as models per workspace, would misfire on actions (no model), so templates default to the point they were written for.
- **The Hub asks the Platform API**, like the gateway, because OPA runs next to the Platform API and the detectors live there. It fails open or closed with the same setting.
- **Deny only at the connector point.** Rewriting arguments would change what the action does without the caller knowing, so redaction applies to model calls only.
- **Replay uses the Hub's call log**, which keeps no arguments by design. Replays of connector rules on `text` or `detections` find nothing; the page says so.
