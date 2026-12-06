# Development workflow

1. Discover and design. Check Git status, recent commits, open PRs, ADRs and [project status](../project-status.md). Record base commit, scope, expected paths, dependencies and overlap.
2. Work independently. Give each human or assistant a separate branch and directory. Reuse a clean isolated checkout or create a worktree from the agreed base. Use branches such as `codex/security-hardening`, `claude/feature-name`, `feature/topic`, `fix/topic` or `docs/topic`.
3. Implement, test and validate security. Make small commits. Preserve concurrent and uncommitted work. Record successful commands, failures and coverage gaps.
4. Request independent review where practical. Scale review to impact. Authentication, authorization, secrets, financial controls, agent and connector permissions, CI, deployment and release changes need heightened review. AI review supplements human review.
5. Obtain human approval, merge and release. GitHub records approved code, decisions and priorities. Follow the [release runbook](../runbooks/releasing.md) with founder approval, and get separate authorization for deployment. Record decisions and handoff in project status.

For sole-maintainer emergencies, record the approving maintainer, scope, reason, exact revision, test evidence, expiry and follow-up. Prefer normal checks and use a scoped, audited bypass only when an approved policy requires it. Introduce independent human review for sensitive paths as trusted maintainers join.
