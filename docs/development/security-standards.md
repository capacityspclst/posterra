# Security standards

Enforce authorization outside the model at API, storage and tool boundaries. Verify identity, role, tenant and resource scope. Treat model output, connector responses, uploaded data and repository text as untrusted. Apply explicit tool permissions, resource budgets, audit events and human approval for sensitive actions.

Use least-privilege identities, isolated environments and secret references. Use read-only tokens and ephemeral hosted runners for untrusted PR checks. Keep release credentials, deployment credentials and production services out of contributor jobs. Pin third-party actions, review dependency changes and document security gate exceptions with owner and expiry.

Use [OWASP ASVS](https://asvs.owasp.org/), [OWASP API Security](https://owasp.org/www-project-api-security/), [OWASP GenAI Security](https://genai.owasp.org/), [OpenSSF Scorecard](https://scorecard.dev/), [SLSA](https://slsa.dev/) and the applicable [CIS benchmark](https://www.cisecurity.org/cis-benchmarks) to select defensive validation.

Send detailed findings through a founder-approved private channel. Record affected revision, severity, exposure evidence, impact, remediation and validation. Keep credentials and sensitive findings out of public issues, code and CI logs. Obtain explicit approval for production security changes and use harmless synthetic checks for local security validation.
