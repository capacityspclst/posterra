# Engineering standards

The Bayes Group stewards architecture and official releases. Maintainers review component changes with the relevant domain expertise. Verify authorizations before assigning reviewers or CODEOWNERS.

| Path | Review scope |
| --- | --- |
| `platform-api/` | FastAPI contracts, authentication, provider adapters, connectors, policies, data and FinOps |
| `portal/` | Console, accessibility and synthetic demo |
| `deploy/helm/posterra/` | Kubernetes profiles, upstream Studio and gateway integration, policy and telemetry |
| `.github/`, `scripts/` | Workflows, release integrity and local tooling |
| `docs/` | User guides, project status and ADRs |

Keep provider-specific behavior behind existing adapters. Preserve supported profiles, versioned contracts and persisted data. Document migration and rollback for material runtime changes. Use existing Ruff and TypeScript checks. Keep user-facing changes keyboard accessible and add documentation or an ADR when behavior or an architectural decision changes.

Contributors are responsible for AI-assisted submissions. Review and understand generated code, verify licensing and provenance, and summarize material AI assistance when it affects review. Never send credentials or restricted project data to unauthorized services.
