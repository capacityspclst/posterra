# Savings: shadow tests, judged answers and one-click route changes

The **Savings** page in the Posterra Admin Console shows what a cheaper or local model would save before you switch to it. A **shadow test** replays a sample of real calls on a candidate model in the background. A **judge** model compares each pair of answers. When the candidate holds up, you switch the alias to it in one click, and you can undo the switch. This is roadmap item 6 (release 0.5).

## Ways to save

The top of the Savings page lists **ways to save**: concrete changes that cut AI spend, each with what it would save a month and a button to act on it. Posterra looks at the last 30 days:

| Suggestion | When it appears | Saving shown |
| --- | --- | --- |
| **Switch a model** | A shadow test passed its quality bar and the route hasn't been switched. | The test's projected monthly saving (measured). |
| **Try a cheaper model** | A cloud chat alias cost at least $100 and has no shadow test. | Unknown until a test runs; the spend at stake is shown. The button opens a new shadow test on that alias. |
| **Drop idle seats** | A seat plan on the AI ledger has fewer active people than seats. | Idle seats × price per seat (measured). |
| **Stop paying twice** | People pay an AI app on cards or expenses while the company pays for seats on it (the seat plan's AI estate app). | What they paid (measured). |
| **Buy a team plan** | Three or more people pay the same AI app on cards or expenses and there is no company plan. | Unknown; the spend at stake is shown. |
| **Use or stop a GPU** | A model server has a monthly cost on the AI ledger and served no calls. | Its monthly cost (measured). |
| **Cache repeated calls** | Calls to an alias sent exactly the same messages as an earlier call, costing at least $10. | The cost of the repeats (estimated: caching happens in the app or agent that sends them). |
| **Fix failing calls** | Calls from a key failed but were still billed, at least $10. | Their cost (measured). |

**Dismiss** hides a suggestion for everyone (**Show dismissed** brings it back). The executive report shows the total and lists the biggest ways to save, and **Ask Posterra** can answer "where can we save?" with the same list.

API: `GET /api/finops/suggestions` (`?include_dismissed=true` to include hidden ones) and `POST /api/finops/suggestions/{id}/dismiss` with `{"dismissed": false}` to restore one. Repeated calls are found by comparing the messages of up to 50,000 recent billed calls whose content hasn't been purged.

## How a shadow test works

1. You pick three aliases:
   - **source:** the alias in use today, for example `agent-default`;
   - **candidate:** a cheaper or local alias, for example `agent-local`;
   - **judge:** the model that compares the answers.

   You also pick the share of calls to sample (10% by default), when to stop (200 samples by default), and a **quality bar** (90% by default).
2. Every minute, Posterra reads new calls to the source alias from the prompt record. Callers are never slowed down or affected, because nothing sits in the request path. It picks a deterministic sample of successful chat calls whose content hasn't been purged. A new test also takes the last day of calls, so results come sooner.
3. Each sampled call is sent again to the candidate with the same messages. Posterra records the candidate's answer, tokens, cost and latency.
4. The judge receives the request, the original answer (A) and the candidate's answer (B). It scores B against A:
   - **1**: as good or better;
   - **0.5**: somewhat worse but acceptable;
   - **0**: clearly worse or wrong.

   The score and a one-line reason are stored with the sample. When Langfuse is on, the score is also attached to the original call's trace as `posterra-shadow:<candidate>`, next to the gateway's own traces.
5. The page shows:
   - **Quality:** the mean judge score.
   - **Verdict counts:** as good, acceptable and worse.
   - **Cost per call:** before and after. The candidate's cost comes from the gateway's response cost header, or from the local price per million tokens for local models.
   - **Latency:** median, before and after.
   - **Projected saving per month:** the cost difference per call times the source alias's calls in the last 30 days.

Posterra recommends **switching** once at least 20 calls are judged, quality is at or above the bar, and the candidate is cheaper.

## Data stays where it was going

A shadow test re-sends real prompts, so it has guard rails:

- **No new providers.** The candidate and the judge may only reach cloud providers the source alias already reaches, or local models. A test from a local alias to a cloud model, or from Anthropic to OpenAI, is refused.
- **Not counted as usage.** Replays and judge calls go through the gateway with the master key and the `posterra-shadow` tag. The prompt-record callback skips them, so they never appear as usage, spend or legal records. They do appear on your provider's bill.
- **Prompts are not stored twice.** Posterra keeps the candidate's answer for review, but not a copy of the prompt. The original call stays in the prompt record under its id, for Legal discovery.

## Switching the route

**Switch** points the source alias at the candidate's models:

- The old models move to a new alias, `<source>-previous`, which becomes the source's fallback. If the candidate fails, calls still succeed.
- The gateway is updated at once.
- **Undo** puts both aliases back exactly as they were.

A switch Posterra doesn't recommend needs **Switch anyway**, which the audit log records. After a switch, the page estimates the money saved since then. Only one switched test per alias is allowed at a time.

## API

| Call | What |
|---|---|
| `GET /api/savings` | Tests with results, chat aliases with location and 30-day volume, totals |
| `POST /api/savings/tests` | `{source_alias, candidate_alias, judge_alias, sample_rate, max_samples, quality_bar, workspaces, backfill_days}` |
| `GET /api/savings/tests/{id}` | Results and the latest 200 judged calls |
| `POST /api/savings/tests/{id}/run` | Run the next sampled calls now |
| `POST /api/savings/tests/{id}/status` | Pause or resume a test (`{status}`) |
| `POST /api/savings/tests/{id}/apply` | Switch the route (`{anyway}`) |
| `POST /api/savings/tests/{id}/undo` | Undo the switch |
| `DELETE /api/savings/tests/{id}` | Delete a test that isn't switched |

Admins only. Every change is in the audit log as `savings.*`.

Each test replays at most `POSTERRA_SHADOW_CALLS_PER_MINUTE` calls per minute (20 by default). When Langfuse is enabled, the chart gives the Platform API its keys (`POSTERRA_LANGFUSE_HOST`, `POSTERRA_LANGFUSE_PUBLIC_KEY` and `POSTERRA_LANGFUSE_SECRET_KEY`).

## Not yet

- Routing part of an alias's traffic to the candidate (a canary) instead of switching it all.
- Langfuse evaluators and datasets as an alternative judge.
- Shadowing streamed Responses API calls and tool-calling agents end to end. Today a tool call is replayed as a single turn.
