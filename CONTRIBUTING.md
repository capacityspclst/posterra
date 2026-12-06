# Contributing to Posterra

Start with [architecture](docs/architecture.md) and [project status](docs/project-status.md). For bugs, include expected behavior, actual behavior, version and sanitized diagnostics in a GitHub issue. Propose material design changes before implementation. Contact The Bayes Group privately to arrange a secure channel for a vulnerability report. Keep vulnerability details and secrets out of public issues.

Fork the repository and open a focused pull request from your fork. Explain the problem, scope, test evidence and any security, dependency, architecture, documentation or compatibility impact. Include screenshots for visible changes. The maintainer reviews and approves official changes. See [engineering standards](docs/development/engineering-standards.md) and [workflow](docs/development/development-workflow.md).

## Contributor Lite

Documentation needs a text editor. For frontend work, use Node.js 22 and run the following from the repository root.

```sh
cd portal
npm ci
npm run build:demo
npm exec -- vite preview --outDir dist-demo --host 127.0.0.1
```

Open the local address printed by Vite. Demo mode uses synthetic data and needs no GPU, cluster or provider credentials. For API work, follow the [test commands](docs/development/testing-standards.md). Local unit tests use fixtures, with the real OPA comparison requiring a separate service.

## Full Developer and Enterprise Developer

Use the [installation guides](docs/install) for local k3d, DGX or enterprise Kubernetes. Use a disposable cluster and authorized test identities for integration checks.
