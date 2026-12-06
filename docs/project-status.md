# Project status

**December 3, 2026 · Phase 0 baseline recorded. Phase 1 in progress.**

- Local scope: `codex/security-hardening` from `main` at `5eefe5c`. Source version 0.6.0. Latest observed release tag v0.4.0.
- Coordination: clean initial checkout, seven Claude branch tips outside main by ancestry, zero open PRs or issues at discovery. Recheck overlap before submission.
- Completed: shared engineering instructions, Contributor Lite, PR template, immutable workflow actions, bounded jobs, checkout credential hardening and dependency updates.
- Decisions: reuse the static demo build for lightweight frontend work. Follow [ADRs](adr) and the [release runbook](runbooks/releasing.md). Keep sensitive findings in a founder-approved private location.
- Validation: portal and demo builds, local preview, workflow lint, Helm lint and four profile renders passed. API tests on Windows reported 167 passed, 7 failed and 1 skipped on both baseline and updated dependencies. Linux CI, privileged settings and published artifact checks remain open.
- Release hardening: separated read-only rehearsal from tag publishing, checked tag ancestry against main, and made the API image install locked runtime dependencies. Workflow lint, local ancestry checks, local locked install and enterprise chart packaging passed. Linux image build and publishing remain unverified.
- Next: verify GitHub controls, Cloudflare preview isolation and an isolated fork PR. Validate the container build and compare audited dependencies with the image inventory.
- Pending decisions: secure reporting destination, GitHub administrative rules and approval to push or open a PR. Deployment, release and publication each require separate authorization.
