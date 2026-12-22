# ADR-0016: Shadow tests from the prompt record, judged by a model, before switching routes

**Status:** Accepted · **Date:** 2026-11-30

## Context

Roadmap item 6 asks for:

- cost and quality routing driven by evals;
- shadow tests of real traffic on a cheaper or local model;
- scoring with evals;
- a Savings page.

Today, admins choose an alias's models on the Gateway page without evidence of how a cheaper model would do on their own traffic.

## Decision

- **Shadow from the prompt record, not in the request path.** The gateway already records every call. A background runner reads new calls to the source alias every minute and replays a deterministic sample. Callers see no added latency. A gateway outage or a slow candidate can't affect production. Restarts don't change which calls are sampled.
- **A judge model, pairwise, with a coarse scale** (1, 0.5 or 0) and a reason. A pairwise comparison against the answer users actually got needs no reference answers or datasets. A coarse scale makes the judge more consistent. Scores go to Langfuse on the original trace when it is configured, so the evals sit with the traces. Posterra keeps its own copy to drive the recommendation.
- **Data never goes somewhere new.** The candidate and judge may only reach providers the source alias already reaches. Replays carry the `posterra-shadow` tag, and the prompt-record callback drops them, so they never count as usage or create legal records.
- **Recommend at a quality bar.** The bar is the mean score (90% by default) over at least 20 judged calls, with a projected monthly saving from the alias's real volume.
- **Switch by re-pointing the alias, keeping the old models as a fallback alias.** Callers keep using the same alias name. Failures of the new models fall back to the old ones. Undo restores a snapshot.

## Consequences

- Shadow tests cost money: each sampled call is paid for twice, plus a judge call. The sample rate and sample cap bound this.
- LLM judges have known biases (position, length). The prompt tells the judge to ignore length unless the request asks for it, and the page shows every judged call with its reason, so admins can check the "worse" ones before switching.
- Calls whose content retention already purged, and failed calls, are never shadowed.
- A switch changes the alias for everyone using it. Routing only part of the traffic (a canary) is left for later.
