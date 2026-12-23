# Licensing

**Status:** Proposed · **Date:** 2026-12-01 · **Decision record:** [ADR-0019](adr/0019-apache-2-and-open-core.md)

Posterra is licensed under the **Apache License 2.0** ([LICENSE](../LICENSE), [NOTICE](../NOTICE)). Paid **Posterra Enterprise** features, when they exist, will live in a separate `ee/` directory under a commercial licence (the open-core model that GitLab, Langfuse and LiteLLM use). This page explains the choice, lists what Posterra ships and under which licences, and sets the rules that keep paid features clean.

## Why Apache-2.0

| Option | For | Against | Verdict |
|---|---|---|---|
| **Apache-2.0** | Permissive and well known to enterprise legal teams. It includes an explicit **patent grant**, which MIT and BSD lack. It's compatible with every dependency below. It's the same licence as Cline, so the VS Code extension and the platform share one licence. Open core works on top of it. | Anyone, including a cloud provider, can host or resell the open core. | **Chosen** |
| MIT | Simplest permissive licence | No patent grant, and no requirement to say what was changed | Apache-2.0 is a better fit for the same openness |
| AGPL-3.0 | Stops closed SaaS forks of the core | Many enterprises ban AGPL outright, which hurts adoption and sales. The Cline fork would mix licences. | Not chosen |
| BSL / FSL (source available) | Protects commercial use for 2 to 4 years | Not open source. It contradicts Posterra's "open source foundation" goal (architecture §1) and puts off contributors. | Not chosen |

The main risk of a permissive licence is someone else selling hosted Posterra. Posterra's defence is the paid `ee/` features, support and speed, not the licence. If that changes, the copyright holder can move *future* versions to another licence, as long as Posterra keeps sole copyright (see contributions below). Versions already released stay under Apache-2.0.

## Decide this before the licence is merged

The repository has been public since 0.1.0 **without a licence**, so no one outside has any rights to use it yet. Once LICENSE is merged, everything in the repository, including all of 0.4.0, is Apache-2.0 for good.

The Enterprise list ([enterprise.md](enterprise.md)) assumes that every shipped feature stays open and that paid features are new work. To make any existing feature paid instead, for example the compliance evidence packs or the AI ledger exports, move it to `ee/` **before** this licence is merged.

## What Posterra ships, and under which licences

Checked on 2026-12-01 against each upstream repository's licence file and, for Python, the installed packages.

### Container images the chart installs (separate programs, unmodified)

| Component | Licence | Notes for Posterra |
|---|---|---|
| Langflow (Studio) | MIT | Posterra themes it with CSS, JS and components, without a source fork (ADR-0006) |
| LiteLLM (gateway) | MIT, except `litellm/enterprise/` (commercial) | Posterra sets no `LITELLM_LICENSE` (see `templates/litellm.yaml`) and never uses the enterprise directory. Posterra's callbacks (`posterra_policy.py`, `posterra_prompt_record.py`) are Posterra's own code. |
| Langfuse (traces) | MIT, except the `ee/` directories (commercial) | No Langfuse licence key is set. EE-only Langfuse features stay off. |
| Keycloak | Apache-2.0 | |
| Open Policy Agent | Apache-2.0 | `openpolicyagent/opa` sidecar |
| oauth2-proxy | MIT | |
| PostgreSQL + pgvector | PostgreSQL License | |
| Valkey | BSD-3-Clause | Chosen over Redis, which is no longer BSD |
| ClickHouse | Apache-2.0 | |
| SeaweedFS | Apache-2.0 | Chosen over MinIO (AGPL) |
| Ollama | MIT | |
| vLLM | Apache-2.0 | |
| OpenTelemetry Collector Contrib | Apache-2.0 | |
| Prometheus, Alertmanager | Apache-2.0 | |
| **Grafana, Loki, Tempo** | **AGPL-3.0** | Run as separate, unmodified programs. Posterra's dashboards and provisioning files are configuration, not derived code. This is aggregation, so it doesn't affect Posterra's licence. **Don't modify Grafana's source, and don't link Posterra code into it.** If that's ever needed, those changes must be published under AGPL. |
| AWS CLI, curl | Apache-2.0, curl License | Used by setup jobs |

### Libraries inside Posterra's own images

