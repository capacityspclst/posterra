# Testing standards

Use Python 3.13 and Node.js 22 to match CI. Run commands from the indicated directory.

| Scope | Commands |
| --- | --- |
| Platform API | From `platform-api`, run `uv sync --locked --extra test` then `uv run --locked --no-sync pytest -q`. Use Ruff 0.14.6 for `ruff check .` and `ruff format --check .`. |
| Portal | From `portal`, run `npm ci`, `npm run build` and `npm run build:demo`. |
| Studio templates | From the root, run `python scripts/check_templates.py`. |
| Deployment | From the root, run `make lint`, `make validate` and, in an isolated cluster, `make test`. See the install guides for required tools. |

The full CI workflow exercises supported chart profiles, the OPA server and a k3d smoke test. Add focused regression coverage for changed behavior and use synthetic fixtures, scoped credentials and isolated infrastructure. Report successful, failed, skipped and unavailable checks separately.
