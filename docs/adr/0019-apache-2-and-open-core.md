# ADR-0019: Apache-2.0 for the core, a commercial `ee/` directory for Posterra Enterprise

**Status:** Proposed · **Date:** 2026-12-01

## Context

Posterra has been public since 0.1.0 without a licence, so in practice no one may use it. The plan is to keep an open source core and later sell Posterra Enterprise features. Every dependency Posterra ships is MIT, BSD, Apache-2.0, MPL-2.0 or the PostgreSQL License, except Grafana, Loki and Tempo (AGPL-3.0). Those run as separate, unmodified images. The planned VS Code extension is a fork of Cline (Apache-2.0).

## Decision

- License the repository under **Apache-2.0**, with a NOTICE file that lists third-party components.
- Put paid features in **`ee/`** under a commercial licence. The core must work without it.
- Never use or unlock other projects' paid code (LiteLLM `enterprise/`, Langfuse `ee/`, Grafana Enterprise), and never modify the AGPL components.
- Ask for DCO sign-off on core contributions. Only Posterra's copyright holders write `ee/`, or contributors sign a CLA.

Rationale, the full licence inventory and the rules are in [licensing.md](../licensing.md).

## Consequences

- Enterprises can adopt the core without an AGPL review, and the patent grant protects users.
- Others may host the open core. Posterra competes on `ee/` features, support and speed.
- Every feature in the repository when LICENSE merges, including all of 0.4.0, is permanently Apache-2.0. Anything meant to be paid must move to `ee/` first.
- The product was renamed from Posterra to Posterra before any marketing, because Atlassian's Posterra is a registered software trademark (ADR-0021). Posterra still needs a trademark clearance search before it is sold.
