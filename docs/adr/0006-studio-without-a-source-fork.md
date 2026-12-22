# ADR-0006: Posterra Studio without a Langflow source fork

**Status:** Accepted · **Date:** 2026-11-30

## Context

Phase 1 calls for a "themed Langflow fork": Posterra branding, one sign-in, Posterra components, an approved component catalog and Posterra starter templates. A source fork of Langflow (a large, fast-moving Python and React code base) means rebuilding and re-testing the whole application for every upstream release, including security fixes such as CVE-2025-3248.

Langflow 1.13 already has the extension points we need:

- **Trusted external identity** (`LANGFLOW_EXTERNAL_AUTH_*`): Langflow accepts a token from a header, resolves it with a pluggable resolver, and creates the user on first visit.
- **Components from a folder** (`LANGFLOW_COMPONENTS_PATH`).
- **Catalog policy** (`/api/v1/policy-bundle`): blocked components and templates are hidden and refused at build time, and the built-in model pickers can be limited to approved providers.
- **A static frontend folder** (`LANGFLOW_FRONTEND_PATH`).

## Decision

Run the **stock, pinned Langflow image** and add Posterra on top of it, with no change to Langflow's code:

1. **One sign-in.** oauth2-proxy forwards the Keycloak access token in `X-Forwarded-Access-Token`. `studio/posterra_auth.py` checks it against Keycloak's keys (issuer, audience, expiry, an allowed group) and Langflow creates the person's account on first visit. The Langflow superuser stays for break-glass and for the Platform API.
2. **Theme.** An init container copies Langflow's built frontend and adds the Posterra theme (`theme/posterra-theme.css`, `studio.css`, `studio.js`, the mark). Colors live only in `posterra-theme.css`, which is mounted from a ConfigMap, so a rebrand is a values change (`theme.existingConfigMap`).
3. **Components.** `studio/components/*.py` (Posterra Model, Posterra Knowledge, Posterra Agent Call) are mounted from a ConfigMap. They never hold a key: at run time they ask the Platform API which gateway key the running flow uses (its own once published, the shared builder key while a draft).
4. **Catalog.** The Platform API keeps the approved list (desired state) and writes it into Langflow's catalog policy at startup and whenever an admin changes it on the console's Studio page. Only the gateway (OpenAI-compatible provider) is approved as a model provider.
5. **Templates.** Posterra starter templates are mounted into Langflow's starter-project folder; Langflow's own templates are blocked by the catalog policy.

## Consequences

- Upgrading Langflow is a tag change plus re-running `scripts/build_templates.py` and the smoke test. There is no merge of upstream code.
- With a catalog policy in place, Langflow refuses flows whose component code doesn't match the server's copy. When a Posterra component changes, flows that use it must be updated in Studio (Langflow shows an "update" prompt) before they run again. Upgrades should note this.
- `studio.js` changes text and adds the Publish button by watching the page. A Langflow upgrade can move the elements it looks for, so the smoke test and a quick visual check belong to every upgrade.
- The catalog is global, not per role. Admins see the same catalog as builders in Studio; per-role catalogs wait for Langflow support or Phase 2 policy work.
- If we ever need deeper UI changes, the overlay approach still allows a source fork later. Nothing here blocks it.
