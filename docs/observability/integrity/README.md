# Proposal for detecting telemetry delivery failures

**For engineering review.** These [candidate rules](candidate.yaml) and [synthetic tests](candidate.test.yaml) are outside the Helm chart. They do not change installed behavior.

## Decision requested

Pilot two complementary alerts for the optional Prometheus backend. Keep the existing sustained failure alert for incidents. Defer replica inventory monitoring until an independent inventory and per-instance scrape targets exist.

The [chart](../../../deploy/helm/posterra/templates/observability-backends.yaml) scrapes one collector service every 30 seconds and evaluates rules every minute. A healthy service endpoint can obscure a failed replica. The [existing rule](../../../deploy/helm/posterra/observability/rules/posterra-alerts.yaml) requires a positive export failure rate for 15 minutes. A counter first observed at one, then unchanged, gives a zero rate after the second sample.

## Proposed signals

| Signal | Action | Limit |
|---|---|---|
| PosterraExportFailureObserved | Inspect exporter errors and reconcile destination samples when a positive metric-point failure series appears or increases. | A positive initial reading may predate monitoring. A scrape gap or a label change can repeat the signal. |
| PosterraCollectorUnavailable | After two minutes of failed scrapes or a missing job, check targets, service endpoints and collector health. | An independent monitor must detect failure of Prometheus itself. |
| PosterraCollectorInventoryGap | Compare expected and discovered instances in deployments with individual targets. | The fixture supplies a synthetic inventory. No such metric ships with the chart. |

The five-minute comparison is a review starting point. Evaluate notification grouping and repeat intervals before enabling it. Start with a diagnostic warning. Keep existing incident routing. Test metric names for the selected collector build, including suffixes and signals other than metric points. A reset followed by a new failure between scrapes can be invisible if the sampled counter returns to its previous value.

## Protect measurements

Set a stable service name and distinct instance ID for each concurrent writer. Preserve both on retries. Test the final label set after enrichment and avoid identifiers with unbounded cardinality. Never put prompts, personal information, tokens or end-user IDs in labels or alerts. Enforce tenant access at storage and query boundaries.

Collector acceptance can precede a permanent destination rejection. With Collector Contrib 0.165.0 and Prometheus 3.15.1, isolated synthetic tests showed one visible sample for identical replays. A conflicting value for the same series and timestamp caused a three-point request to be rejected. Two unrelated points were accepted separately. This observation does not predict loss rates on other versions or deployments. Inspect batch errors and stored samples before retrying. Do not add unconditional retries.

## Validate and roll back

From this directory run the following with Prometheus 3.15.1.

```sh
promtool check rules candidate.yaml
promtool test rules candidate.test.yaml
```

The tests use simulated sample timestamps at 30-second intervals and one-minute evaluations. They cover first observations, resets, missed samples, transient and sustained failures, a missing replica, absent targets and recovery. They do not exercise notification delivery.

Before rollout, test profiles with and without observability, verify actual Kubernetes enrichment, and route synthetic alerts to an isolated receiver. Confirm delivery, grouping, silence and resolution. Verify the independent health check during a Prometheus outage. Review label privacy, point loss and alert volume. Obtain deployment approval separately. To roll back a future pilot, restore the previous rule file and routes, reload and verify the existing rules and targets. Retain evidence of any affected intervals.
