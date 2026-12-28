# Project status

**December 3, 2026 · Phase 0 baseline recorded. Phase 1 in progress.**

- Local scope: `codex/security-hardening` from `main` at `5eefe5c`. Source version 0.7.0. Latest observed release tag v0.4.0.
- Coordination: clean initial checkout, seven Claude branch tips outside main by ancestry, zero open PRs or issues at discovery. Recheck overlap before submission.
- Completed: shared engineering instructions, Contributor Lite, PR template, immutable workflow actions, bounded jobs, checkout credential hardening and dependency updates.
- Decisions: reuse the static demo build for lightweight frontend work. Follow [ADRs](adr) and the [release runbook](runbooks/releasing.md). Keep sensitive findings in a founder-approved private location.
- Validation: portal and demo builds, local preview, workflow lint, Helm lint and four profile renders passed. API tests on Windows reported 167 passed, 7 failed and 1 skipped on both baseline and updated dependencies. Linux CI, privileged settings and published artifact checks remain open.
- Release hardening: separated read-only rehearsal from tag publishing, checked tag ancestry against main, and made the API image install locked runtime dependencies. Workflow lint, local ancestry checks, local locked install and enterprise chart packaging passed. Linux image build and publishing remain unverified.
- Next: verify GitHub controls, Cloudflare preview isolation and an isolated fork PR. Validate the container build and compare audited dependencies with the image inventory.
- Pending decisions: secure reporting destination, GitHub administrative rules and approval to push or open a PR. Deployment, release and publication each require separate authorization.

## December 28 Automatic approval (0.8, P2)