- **Platform API (Python):** FastAPI, Starlette, Uvicorn, SQLAlchemy, asyncpg, httpx, Pydantic, PyJWT, cryptography, OpenTelemetry, regopy (Microsoft Regorus) and their dependencies. All are MIT, BSD, Apache-2.0 or PSF-2.0, except **certifi (MPL-2.0)**. MPL-2.0 is file-level copyleft: use it unmodified and it places no requirement on Posterra.
- **Console (TypeScript):** React and React DOM (MIT) in the bundle. Build tools: Vite (MIT) and TypeScript (Apache-2.0).
- **Fonts (console and Studio):** Sora, IBM Plex Sans and IBM Plex Mono, latin subsets from Fontsource, under the **SIL Open Font License 1.1**. They ship unmodified in `portal/public/fonts` with their licence (`LICENSE.txt`). The OFL allows bundling them with any software; they just can't be sold on their own.

### Models

Model weights keep their own licences. Posterra's defaults are gpt-oss-120b (Apache-2.0), Qwen3 (Apache-2.0) and bge-m3 (MIT). Check a model's licence before bundling it into a paid offering. Llama and Gemma, for example, come with use policies and naming rules.

## Rules for Posterra Enterprise

1. **Paid code lives in `ee/`** under a commercial licence (`ee/LICENSE`). The Apache core must build and run without it. The core may check for an `ee/` module and a licence key. The `ee/` code may import the core.
2. **Never use or unlock other projects' paid code.** That means no LiteLLM `enterprise/` code or licence key, no Langfuse `ee/` code or licence key, no Grafana Enterprise plugins, and no patches that remove or get around another project's licence checks. Build the equivalent feature in Posterra's own code (the Platform API, Posterra's LiteLLM callbacks, the Connector Hub) from scratch.
3. **Don't modify AGPL components.** Grafana, Loki and Tempo stay unmodified. Paid features may ship extra dashboards, alert rules and data sources as configuration.
4. **Permissive upstreams may be bundled in paid builds.** Apache-2.0, MIT and BSD code may appear in `ee/` or in Posterra Enterprise images. Keep their notices, add them to NOTICE, and for Apache-2.0 files, mark what Posterra changed.
5. **Respect trademarks.** None of these licences grant trademark rights (Apache-2.0 §6). The Cline fork can't be called Cline or use Cline's logo. "Langflow", "LiteLLM" and "Grafana" may be used only to describe what Posterra is built on.
6. **Keep an SBOM.** Each Enterprise release ships an SBOM (SPDX or CycloneDX) for every image, and CI fails on new GPL, AGPL, SSPL or BUSL dependencies inside Posterra's own images.

## Contributions

To keep the option of dual licensing (Apache core plus commercial `ee/`), Posterra needs either to hold the copyright to all of `ee/` or to have contributors agree to it.

- **Core:** accept contributions under Apache-2.0 with a [Developer Certificate of Origin](https://developercertificate.org) sign-off (`git commit -s`). Apache-2.0 §5 already licenses contributions inbound.
- **`ee/`:** only the Posterra maintainers (or a company that holds the copyright) write it, or contributors sign a CLA.

## Name

The product was called **Loom** until 2026-12-01. Atlassian sells a well-known software product of that name with a registered trademark in the same software classes, so the product was renamed **Posterra** before any marketing ([ADR-0021](adr/0021-rename-to-posterra.md)). Internal identifiers kept the old name until 0.8, which renamed them too ([ADR-0025](adr/0025-easy-start-and-posterra-everywhere.md)). Installs from 0.7.2 or earlier move once with the [migration](install/upgrade-and-remove.md#upgrading-from-07-or-earlier-the-old-loom-names).

A first-pass check on 2026-12-01 found no software product, company, npm or PyPI package, or VS Code extension called Posterra. Two small GitHub projects have similar names: Posterrama (a self-hosted media poster display) and a personal repository called posterra. posterra.com and posterra.ai are registered by others, and posterra.io and posterra.app looked unregistered. **Before selling:** have a trademark attorney run a clearance search (USPTO classes 9 and 42, plus the EU and UK), file the mark, and secure the domains, the GitHub organisation and the VS Code Marketplace publisher name.

*This page records engineering decisions. It isn't legal advice. Have counsel review it before the first commercial sale.*
