# ADR-0021: Rename the product from Loom to Posterra

**Status:** Accepted, internal names superseded by [ADR-0025](0025-easy-start-and-posterra-everywhere.md) · **Date:** 2026-12-01

## Context

The product was built under the name Loom. Atlassian sells Loom, a well-known screen-recording product, and holds the trademark in the software classes this product falls into. Both would be sold to the same IT and enterprise buyers, so selling under that name risks a trademark dispute and a forced rename later. The product will be offered by The Bayes Group, a consulting firm, and hasn't been advertised yet.

## Decision

- The product is called **Posterra**: "posterior" (the Bayesian update of what you believe after you see the evidence) plus "terra". It ties the product to The Bayes Group's name.
- Everything people see is renamed: the README and banner, docs, the console, Studio and sign-in branding, Grafana and Langfuse display names, the VS Code extension plan (Posterra Code) and the GitHub repository (`capacityspclst/posterra`).
- Internal identifiers keep the codename `loom`: the Helm chart and release, the Kubernetes namespace, the `loom_platform` Python package, `LOOM_*` settings, the `X-Loom-Internal-Token` header, the Keycloak realm and groups, and the local hostnames (`*.loom.localtest.me`). Customers don't see them, and renaming them would mean reinstalling every install for no benefit to users.
- Release notes for 0.1.0 to 0.4.0 use the new name too, so the console's Releases page and the GitHub releases read consistently. The CHANGELOG header notes that these releases shipped as Loom.

## Consequences

- Existing installs pick up the new name on their next upgrade, with no data migration.
- Code and docs use two names: Posterra for the product and `loom` for internal identifiers. ADR-0021 is the reference for which is which.
- A trademark clearance search is still needed before selling ([licensing.md](../licensing.md#name)).
