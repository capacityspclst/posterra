# Cutting a Posterra release

Posterra's release history lives in one file, [`CHANGELOG.md`](../../CHANGELOG.md) at the repository root. The docs link to it, and the Posterra Admin Console shows it on the **Releases** page (`GET /api/releases`), so admins can see what changed in the version they run.

## As you go

Every pull request that changes what people see or do adds a line under `## Unreleased`, in the section that fits:

| Section | For |
|---|---|
| Added | New features, pages, components, connectors |
| Changed | Changes to existing behaviour, settings or APIs |
| Fixed | Bug fixes |
| Removed | Things that are gone |
| Security | Fixes for vulnerabilities |
| Upgrade notes | Anything an admin must do when upgrading |

Write the line for an admin, not a developer: what they can now do, and where. End it with the pull request number, such as `(#12)`; the console links it.

## Cutting the release

1. **Pick the version.** Below 1.0: a new minor (0.4.0) for features or anything that needs an upgrade step, a patch (0.3.1) for fixes only.
2. **Rename the section.** Turn `## Unreleased` into `## 0.4.0 - YYYY-MM-DD · Short title`, add a one or two sentence summary under it, and start a new empty `## Unreleased` above.
3. **Bump the version everywhere** to the same number:
   - `platform-api/posterra_platform/__init__.py` (`__version__`)
   - `platform-api/pyproject.toml`
   - `portal/package.json` and `portal/package-lock.json` (`npm version 0.4.0 --no-git-tag-version` in `portal/`)
   - `deploy/helm/posterra/Chart.yaml` (`version` and `appVersion`)
   - `deploy/helm/posterra/values.yaml` (`platform.image.tag`)
   - the example in `platform-api/Dockerfile`

   `platform-api/tests/test_releases.py` fails in CI if any of these differ from the newest release in the changelog, or if the changelog is out of order.
4. **Merge** the release pull request.
5. **Get founder approval.** Review Linux CI and the read-only release preview, confirm the authorized tag publisher and resolve release-blocking security findings. Tag the approved commit from `main`:

   ```bash
   git tag -a v0.4.0 -m "Posterra 0.4.0"
   git push origin v0.4.0
   ```

6. **Check the publish.** The tag starts the **release** workflow (`.github/workflows/release.yml`). It checks that the tagged commit is in main and that the tag matches the chart version, then publishes:

   - the image `ghcr.io/capacityspclst/posterra/platform-api:<version>` for amd64 and arm64, with an SBOM and build provenance, signed with Sigstore;
   - the chart `oci://ghcr.io/capacityspclst/posterra/charts/posterra`, also signed;
   - the GitHub release, titled **Posterra <version> · <title>** from the changelog heading, with that version's section as its notes (`scripts/release_notes.py`) and an install line. It is marked **Latest**. Attached to it:
     - the chart (`posterra-<version>.tgz`);
     - the source archive (`posterra-<version>.tar.gz`), with its Sigstore signature (`.sigstore.json`);
     - `get-posterra.sh`, the one-command install, stamped with this version;
     - `SHA256SUMS`.

   `get-posterra.sh` accepts the archive only when it's signed by this workflow for this tag. If a GitHub release for the tag already existed (made by hand), the workflow attaches the files to it and leaves its title and notes alone.

   The first time, open the two packages under the repository's **Packages** and check that their visibility is **Public**, so customers can pull them without signing in.

7. **Check that it installs.** When the release workflow succeeds, the **install test** workflow (`.github/workflows/install-test.yml`) installs the tag on a fresh Linux VM: k3s, then the release's `get-posterra.sh`, which checks and unpacks the signed archive and runs its installer with the published image. Then come the installer's service checks, a sign-in as `posterra-admin` that checks the console runs this version, and the measured size of the install in the run's summary. Its two jobs also cover the two ways in that a runner can test: internal only (Essentials) and your own certificate (every add-on). **Don't announce a release, or update the website or the public demo, until it passes.** To run it again: **Actions → install test → Run workflow** with the tag. Without a tag, it rehearses with the branch's installer and an image built in the run; pull requests that change the installer run that rehearsal too.

   To rehearse the multi-architecture build and Helm packaging, use **Actions → release preview → Run workflow** from the candidate branch. The preview uses a read-only token and has no package publishing or signing grant. The API image syncs runtime dependencies from the checked-in Python lockfile.

## Checking it

`make up` builds the Platform API image with the new tag. In the console, the sidebar shows **Posterra 0.4.0**, and the Releases page marks 0.4.0 as **Running**.

## Releasing Posterra Code

Posterra Code, the VS Code extension in `clients/vscode`, has its own version and its own releases, separate from the platform's.

1. **Bump the version** in `clients/vscode/package.json` and `package-lock.json` (`npm version 0.5.0 --no-git-tag-version` in `clients/vscode/`) and in `POSTERRA_CODE_VERSION` in `portal/src/pages/CodingTools.tsx`, whose download link developers follow (`test_releases.py` checks the two match), with a line in `CHANGELOG.md`, and merge. Push the tag soon after the merge: until then the console links a release that doesn't exist yet.
2. **Get founder approval,** then tag the approved commit from `main`:

   ```bash
   git tag -a posterra-code-v0.5.0 -m "Posterra Code 0.5.0"
   git push origin posterra-code-v0.5.0
   ```

3. **Check the publish.** The tag starts the **release Posterra Code** workflow (`.github/workflows/release-vscode.yml`). It checks that the tagged commit is in main and that the tag matches `package.json`, runs the type check, unit tests and skill validation, builds the VSIX, records build provenance, and creates a GitHub release named **Posterra Code 0.5.0** with `posterra-code-0.5.0.vsix` and its `.sha256`. The release is never marked **Latest**, so the platform release stays the repository's latest.

The download address is fixed for each version, and The Bayes Group's site links to it:

```
https://github.com/capacityspclst/posterra/releases/download/posterra-code-v<version>/posterra-code-<version>.vsix
```

To check a download: `sha256sum -c posterra-code-<version>.vsix.sha256`, or `gh attestation verify posterra-code-<version>.vsix -R capacityspclst/posterra`.