Branch `claude/auto-approval`, by Claude Code. Built on main at `f90548d` with `claude/recommended-setup` (PR #90) and `claude/open-in-vscode` (PR #91) merged in, because P2's default budget is S1's budget per person and its console text sits beside P1's; the founder asked (December 28) to start P2 before those merged. After they merged (`3ef61cb`, `70151fb`), the P2 commit was moved onto main at `70151fb` unchanged. Overlap: none open.

Scope: an admin chooses groups whose requests for a new coding-tools key are approved at once with the budget per person, from the Coding-tools keys card. Not in scope: automatic approval of changes to a key, per-group budgets or models, and approval rules beyond group membership.

Done:
- **API:** `keys.auto_approve` (a list of groups) beside S1's `keys.person_budget`. `PUT /api/key-requests/auto` (admins) sets the groups and, optionally, the budget, refusing groups when the budget per person is $0 (no limit). `GET /api/key-requests` returns the groups and the groups seen on requests and keys. `POST /api/my-ai/coding-tools/requests` approves a new-key request at once when the requester's groups match and they ask for no more than the budget; the key gets that budget. Issuing moved into `issue_key`, shared by the admin's approval and the automatic one, so both create the key, revoke the old one, seal it, close the ticket and audit the same way. If the gateway can't create the key, the request stays pending for an admin. `GET /api/my-ai/coding-tools` tells the developer whether they'd be approved automatically. Requests record `auto_group`.
- **Console:** an **Automatic approval** dialog on the Coding-tools keys card (groups to tick or add, the budget per person and its period), a line on the card saying who's automatic, **Automatic (group)** in recent decisions, and the developer's request form saying the key will be approved at once and with what budget.
- **Docs:** coding tools (automatic approval, audit), changelog.

Checks (local, 2026-12-28):
- API: 3 new tests (off by default, admins only, a bad group name, groups cleaned, the developer told, more than the budget waits, within it issued at once with the budget per person and collectable, the audit records, a change request and someone outside the groups wait, the gateway down leaves it pending, turning it off; ServiceNow's catalog ticket closed without waiting for its approval; refused with no budget per person, and the budget set in the same call). `test_coding_tools.py`, `test_recommended.py` and `test_ide.py`: 31 passed. Full suite with S1 and P1 (now on main): 257 passed, 1 skipped; scripts 25; ruff check and format clean.
- Console: build and demo build. In a browser at 1440 and 390 px (API answers faked): the card line, the recent decision, the dialog (ticking, adding a group with a leading slash, the budget) and what it sends, the saved message, and the developer's request form, with no overflow and no script errors. The first run found the dialog's checkboxes inside one label, so they had no names of their own; they're now in fieldsets.

## December 28 Open in VS Code (0.8, P1)

Branch `claude/open-in-vscode` from main at `f90548d`, by Claude Code. The founder asked (December 28) to start P1 after the recommended setup (PR #90).

Scope:
- **Open in VS Code** on My workspace, Access & requests: when a coding-tools key is approved, one click opens VS Code and signs Posterra Code in with the gateway address and the key, with nothing to paste. "Show my key" stays for other tools.
- **The key never goes in the link.** The link carries the gateway address and a one-time code (random, kept only as a hash, good for 10 minutes, replaced by a newer one). Posterra Code swaps the code for the key at the gateway's `POST /api/ide/sign-in`, which counts as collecting the key.
- **Posterra Code asks first.** A `vscode://` link can come from any web page, so the extension names the gateway and the account and asks before it signs in or replaces a sign-in. It refuses an address that isn't HTTPS unless the developer agrees, and a key the gateway says belongs to someone other than the account the link named (a colleague's link with their own code).

Not in scope: signing in another computer with a key already collected (request a new key), editors other than VS Code (Cursor and VSCodium use their own link schemes), automatic approval (P2).

Done:
- **API:** `POST /api/my-ai/coding-tools/requests/{id}/vscode` (the requester) makes the link: `vscode://posterra.posterra-code/sign-in?gateway=…&user=…&code=…`. The code is `secrets.token_urlsafe(32)`; `key_requests` keeps only its SHA-256 (`signin_hash`) and `signin_expires` (10 minutes, never past `collect_by`). A newer link replaces the code. `POST /api/ide/sign-in` (on the gateway's address, through a new skip route in the gateway's sign-in proxy) claims the code with a conditional update, so two calls can't both collect, and hands over the key through the same `collect` as Show my key. A wrong, used, expired or replaced code, or a request that's no longer approved, gets `410`. Audited as `keys.vscode_link` and `keys.collect` with `via` and the client.
- **Posterra Code 0.6.0:** a `vscode://` handler (`onUri`) reads the link, refuses one that's incomplete, names the gateway and the account in a modal, says when it replaces a sign-in, asks before plain HTTP, and swaps the code. It refuses the key if the gateway says it belongs to someone other than the account the link named. With `posterra.mode` set to `organisation`, it refuses links to any gateway but `posterra.gatewayUrl`. The "couldn't be reached" message no longer reads "Posterra at … it couldn't be reached".
- **Console:** Access & requests shows **Open in VS Code** next to **Show my key** when a key is approved, says what to expect, links the Posterra Code download, and checks every 3 seconds until VS Code has collected the key. The Coding tools card's header buttons wrap on a phone instead of running off the screen (they did with a key before this change).
- **Docs:** coding tools, coding agents API (`POST /api/ide/sign-in`), Posterra Code, its README, changelog.

Checks (local, 2026-12-28):
- API: 2 new tests (the whole flow, with only the hash stored, a newer link replacing the older, one use, the audit records holding neither the code nor the key; and nothing to collect, short and wrong codes, expiry, the cap at the time to collect, Show my key collecting the code with it, and an approved key that expired). Full suite: 245 passed, 1 skipped; scripts 25; ruff check and format clean.
- Extension: both typechecks, 112 unit tests (5 new: reading the link, refusing incomplete links, the swap sending only the code, the errors, and a key that belongs to someone else), and the 0.6.0 VSIX packages.
- Over real HTTP: a Platform API (SQLite, development sign-in, a stand-in gateway) issued a key and a link, and the extension's own `parseSignInLink` and `exchangeSignInCode` read the link, got the key, read `/api/ide/config` with it, and were refused a second time.
- Console: build and demo build. In a browser at 1440 and 390 px (API answers faked): approved, waiting for VS Code and signed in, with no overflow and no script errors.
- Helm: lint clean for personal and enterprise, and the render has the new skip route.

Not yet run: real VS Code opening the link (the modal and the handler), which needs a desktop; the founder can try it with the 0.6.0 VSIX. Posterra Code 0.6.0 needs its own release (`posterra-code-v0.6.0`) after this merges: until then the console's download link points at a release that doesn't exist.

Paths: `platform-api/posterra_platform/{db,coding_keys}.py`, `routers/{dev_tools,ide}.py`, the gateway sign-in proxy's routes (`deploy/helm/posterra/templates/oauth2-proxy.yaml`), `portal/src/pages/CodingTools.tsx`, `clients/vscode/`, `docs/coding-tools.md`, `docs/ide-api.md`, `CHANGELOG.md`. Overlap: PR #90 changed `CHANGELOG.md` and this file in separate sections; after it merged (`3ef61cb`), main was merged into this branch.

## December 23 Recommended setup (0.8, S1)

Branch `claude/recommended-setup` from main at `d118cb6`, by Claude Code. The founder asked (December 23) to start S1 after the one-command install (PR #89).

Done:
- **API:** `recommended.py` and `GET`/`POST /api/setup/recommended` (admins). Each item reports whether it's in place, from the live settings:
  - **Block secrets:** a live policy that checks `input.detections.secrets`. Applying switches an existing one that's off back to monitor, or publishes one from the template in monitor mode without a replay, which is safe because monitor only logs. An admin's unpublished draft is never touched.
  - **Approval before publishing:** the `agents.approval` setting.
  - **A budget per person:** the new `keys.person_budget` setting, which coding-tools key requests now start from (`coding_keys.person_budget`; the installed `dev_key_budget_usd` is used until it's set).

  Items are applied one at a time, so a failure (the policy engine not answering, say) leaves the rest. Every change is audited with `"via": "setup"`. Applying again changes nothing.
- **Break-glass and backups:** listed as `later`, because they need the emergency stop (K1) and proven backups (C3). K1 adds its item when it lands.
- **Console:** "Apply the recommended setup" is the first step of the setup checklist, with a dialog to review the items (untick any, set the budget and period), turn them on, and see each result. It's hidden when the API doesn't have the setup. The demo shows two items done and the budget to do.
- **Docs:** getting started, changelog.

Checks: 9 new API tests (a fresh install, one click, a repeat apply changing nothing, one item with its own budget, a policy switched off coming back on, a draft left alone, the engine down failing only its item, admins only, budget validation). The full API suite passed: 252 passed, 1 skipped. Ruff is clean, and the console and demo build. In a browser at 1440 and 390 px, the dialog shows its review and applied states (with the API answers faked, including one failure), with no overflow and no page errors.

Paths: `platform-api/posterra_platform/{recommended,coding_keys,main}.py`, `routers/{setup,key_requests}.py`, `platform-api/tests/test_recommended.py`, `portal/src/{api.ts,styles.css,demo/data.ts}`, `portal/src/pages/{Setup,RecommendedSetup}.tsx`, `docs/install/first-steps.md`, `CHANGELOG.md`. Overlap: PR #89 changed `CHANGELOG.md` and this file in separate sections; after it merged (`f90548d`, December 26), main was merged into this branch.

## December 23 One-command install, with an internal-only option (0.8, R5)

Branch `claude/one-command-install` from main at `d118cb6`, by Claude Code. The founder asked (December 23) to start R5 after Essentials merged.

Scope:
- **Three ways to reach Posterra on a VM:** a public name with Let's Encrypt (today), the organisation's own certificate (files the installer loads), and **internal only**: no public DNS, no open ports, a certificate authority made on the VM (cert-manager, renewed automatically) with a file for the admin to trust, and an automatic name that points at the VM's address if there is no internal DNS name.
- **One command:** `get-posterra.sh`, attached to each release, downloads that release's source archive, checks its checksum and Sigstore signature, and runs the guided installer. The release workflow builds, signs and attaches the archive.
- **Tests and docs:** the install test covers the new ways in, the script's checks have tests, and the guided install, release runbook and changelog explain them.

Not in scope: ready-made VM images (later), AKS and EKS access choices beyond loading certificate files.

Done:
- **Installer:** `POSTERRA_ACCESS` (asked on a VM; unattended defaults to `public`, as before):
  - **certificate:** `POSTERRA_TLS_CERT_FILE`, `_KEY_FILE` and `_CA_FILE` are checked with OpenSSL before anything installs (the key matches, the Essentials names are covered, valid for at least a day, issued by the authority given), and loaded into the TLS Secret and `posterra-ca`. Rerunning with new files replaces them.
  - **internal:** asks for the VM's address (the address on its default route is the default) and a domain, with `<address>.sslip.io` as the default. A cert-manager self-signed root makes `posterra-internal-ca` (ECDSA, 10 years, key never rotated), and a CA issuer issues and renews `posterra-https`. The leaf Secret's `ca.crt` becomes `global.tls.caSecret`. The authority is saved as `posterra-ca.crt` where the installer ran, and the final checks trust it with `--cacert`.
- **`deploy/get-posterra.sh`:** chooses the version (the stamped `release`, `POSTERRA_VERSION`, or the latest), checks `SHA256SUMS`, and checks the Sigstore bundle with cosign v2.6.6. It downloads cosign pinned by checksum, and requires the identity `release.yml@refs/tags/v<version>` from the GitHub OIDC issuer. Then it unpacks to `./posterra-<version>` and runs the installer, taking answers from `/dev/tty` when piped. `--download-only` stops after unpacking.
- **Release workflow:** `git archive` of the tag, `cosign sign-blob --bundle` and a self-check, `get-posterra.sh` stamped with the version, `SHA256SUMS`. It creates the GitHub release from the changelog (`scripts/release_notes.py`, marked Latest), or attaches the files to a release made by hand.
- **Install test:** the Essentials job installs internal only with the defaults, trusts `posterra-ca.crt`, then signs in at the sslip.io name. The all-add-ons job installs with your own certificate files. After a tag, jobs run through the release's `get-posterra.sh`. Installers from before 0.8 get the old pre-made Secret.
- **Docs:** guided install (one command, how people reach Posterra, trusting the authority on Windows, macOS, Linux, iOS, Android and through device management, the new settings), README quick start, console Docs page, release runbook, changelog.

Checks (local, 2026-12-23):
- shellcheck is clean on both scripts, and actionlint on the three changed workflows.
- 6 tests for `get-posterra.sh` (a changed archive, a bad signature, download only, the stamped version, a folder that isn't a release) and 4 for the release notes, against the real changelog too. The installer's certificate checks were run in a container: a key from another certificate, the wrong domain, a certificate for one name only, one expiring within a day, the wrong authority, and no files were each refused, and a good set reached the DNS check. Internal only's defaults found the address, the sslip.io name resolved, and the questions were walked through in a pseudo-terminal.
- API 243 passed, 1 skipped; scripts 25; ruff clean; console and demo builds.

Open:
- The install test on the PR runs both new ways in end to end for the first time.
- The one-command path with a real signature runs for the first time after the 0.8.0 tag.
- Whether Posterra Code (VS Code's fetch) trusts an authority the computer trusts isn't verified. The guide offers `NODE_EXTRA_CA_CERTS` for Node.js tools.
- The Essentials install test now depends on sslip.io answering.

Paths: `deploy/install.sh`, `deploy/get-posterra.sh`, `.github/workflows/{release,install-test,ci}.yml`, `scripts/`, `docs/install/`, `docs/runbooks/releasing.md`, `CHANGELOG.md`. Overlap: no open PRs at the time; `codex/overview-reports-first` (local, December 15) touches none of these.

## December 22 Essentials by default (0.8, R6)

Branch `claude/essentials` from main at `06616ed`, by Claude Code. The founder chose (December 22) to release the rename together with the Easy-start work as 0.8.0; this is its first item.

Done:
- **Chart:** `langflow`, `langfuse` and `observability` default to `enabled: auto`, settled by the `posterra.on` helper: off on a new install, on when upgrading an install that runs the add-on (`lookup`), `true` or `false` always win. Essentials renders 8 workloads instead of 19. The DGX Spark and enterprise profiles turn on all three; the CI values turn on Studio and dashboards.
- **API:** `POSTERRA_STUDIO_ENABLED` (false when Studio is off), `/api/me` reports `addons`, Studio routes answer 409 with how to turn it on, no catalog retries without Studio (`addons.py`, `tests/test_addons.py`).
- **Console:** `AddOnOff` explains a missing add-on on Studio catalog and Observability; the setup checklist and account menu follow the add-ons; Docs has an Add-ons section.
- **Installer:** asks which add-ons, `POSTERRA_ADDONS` unattended; it only turns add-ons on. `bootstrap.sh` lists only installed tools.
- **Migration:** writes out the add-ons the old install ran (`values-addons.yaml`), because the moved install is new to its namespace.
- **CI:** the install test runs Essentials and all add-ons; the k3d smoke test checks that an upgrade on `auto` keeps the add-ons it runs.
- **Docs:** [install/add-ons.md](install/add-ons.md), guided install, sizing, install overview, `deploy/README.md`, changelog.

Measured by the install test on 2026-12-23: Essentials uses 3.4 GiB on the whole machine at rest (1.8 GiB in pods, limits add up to 7.2 GiB), so it fits the 8 GB target. Every add-on uses 7.6 GiB, so add-ons still need 16 GB. The sizing guide has both tables. Merged in PR #88 (`b5c1b9b`) on 2026-12-23.

Paths: `deploy/helm/posterra/`, `deploy/install.sh`, `deploy/local/bootstrap.sh`, `platform-api/`, `portal/src/`, `scripts/migrate-to-posterra/`, `.github/workflows/{ci,install-test}.yml`, `docs/`, `CHANGELOG.md`. Overlap: none open.

## December 22 rename applied: Posterra everywhere (0.8, step 1)

Branch `claude/rename-posterra`, rebased on main at the 0.7.2 tag (`ecd3beb`), by Claude Code. The founder chose (December 22) to remove the Spark's `loom` users and groups through this migration, not by hand.

Done:
- `scripts/rename/posterra_rename.py` run for real: 256 files, 173 paths. The trial's two follow-ups applied: the secret detector recognises ingest tokens by shape, and the migration test workflow (R3).
- Upgrade guide section and changelog upgrade notes for installs under the old names.
- Checks: ruff clean, 237 API tests (1 skipped), migration 14 tests, template check, Helm lint and five profiles with no `loom` in the output, console, demo and VS Code builds.

Open: founder approval to push and open the PR (CI runs the R3 migration test from v0.7.1 for the first time), then the release, then the Spark move (separate approval).

Paths: the whole tree (mechanical), `docs/install/upgrade-and-remove.md`, `docs/rename-to-posterra.md`, `CHANGELOG.md`, this file.

## December 17 rename to Posterra: groundwork for 0.8

Branch `claude/rename-posterra` (local, not pushed), from `claude/release-0.7.2` at `9abeb8c`, by Claude Code. It prepares ADR-0025's first 0.8 step. The rename itself is applied on the 0.7.2 tag, alone.

Done:
- [rename-to-posterra.md](rename-to-posterra.md): the rename map, what an install holds under old names (taken from the Spark, read-only), the in-place migration and its tests.
- `scripts/rename/posterra_rename.py`, a repeatable rename. A trial on this branch (discarded) changed 256 files and moved 173 paths. Chart lint and renders, 236 API tests, the template check and the console and demo builds passed. Formatting of 28 files is left for the real run.
- Proven on throwaway systems: an in-place Keycloak 26.8.2 realm, client, role, group and username rename keeps passwords, client secrets and IDs. A volume moves to a new namespace with its data (k3d local-path). Both test setups were removed.

December 18: rebased on `claude/release-0.7.2` at `2ec35cf`. The founder's choices are in the doc's section 5. `scripts/migrate-to-posterra/migrate.py` (`plan`, `run`, `undo`, `finish`) passed an end-to-end move on the `posterra-preview` cluster (founder's approval), from 0.7.2 under the old names to a build of the renamed code: see the doc's section 4.

The R3 migration test is built: the harness is in `scripts/migrate-to-posterra/ci`, and the workflow sits on the trial branch until the real run. All 192 checks passed in a local run on `posterra-preview`: see the doc's section 4.

Open: the 0.7.2 tag, then the real rename run with its follow-ups and the workflow, the first CI run (push needs approval), and the Spark move (separate approval).

Paths: `scripts/rename/`, `scripts/migrate-to-posterra/`, `docs/rename-to-posterra.md`, this file. Overlap: none with 0.7.2 until the real run, which comes after the tag.

## December 17 platform admins from the console

Branch `claude/admin-access` from `claude/release-0.7.2` at `6c9f732`, by Claude Code, to fold into 0.7.2. Found on the Spark: adding a user as Platform admin from **Users** failed with Keycloak 403 and left a user without roles (that user was deleted on the founder's request).

Cause: since 0.4.0 `keycloak.adminConsole.roles` gave the Platform admins group `realm-admin`. Keycloak 26 refuses a group join that gives a role the caller doesn't hold, and the Platform API's service account holds only `REALM_MGMT_ROLES`. Shown on a throwaway Keycloak 26.8.2: a group with `realm-admin` or `view-clients` answers 403, and a group within the service account's roles answers 204. A member of that group still opens the realm's admin console (`whoami` 200) and manages users and groups.

Done:
- Default console roles are now `view-realm`, `view-users`, `query-users`, `query-groups`, `manage-users`. The chart fails on any role outside the service account's set.
- The bootstrap takes every realm-management role outside that set off every Posterra group and console group, and adds the configured ones. It was run twice against a Keycloak seeded like 0.7.1: `realm-admin` came off, the roles went on, the second run changed nothing, and the service account then added a user to Platform admins (204).
- `POST /api/users` is all or nothing. A refused group gives a plain message instead of Keycloak's bare 403.
- Tests: `tests/test_users.py` and `tests/test_realm_admin_console.py` (8 tests). Full API suite 235 passed, 1 skipped. Ruff, Helm lint and renders, and the console build pass.

Security: this lowers privilege. Platform admins lose full realm control in Keycloak (clients, realm settings), and `kcadmin` keeps it. The service account's roles don't change.

Open: founder approval to push and fold into 0.7.2. The Spark gets the fix with its 0.7.2 upgrade (separate approval).

Paths: `platform-api/posterra_platform/{cli.py,adapters/keycloak.py,routers/users.py,routers/misc.py}`, `platform-api/tests/`, `deploy/helm/posterra/{values.yaml,templates/keycloak.yaml}`, `deploy/README.md`, `portal/src/pages/Users.tsx`, `CHANGELOG.md`, this file. Overlap: none with the 0.7.2 session's paths except `CHANGELOG.md` and this file (separate entries).

## December 17 release 0.7.2

Branch `claude/release-0.7.2` from `claude/easy-start-plan`, by Claude Code. This is the 0.7.2 row of [runs-itself.md](runs-itself.md): an honest baseline before 0.8.

**Done:**
- **Docs:** [my-workspace.md](my-workspace.md), a full guide to My workspace; `my-ai.md` was a fragment and now points to it. Also the install guide's sizing line.
- **Feature validation on the founder's Spark (0.7.1),** with the founder's approval. All results are in [feature-validation.md](feature-validation.md).
  - The browser tests had been out of date since #78 and #79, and now follow the console.
  - Every file passed. Gateway's embeddings test needed a second run while a CPU model loaded.
  - The Beta labels stay: their exit checks need real provider accounts.
- **Bugs the run found, fixed:**
  - "Alerts firing" counted cleared alerts: a new `GET /api/observability/alerts/firing`.
  - Stale answers when a page reloads: `useLoad` keeps only the newest answer.
  - The model test returned a 500 on a slow model.
  - The executive report printed its decisions last.
  - Long owner names on Overview ran under their badges.
- **Platform admins from the console:** merged from `claude/admin-access` (see its section).

**Validation:**
- Platform API: 236 passed, 1 skipped, with the full repository and `libatomic1`.
- ruff check and format: clean.
- `check_templates`: passes.
- Console and demo builds: pass.
- Browser checks:
  - the race, against the live API, with the old and new consoles;
  - the report printed from Spark data (one page) and demo data (decisions on page one);
  - the Overview list at three widths.

**Open:** the version bump to 0.7.2, then the founder's approval for the PR, the tag, and the Spark upgrade.

Expected paths: `docs/`, `README.md`, `CHANGELOG.md`, `portal/src/{ui.tsx,App.tsx,styles.css,pages/Home.tsx,pages/Report.tsx,demo/data.ts}`, `platform-api/posterra_platform/routers/{observability.py,gateway.py,my_ai.py}`, `platform-api/tests/`, `tests/functional/`, the version files, this file. Overlap: builds on the unmerged plan branch (PR #84); `claude/admin-access` merged in.

## December 17 plan: easy start first

Branch `claude/easy-start-plan` from `main` at `e2740f8`, by Claude Code. The founder's goal is for Posterra and Posterra Code to be easy to use and set up for IT departments that aren't very technical, while still supporting the most complex use cases.

The founder decided on 2026-12-17, recorded in [ADR-0025](adr/0025-easy-start-and-posterra-everywhere.md):
- **Order:** easy start first, then Care, then Control and depth.
- **Essentials:** new installs start with sign-in, console, gateway and database; Studio, traces and dashboards are add-ons.
- **Rename:** no trace of the old name anywhere, with a tested migration for existing installs. This supersedes ADR-0021's internal names.
- **Enterprise:** AKS validation when a test subscription is ready.
- **Marketplace:** the trademark search doesn't hold anything else up.

Scope: documentation only.
- [runs-itself.md](runs-itself.md) gets:
  - the review;
  - three measures of "easy";
  - Essentials, the one-command install with an internal-only option, and the full rename (R5 to R7);
  - an enterprise track, X1 to X4;
  - the new release order: 0.7.2, then 0.8 Easy start, 0.9 Care, 0.10 Control and depth.
- The README's plan line and ADR count are updated.

Expected paths: `docs/runs-itself.md`, `docs/adr/0025-easy-start-and-posterra-everywhere.md`, `docs/adr/0021-rename-to-posterra.md` (status line), `README.md`, this file. Overlap: no open pull requests.

Next:
1. **0.7.2:** re-run feature validation on 0.7.1, fix the docs, fix the demo home page.
2. **0.8:** the rename and its migration, on their own branch before any other 0.8 work.

## December 16 README and code comments

Branch `claude/readme-comments` from `main` at `376e37c`, by Claude Code, at the founder's request ("make sure the Posterra code is very well commented and the README is current with all the changes we've made"). No behaviour changes.
- **README:** releases 0.5.0 to 0.7.1, My workspace (was My AI), Posterra Code download, coding agents and skills, budgets, key governance, AI operations and value, the public demo, 24 ADRs, sizing and the install test, current screenshots.
- **Comments:** a docstring or comment on every function, class and export in `platform-api/posterra_platform`, `scripts`, `portal/src` and `clients/vscode` that lacks one, saying what it does and why where that isn't plain from the name; a header comment on every source file, Helm template and workflow without one. Tests keep their descriptive names. Route handler docstrings also become the API's OpenAPI descriptions.

Expected paths: `README.md`, `platform-api/posterra_platform/`, `scripts/`, `portal/src/`, `clients/vscode/`, `deploy/helm/posterra/`, `.github/workflows/`, this file. Overlap: no open pull requests; remote `codex/*` branches are already merged (#78, #79).

Also: the chart's description and the console's package description now match the README; two Posterra Code comments that still described personal mode and organisation guidance levels as future work were corrected. Each docstring was checked against the code it describes, and about 30 first drafts were corrected on the way.

Validation: Platform API 226 passed, 1 skipped (rego-cpp needs `libatomic1`, which the slim test image lacked); ruff check and format clean for the Platform API, Studio add-ons and scripts; console and demo builds (type-checked); Posterra Code type-check and 107 tests passed; `helm lint` for the personal and enterprise profiles; every profile renders, and the rendered chart differs from the previous commit only in docstring text inside the Studio and gateway add-ons and their two config checksums. Coverage: every non-test Python function and class, and every TypeScript export, has a docstring or comment.

## December 16 release 0.7.1

Branch `claude/release-0.7.1` from `main` at `ebcdbe0`, by Claude Code. `v0.7.0` was tagged on `809dded` on 2026-12-16 with the founder's approval; the image and chart are published, signed and pull without signing in. Scope, from the 0.7.1 row of [runs-itself.md](runs-itself.md):
- **Studio network limits:** a NetworkPolicy that lets Langflow pods reach only Posterra's own services, DNS and the database, with settings for the internet and other addresses; the web page fetch component and its template leave the default Studio catalog. Upgrade notes for installs that use them.
- **Posterra Code text:** the console's setup steps point to the published releases instead of asking an admin for the file.
- **Install from the release (R2)** in CI, and the chart support it needs.
- **Sizing (R4)**, measured on the CI install.
- **Changelog** lines for #78 and #79, which merged without them, and the version bump.

Expected paths: `deploy/helm/posterra/{values.yaml,templates/networkpolicy.yaml,templates/*.yaml}`, `deploy/install.sh`, `.github/workflows/`, `platform-api/posterra_platform/routers/studio.py`, `platform-api/tests/`, `portal/src/pages/CodingTools.tsx`, `docs/`, `CHANGELOG.md`, the version files, this file. Overlap: no open pull requests.

Found and fixed on the way: ClickHouse kept its own logs with no expiry (85 GiB in a day and ~7.5 busy cores on the founder's Spark install; the founder approved dropping them there on 2026-12-16), the guided installer failed with Helm 4 (`helm list --all`), and on kernels with `apparmor_restrict_unprivileged_unconfined=1` k3s's pod AppArmor profile denies every signal inside a container, so PostgreSQL never started on one Linux VM (k3s-io/k3s#15079; `deploy/apparmor/` carries containerd 2.4.3's fixed profile until the pinned k3s ships it). The install test also needed `global.tls.caSecret`, which customers with an internal certificate authority need too.

Validation: Platform API 226 passed, 1 skipped; ruff clean; `helm lint` for every profile and kubeconform (379 resources valid); shellcheck and actionlint clean; console and demo builds. The Studio egress policy was checked on k3s with probe pods (allowed and denied destinations, with and without `internet`) and from the real Langflow pod in CI's k3d job. ClickHouse's new settings and the cleanup job were checked on 25.8 in Docker with an upgrade from default settings (data kept). The install test passed on PR #82 (run 49847988952): install in 2 min 40 s, the installer's checks, a sign-in as `posterra-admin` reporting the branch's version, and the measured size now in [sizing.md](install/sizing.md). The founder merged PR #82 and approved the `v0.7.1` tag; the install test on the tag passed (run 49861538723: install in 4 min 27 s from the published image, sign-in reporting 0.7.1).

## December 15 plan: Posterra that runs itself

Branch `claude/care-plan` from `main` at `4483ebc`, by Claude Code. From 2026-12-15 the founder moved all Posterra development to Claude Code; the Codex branches `codex/console-self-service` and `codex/overview-reports-first` were merged as #78 and #79, and no other work is in progress. Open overlap: PR #80 (`claude/demo-roles`, public demo only).

Scope: documentation only. [runs-itself.md](runs-itself.md) sets out the founder's goals (quick deployment for a small IT team, a UI and settings people understand, executive reports, Posterra Code in minutes, easy component updates and little ongoing care, an emergency stop and automatic blocking of agents and models, AIOps) and the plan to meet them, release by release. [ADR-0024](adr/0024-posterra-cares-for-itself.md) records the decisions: one version tested together, a signed self-update with rollback, security releases automatic by default and feature releases by an admin, proven backups, an emergency stop the gateway enforces without the Platform API, and automatic blocking rules that start in monitor mode.

Next: the founder approves tagging `v0.7.0` (R1); then install-from-release in CI (R2) for 0.7.1.

## December 13 Posterra Code release downloads

Branch `claude/code-release` from `main` at `1a3f4cf` (after PR #73), rebased onto `2dbe69c` (after PR #74), by Claude Code. The founder wants a download for Posterra Code on The Bayes Group's site and chose a GitHub release built by CI over hosting the file on the site. The founder chose to wait for 0.3.0 (skills); main is now 0.4.0 (skills and local MCP servers), and the workflow can only release commits that contain it, so the first public version is 0.4.0. Scope: a tag-triggered workflow (`posterra-code-v<version>`) that checks the tag is on main and matches `package.json`, runs the extension's checks, builds the VSIX, records build provenance and creates a release never marked Latest; install steps in the extension's README and `docs/posterra-code.md`; a section in the release runbook. No code changes. Expected paths: `.github/workflows/release-vscode.yml`, `clients/vscode/README.md`, `docs/posterra-code.md`, `docs/runbooks/releasing.md`, `CHANGELOG.md`, this file. Overlap: the phase 2b branch `claude/code-local-mcp` merged first (PR #74) and edited `clients/vscode/README.md`, `docs/posterra-code.md`, `CHANGELOG.md` and this file in other sections; the rebase was clean. Marketplace and Open VSX publishing still wait for the trademark search.

## December 12 demo version stamp

Branch `claude/demo-version` from `main` at `621ff55`, by Claude Code, after the founder asked to check the hosted demo. demo.thebayesgroup.com served the 2026-12-07 build of `a37f90d` (its main bundle is byte-identical to a local production build of that commit) and missed the nine merges since: the `posterra-demo` Worker was uploaded by hand, not connected to the repository, so no merge redeployed it. Scope: `portal/scripts/demo-assets.mjs` writes `version.json` (commit and build time, `no-store`), `docs/public-demo.md` says how to read it, and the Executive report's **Decisions waiting** list keys items by text instead of page (two savings items shared the key `savings`; React warned in development builds). Expected paths: those two files, `portal/src/pages/Report.tsx`, `CHANGELOG.md` and this file. The open branch `claude/code-gateway-url` (#66) touches none of them.

Validation: both portal builds with the typecheck; `dist-demo/version.json` names the build's commit; a headless browser check of the demo build (nine pages, tour dismissed) showed content on each page, no script errors and no requests outside the demo. Outside the repository, a monitor on the founder's server compares the live `version.json` with `main` and alerts when the demo falls behind. Open items: connect the Worker to the repository in Cloudflare (founder), and deploy. The founder reviews the pull request before merge.

## December 4 runtime hardening

Codex wrote this work on 2026-12-04 and 2026-12-05 as uncommitted changes on `9f997ff`. On 2026-12-10 Claude Code moved it to branch `claude/runtime-hardening` from `main` at `3914dd9`. Agent review decisions keep main's advisory lock and revision check and now write the audit event in the same transaction. The work updates the installer, smoke-test diagnostics, agent review transactions, authentication and health caches, and admin queries. Focused API tests, the portal and demo builds, workflow lint, and the installer summary and port-binding checks passed. Concurrent decisions were exercised against a disposable PostgreSQL 17 instance. Hosted Linux CI and a full k3d install are pending. The founder reviews the pull request before merge.

Follow-up on the same branch adds database readiness, complete gateway pagination for the admin key list with a bounded lookup time, and SQL estate aggregation. All 27 targeted tests, both portal builds, and four Helm profile renders passed. A local SQLite comparison returned identical views for 101 apps and 30,000 usage rows.

## December 13 Posterra Code phase 4: skills in Posterra

Branch `claude/code-skills-platform` from `main` at `2dbe69c` (after PR #74), by Claude Code. Phase 4 of [posterra-code-next.md](posterra-code-next.md), the basic organisation library the founder placed in the Apache-2.0 core on 2026-12-12. Scope:
- **Skills library in the Platform API:** new `skills` and `skill_versions` tables; builders and admins add skills and versions (a written SKILL.md and posterra.yaml, a folder or a zip), checked against the Agent Skills standard and the posterra.yaml format; each version names the groups that get it.
- **Reviews on Governance → Approvals:** reviewers and admins review new skills and new versions, as they review agents; nobody approves their own; platform admins' own versions go live without review, as their agents do. Approved versions are kept, so an admin can roll back.
- **Delivery to clients:** `/api/ide/config` gains `skills` (only those the key's groups may use), `level` and `skill_sources`, and a new `GET /api/ide/skills/{name}` serves a skill's files to a coding-tools key.
- **Guidance levels per group:** set on the Coding agents page. The `ide` point enforces them: a check that says the agent would act without asking is denied when the level doesn't allow that, and the Connector Hub's MCP server hides tools that make changes from Guided keys.
- **Console:** a Skills page under Build, skills on Approvals, levels and skill sources on Coding agents, and demo data for each.
- **Posterra Code 0.5.0:** downloads organisation skills into its storage, gives them precedence, caps the developer's level at the organisation's, says in each check whether it would act without asking, and follows the skill sources the admin allows.

Expected paths: `platform-api/posterra_platform/{db.py,ide.py,skills.py,routers/ide.py,routers/skills.py,routers/hub.py,main.py}`, `platform-api/tests/`, `portal/src/**`, `clients/vscode/**`, `docs/{ide-api,posterra-code,posterra-code-next,approvals,coding-tools,policies}.md`, `deploy/helm/posterra/templates/oauth2-proxy.yaml` (one gateway skip route), `CHANGELOG.md`, this file. Overlap: PR #75 (`claude/code-release`, another session) edited `CHANGELOG.md`, `docs/posterra-code.md`, `clients/vscode/README.md` and this file in other sections; it merged first and this branch was rebased onto `44e0410` cleanly.

Validation: Platform API suite 224 passed, 1 skipped, with `ruff check` and `ruff format --check` clean; 9 new tests (`tests/test_skills.py`: the eight built-in skills pass the Python checks, the format checks, zip safety (paths, symlinks, encrypted and oversize entries), the review flow and delivery by group, versions, rollback, retire, restore and the audit record, upload problems, levels at the check, and the safe-command list matching the extension's; `test_connectors.py`: Guided keys get only read tools). Extension: both typechecks, 107 unit tests (4 new: the digest matches the Python value, safe paths, sync with precedence and sources, checksum and unsafe-path refusal, removal), the VSIX package (0.5.0), and end to end against the local gpt-oss-120b: personal mode 27 of 27; organisation mode, through the stand-in, 21 of 21 in two runs, after a first run where the model fixed the bug without looking up the ticket (20 of 21; the check request now carries `auto`, and nothing else on that path changed). A first run without Python in the container failed the two checks that run the fixture's tests afterwards; the rerun with Python passed them. Console: `npm run build` and `npm run build:demo`; screenshots of Skills, the skill editor, Approvals with a skill open, Coding agents and the workspace Skills tab at 1440 and 390 pixels, light and dark, reviewed with no script errors or overflow. Helm: `helm lint` clean, and the render shows the new gateway skip route. The whole chain ran once against a real Platform API (SQLite, development sign-in) with the extension's own code: a builder adds a skill, can't approve it, a reviewer approves it, an admin sets levels; a developer in `payments` gets level Guided and the skill (checksum verified, listed first), one in `support` gets neither the skill nor its download; at Guided an unasked write is denied, an asked one allowed and a check without `auto` denied; at Standard `pytest` runs and `rm` is denied (12 of 12). Security notes: skill files are untrusted content from builders; reviewers see the exact files and checksum they approve, and the extension refuses a download whose checksum differs or whose paths leave the skill's folder. Uploads are limited (100 files, 512 KB each, 1 MB in all), and zips with symlinks, encryption or unsafe paths are refused. The skills download is open at the gateway like `/api/ide/config` and checks the coding-tools key itself; it serves only approved, live versions for the key's groups. `auto` is reported by the client, so the level check stops an honest client being used at a higher level, not a modified one: policies and network controls remain the hard limits, as ide-api.md says. A key's groups are a snapshot from when it was issued. Not yet run: real VS Code with organisation skills, Windows, and the Spark deploy (it needs the founder's approval). The founder reviews the pull request before merge.

## December 13 Posterra Code phase 2b: your own MCP servers

Branch `claude/code-local-mcp` from `main` at `1a3f4cf` (after PR #73), by Claude Code. Phase 2b of [posterra-code-next.md](posterra-code-next.md): in personal mode, Posterra Code offers tools from the developer's own MCP servers, listed in `~/.posterra/mcp.json` and the workspace's `.posterra/mcp.json` (the usual `mcpServers` format), over stdio or Streamable HTTP. Scope: the config format and its checks; a stdio transport beside the existing HTTP client; a tool source for the personal backend; approval before a workspace's server first starts, and again when its entry changes; a small, fixed set of inherited environment variables; skills' `tools:` naming local tools as `<server>.<tool>`; the guidance levels applied as for Connector Hub tools; the servers' state in the panel. Organisation mode keeps the Connector Hub only. Expected paths: `clients/vscode/**`, `docs/posterra-code.md`, `docs/posterra-code-next.md`, `CHANGELOG.md`, this file. Overlap: no open pull requests; the remote branches left (`claude/code-personal-mode`, `claude/demo-version`) are merged.

Validation: both typechecks; 103 unit tests (14 new: the mcp.json format and its checks, fingerprints, variables, workspace names, the inherited environment, quoting, tool names, a real stdio server process with its roots, environment, errors and stopping, servers that exit early or aren't installed, approvals kept per entry and per workspace, missing variables, plain HTTP and crashes, Guided and skill tool scope, and the prompt); the VSIX package (0.4.0). End to end against the local gpt-oss-120b: personal mode passed 27 of 27, including the six new checks with `e2e/fake-mcp-server.mjs` as the developer's own server over stdio (at Guided, a ticket looked up without asking and the tool that changes it not used; at Standard, that tool asked first and the note reached the server). Organisation mode, through the stand-in, passed 21 of 21 in two runs; an earlier run had the model stop before running the tests once (2 of 21 failed, unrelated to this change, which leaves Hub tool names and checks as they were). Panel screenshots in dark and light themes at 280, 360 and 620 pixels were reviewed: the Advanced section no longer overflows, and servers that need the developer show above the skill cards. Security notes: a workspace's servers are untrusted repository content: none starts until the developer has seen the exact command line or address, folder, variables set and environment variables read, and allowed it; the approval is kept per entry and per workspace, and any change asks again; a workspace server can't take the name of one of the developer's. Stdio servers inherit only `PATH`, `HOME`, `USER`, `SHELL`, `TERM`, `LANG` and their Windows equivalents, plus their own `env`. HTTP servers must use HTTPS unless local. `readOnlyHint` is the server's own claim; tool output goes to the model as data, and the guidance levels and approvals limit prompt injection through it. Organisation mode doesn't read these files. Not yet run: Windows, and real third-party MCP servers. The founder reviews the pull request before merge.

## December 12 Posterra Code phase 3: skills in the extension

Branch `claude/code-skills` from `main` at `128f9c8` (after PR #72), by Claude Code. It was started on `claude/code-personal-mode` before #72 merged, at the founder's request, and rebased onto `main` once #72 merged. Phase 3 of [posterra-code-next.md](posterra-code-next.md): the skill format and runner (SKILL.md strictly to the Agent Skills standard, checked like `skills-ref validate`; Posterra's settings in `posterra.yaml`), the eight built-in skills the founder chose, built-in, repository (`.posterra/skills/`, `.claude/skills/`) and user (`~/.posterra/skills/`) skills, a task-first panel, and local guidance levels (Guided, Standard, Expert). Organisation skills, the console Skills page and server-side level enforcement are phase 4. Expected paths: `clients/vscode/**`, `.github/workflows/ci.yml` (skill validation), `docs/posterra-code.md`, `docs/posterra-code-next.md`, `CHANGELOG.md`, this file. Overlap: no other open branch touches these paths.

Validation: both typechecks, 89 unit tests (19 new: the format and its checks, loading and precedence, levels and safe commands, suggestions, failing-test parsing, tool scope, Git changes, and the agent at each level with skills), the VSIX package (0.3.0, with the eight skills) and the standard's own validator (`agentskills validate`, skills-ref 0.1.1) on all eight built-in skills, which CI now runs with hash-pinned requirements. Panel screenshots in dark and light themes at 280, 360 and 620 pixels were reviewed and the layout tightened. End to end against the local gpt-oss-120b: personal mode and organisation mode (through the stand-in) each passed 21 of 21, and the skill checks alone passed 12 of 12 in five further runs. In them, a novice at Guided finishes **Fix a failing test** from its card with a plan before any change, every change reviewed, every command asked with a reason, no model or tool chosen, the test passing and the test file untouched; **Explain this code** and **Review my changes** change nothing. Two model habits found on the way are handled: gpt-oss sends commands as `cmd` lists, and sometimes plans in plain text (asked once for a plan, then the text becomes the plan card). Security notes: repository and user skills are untrusted input, like `AGENTS.md`: their instructions come after the working and organisation rules, they can't raise the level, scripts run only through the checked and approved command tool, and only the running skill's own folder is readable without asking. Levels are local guidance until phase 4 enforces them at the `ide` policy point. Not yet run: a skill against the real Anthropic, OpenAI or Gemini APIs. The founder reviews the pull request before merge.

## December 12 Posterra Code phase 2: personal mode

Branch `claude/code-personal-mode` from `main` at `137d0c7` (after PR #69), by Claude Code. Phase 2 of [posterra-code-next.md](posterra-code-next.md): a personal backend for the five interfaces, so Posterra Code runs with the developer's own Anthropic, OpenAI, Google Gemini or other OpenAI-compatible key and no Posterra. Scope: provider sign-in with the key in VS Code's secret storage; an Anthropic Messages API connector (official `@anthropic-ai/sdk`, bundled); the OpenAI-compatible connector reused for OpenAI, Gemini and others; a model catalog shipped in the extension with role picks and price overrides; a local spend ledger against a monthly budget; local action checks labelled guidance; `AGENTS.md` rules; and the `posterra.mode` lock. Local MCP servers follow in a separate pull request (phase 2b) to keep this one reviewable. Expected paths: `clients/vscode/**`, `docs/posterra-code.md`, `docs/posterra-code-next.md`, this file. Overlap: none open; PR #67 (`claude/demo-version`) is merged.

Validation: both typechecks, 70 unit tests (16 new: the Anthropic connector against a fake streaming server, the catalog, the personal backend, the ledger, guidance and addresses) and the VSIX package (0.2.0) passed. End to end against the local gpt-oss-120b with no Posterra and no key, personal mode passed 9 of 9 checks: a bug fixed with tests passing, guidance asking before `rm -rf` while commands ran on their own, Plan mode changing nothing, and the ledger counting spend. Organisation mode through the stand-in passed 9 of 9 as before. Not yet run: a task against the real Anthropic, OpenAI and Gemini APIs, which needs paid keys and the founder's agreement. Security notes: provider keys stay in secret storage and go only to their provider; the Anthropic client pins its address and turns off OpenTelemetry and logging; the lock and the monthly budget can't be set by a workspace. Pre-existing and out of scope: `posterra.gatewayUrl` is machine-overridable, so a trusted workspace's settings can point the Posterra key at another address. The founder reviews the pull request before merge.

## December 12 Posterra Code phase 1: interfaces

Branch `claude/code-interfaces` from `main` at `9f3d903` (after PR #68), by Claude Code. Phase 1 of [posterra-code-next.md](posterra-code-next.md): put the extension's Posterra-specific parts behind five interfaces (`SetupSource`, `ModelClient`, `ActionChecker`, `SpendMeter`, `ToolSource`) in `clients/vscode/src/backend/`, with today's behaviour as the organisation version. No visible change. It also lays groundwork for moving the extension to its own repository later, as the founder agreed: the extension stays self-contained, `ide-api.md` says what the config's `version` guarantees, and extension releases get their own tags. Expected paths: `clients/vscode/**`, `docs/posterra-code.md`, `docs/ide-api.md`, this file. Overlap: `claude/demo-version` (PR #67, another session) edits this file in a different section.

## December 12 Posterra Code skills and personal mode (design)

Branch `claude/code-modes-design` from `main` at `97c7829` (after PR #66), by Claude Code. The founder wants Posterra Code to be a very simple extension that lets novice users use skills, MCP tools and the right model for their task, in a controlled and guided way, and to work directly with Anthropic or OpenAI when there is no Posterra gateway. Scope: design only, no code. A design note (`docs/posterra-code-next.md`) and [ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md), proposed, which updates ADR-0022. Expected paths: those two files, a pointer in `docs/posterra-code.md` and `docs/vscode-extension.md`, and this file. The founder answered the five open questions the same day (free/paid line, the eight built-in skills, Gemini through its OpenAI-compatible endpoint, the catalog shipped with each release, publishing after personal mode and the trademark search). The design records them, and the Posterra Code row in `docs/enterprise.md` now matches the free/paid line. Overlap: `claude/demo-version` (another session) also edits this file and `CHANGELOG.md`; only this file overlaps, in separate sections.

## December 12 Posterra Code gateway address

Branch `claude/code-gateway-url` from `main` at `621ff55` (after PR #65), by Claude Code. The founder's first install of Posterra Code reported "no coding agents API" and no chat models: the sign-in had the OpenAI base URL (`…/v1`) that My AI shows for other tools, so `/api/ide/config` answered 404. Scope: the extension drops a trailing `/v1` (or `/api/ide/config`) from the address and names the address in the 404 message (version 0.1.1); My AI gets a **Posterra Code** tab with the right address. Expected paths: `clients/vscode/{src/posterra.ts,test/posterra.test.ts,package*.json}`, `portal/src/pages/CodingTools.tsx`, `docs/posterra-code.md`, `CHANGELOG.md`, this file. No other branch is open, so nothing overlaps.

## December 12 console views and key approvals

Branch `claude/console-views` from `main` at `f1915db` (after PR #64), by Claude Code. Scope, as the founder asked: (1) separate what an admin sees from what a developer sees, with an "Admin console | My workspace" switch in the header for admins, reviewers and compliance users, where My workspace is exactly the developer view; (2) a "Key requests" section on Governance → Approvals so an admin approves coding-tools keys in Posterra without opening LiteLLM, and when a ServiceNow catalog approval is still pending, an admin can approve ahead of it with a reason that goes on the ticket and in the audit log; (3) the key request form says why Send is unavailable (purpose of 10+ characters, at least one model). Expected paths: `portal/src/App.tsx`, `portal/src/pages/{Approvals,Keys,CodingTools}.tsx`, a shared key requests component, `portal/src/api.ts`, demo data, `platform-api/posterra_platform/routers/key_requests.py`, `platform-api/tests/test_coding_tools.py`, and docs (`docs/coding-tools.md`, `CHANGELOG.md`, this file). No other branch is open, so nothing overlaps.

## December 12 Posterra Code extension

Branch `claude/vscode-extension` from `main` at `677cc24` (after PR #63), by Claude Code. Scope: **Posterra Code**, a VS Code extension in `clients/vscode/`. It is Posterra's own coding agent harness under [ADR-0022](adr/0022-vendor-agnostic-coding-agents.md), and it takes the place of the Cline fork in [ADR-0020](adr/0020-posterra-code-extension-from-cline.md). The founder asked for Cline-like features, provider-agnostic models and a spend badge at the top of the panel that changes color as the developer nears their budget. It signs in with the developer's Posterra coding-tools key, talks only to the Posterra gateway (OpenAI-compatible chat with tools, Connector Hub MCP), and uses `GET /api/ide/config` and `POST /api/ide/actions/check` from PR #62. Expected paths: `clients/vscode/**`, a CI job for it, and docs (`docs/posterra-code.md`, `docs/vscode-extension.md`, `docs/ide-api.md`, `CHANGELOG.md`, this file). No server changes planned. No other branch is open, so nothing overlaps.

Built: an agent panel with Plan and Act modes, approvals with VS Code's diff view, commands, `@` mentions, Connector Hub tools over MCP, task history and undo, organisation and workspace rules, and a policy check before every action. The spend badge is green, yellow, orange and red at 50, 75 and 90 percent, and solid red when the budget is used up. The status bar shows the same figure. The kill switch stops the agent at its next call. The new CI job runs the type check, the unit tests and the VSIX package.

Validation, all local in containers: the type check, 49 unit tests (budget levels, streaming and tool-call assembly, exact edits, the API client's 401, 403 and fail modes, MCP, `@` mentions, and the agent loop with a fake model and host), and a clean `npm ci` with the VSIX package.

`e2e/agent.ts` ran the extension's agent without VS Code against gpt-oss-120b on the Spark, through a local stand-in for Posterra (`e2e/fake-posterra.mjs`). All nine checks passed, twice:
- a bug fix guided by a Connector Hub ticket, with approvals, after which the tests pass;
- a package install blocked by policy. The model then tried `pip install -r requirements.txt`, and that was blocked too;
- Plan mode changing nothing.

Screenshots of the built panel in Chromium covered every state at 280, 360 and 560 pixels in VS Code's Dark Modern and Light Modern colors, with no script errors.

Not run: the extension inside VS Code itself. The VS Code server on the Spark has no browser UI, and downloading one wasn't approved. The agent hasn't run against the live Posterra either, because that needs a coding-tools key. The founder reviews the pull request before merge.

## December 11 coding agents page

Branch `claude/ide-console` from `main` at `a4395a1` (after PR #62), by Claude Code. It adds the console's **Coding agents** page under Build for the admin API from #62, and extends `GET /api/ide/settings` with what automatic picks for each role, the gateway and config addresses, the live `ide` policies and each client's inventory id. The demo build has sample data for the page. No other branch is open, so nothing overlaps.

Validation: `tests/test_ide.py` (9 passed), both portal builds with the typecheck, and screenshots of the demo build at 1440 and 390 pixels and in dark mode with no script errors. The same day the founder approved upgrading the Spark install (`dgx-spark-shared`) to `a4395a1`: Helm revision 34, chart 0.6.0, all pods ready, `helm test` passed, the gateway kept every alias, and the two `/api/ide` routes answer through the gateway proxy (401 without a key) while `/api/ide/settings` still needs a sign-in. On its PostgreSQL the upgrade created `ide_clients`, `ide_actions` and the `aliases.capabilities` column. The agent check passed for `agent-default` (gpt-oss-120b on vLLM, 5 s) and timed out for `agent-fast` (qwen3:8b on CPU Ollama, 120 s). Open items: the companion extension and Claude Code hook, the harness, an `ask` decision, and IDE sign-in without a key. The founder reviews the pull request before merge.

## December 11 coding agents API

Branch `claude/ide-api` from `main` at `3a27464`, by Claude Code. It builds the server side of step 2 in [vscode-extension.md](vscode-extension.md) under the founder's 2026-12-10 decision that every Posterra coding client uses one Posterra-issued key, whatever model provider is behind the gateway ([ADR-0022](adr/0022-vendor-agnostic-coding-agents.md)). The branch adds `GET /api/ide/config`, `POST /api/ide/actions/check`, admin settings and per-alias capabilities with an agent check, an `ide` policy point with replay, coding agents in the inventory with the kill switch, the Policies page changes and the gateway proxy route ([ide-api.md](ide-api.md)). No other branch was open, so nothing overlaps.

Validation: the full API suite on rego-cpp and on OPA 1.4.2 in CI's order (217 passed, 1 skipped), ruff, the CI lint for studio and scripts, the template check, both portal builds, shellcheck, and Helm lint and renders for five profiles passed locally in containers. Screenshots of the demo build's Policies and Fleet pages at 1440 and 390 pixels showed no script errors. Not yet run: PostgreSQL, and a k3d install with a live key through the gateway proxy. PR #62 merged 2026-12-11. Open items: a console page for IDE settings (done on `claude/ide-console`), the companion extension and Claude Code hook, the harness, an `ask` decision, and IDE sign-in without a key. The founder reviews the pull request before merge.

## December 14 console self-service

Branch `codex/console-self-service` starts from the local `origin/main` at `809dded` (release 0.7.0). Scope covers workspace navigation, the first-agent checklist and Studio handoff, publication status, the admin decision list, coding access and agent-owner confirmations. The theme, portal and agent API share the existing publishing and authorization rules. The personal publication list filters by the authenticated subject even for platform admins. The Studio button checks the current draft before presenting a publication action.

Validation: production and demo portal builds, Studio JavaScript syntax, targeted Ruff checks, Helm lint, and the API suite (224 passed, 1 skipped). Headless Chromium with synthetic API data covered workspace navigation, review links, mobile width, Escape and focus restoration, admin Home and Studio submission through approval.

The workspace uses the existing Studio templates and Playground. No shared deployment or PR created.

The follow-on regrouped admin navigation into Overview, Approvals, AI usage & costs, Governance, Platform settings and Help. Saved paths and role filtering still work, and console search matches phrases such as “spending limits.” Create an agent now opens the first-agent guide in Studio. The public demo adds a separate builder tour at `?tour=builder` with sample publishing status. Production and demo builds, Helm lint, and Chromium checks passed, including a saved Studio catalog link, admin search, the guide and both demo tours.

Authenticated local validation used the current Platform API, real Langflow 1.13.4, signed short-lived test identities verified by both services, and an HTTP model/gateway fixture. Chromium covered the builder’s console-to-Studio guide and approved gallery, submission, reviewer approval, publication, and coding access request, approval and collection. A draft built from the approved repository template returned the expected synthetic response through the real Langflow run endpoint. A second collection returned HTTP 410 and a different builder received HTTP 404. The walkthrough prompted edits to Studio’s template entry copy and the approval queue’s access location. Full Keycloak and oauth2-proxy sign-in, a real provider, and a shared deployment were outside this local run.

The founder approved deployment to the local `posterra-preview` k3d cluster. Imported `docker.io/library/posterra-self-service:preview` locally and upgraded Helm release `posterra` in namespace `posterra` from revision 1 (0.6.0) to revision 2 (0.7.0) on December 14. The server-side dry run and atomic upgrade succeeded. Helm smoke test passed, including the local `agent-fast` model call. Separate cookie-jar tests completed real Keycloak and oauth2-proxy callbacks for builder and admin, verified active roles, and confirmed builder single sign-on to authenticated Studio projects. The shared Spark install was outside the rollout.
Chromium with a fresh profile also passed builder sign-in from Console, the Studio guide and authenticated return link without a second password prompt, a signed-out Studio redirect, and a separate admin sign-in to Overview and Approvals.

The founder separately approved the shared Spark rollout. The same image verified in preview was tagged locally as `docker.io/library/posterra-self-service:spark-0.7.0` and imported into `k3d-posterra`. The server-side dry run and atomic Helm upgrade succeeded. Release `posterra` in namespace `posterra` advanced from revision 38 (0.6.0) to revision 39 (0.7.0). Fresh Chromium profiles and explicit OAuth callback checks verified builder and admin Keycloak sign-in, the signed-out Studio redirect, builder Studio SSO and the first-agent guide, and admin Overview and Approvals. The builder's approvals API request returned 403. Helm smoke passed with a real `agent-default` model completion.

The AI summary follow-up was deployed only to `posterra-preview` as Helm revision 4. The preview checks caught that imported model usage has no rows on a gateway-only install, so the summary now shows gateway model routes separately and displays sub-cent spend. Helm smoke passed. A signed-in Chromium session compared rendered key counts, key spending, total spend, model-route and imported-model counts, and agent states with the preview APIs for 7 and 30 days. Preview had one active user key, one populated gateway model route, and zero active Studio agents or traced runs. The demo fixture exercised populated agent metrics. Shared Spark stayed on revision 39.

The action-first summary was deployed only to `posterra-preview` as Helm revision 5. Server-side dry run, atomic upgrade, and Helm smoke passed. In signed-in Chromium the live top action was **Manage usage sources**, which opened AI usage. On the deployed console with demo data, **Check services** ranked first and opened Health. Secondary tiles and the 390-pixel layout passed. The 7- and 30-day summary figures still matched the preview APIs. Shared Spark remained at revision 39.

The founder approved deployment of the action-first summary to shared Spark for review. Helm release `posterra` advanced from revision 39 to 40 using the same image verified in preview, tagged locally as `posterra-self-service:actions-spark`. The atomic upgrade and Helm smoke passed. Signed-in Chromium matched the 7- and 30-day metrics to the live APIs and verified that **Manage usage sources** opened AI usage. In demo mode on Spark, **Check services** ranked first, opened Health, and the secondary tiles fit at 390 pixels.

The visual My agents and Overview follow-up went to local `posterra-preview` revision 6. My agents displays recorded publication stages and live status on cards, with reviewer feedback and ownership settings on demand. Overview names the affected service when available, shows compact action counts, and groups supporting reports under a disclosure. Production image build, server-side dry run, atomic upgrade, and Helm smoke passed. Signed-in Chromium exercised the live Overview and expandable reports. Preview demo data exercised service navigation, publication and live cards, ownership disclosure, and the 390-pixel workspace layout. Shared Spark remained on revision 40.

The founder approved promotion of the visual My agents and Overview follow-up to shared Spark on December 15. Revision 41 uses the same image digest verified at local preview revision 6. Server-side dry run, atomic rollout, and Helm smoke passed, including an `agent-default` completion. Signed-in Chromium checked the live action-first Overview, report disclosure, My agents, and the Studio entry points. Demo mode on Spark verified named-service navigation, counted actions, publishing progress, live-agent cards, ownership disclosure, and the 390-pixel layout.

The full-width workspace follow-up went to local `posterra-preview` revision 7. The k3d image import helper reported success after failing to load its tarball. Importing the same image directly into the preview node's containerd runtime recovered the pending rollout. The atomic upgrade and Helm smoke passed. Signed-in Chromium measured My workspace at the full 1440- and 390-pixel viewport widths, with the Create an agent action visible and no horizontal overflow. Shared Spark stayed on revision 41.

The founder approved promoting the full-width workspace to shared Spark on December 15. Helm revision 42 uses the same image digest as local preview revision 7. The server-side dry run and atomic rollout passed. Signed-in Chromium confirmed that My workspace filled the 1440- and 390-pixel viewports, with Create an agent visible and no horizontal overflow. The Helm smoke test passed after the browser checks, including an `agent-default` model completion.
