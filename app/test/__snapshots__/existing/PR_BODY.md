This pull request connects `acme/robot` to a self-hosted NativeLink cache at `cache.example.com`, so CI builds and coding-agent sessions reuse each other's Bazel results.

## Before you merge: add one secret

The cache uses mutual TLS. Add the client bundle you were given as a repository secret:

1. Open [Settings → Secrets and variables → Actions](https://github.com/acme/robot/settings/secrets/actions).
2. Create `NATIVELINK_CLIENT_BUNDLE`. The value is one PEM file containing, in order, the cache CA certificate, this repository's client certificate, and its private key.
3. If Dependabot opens pull requests here, add the same secret under **Dependabot** secrets too (`gh secret set NATIVELINK_CLIENT_BUNDLE --app dependabot < bundle.pem`). Workflows that Dependabot triggers receive only Dependabot secrets ([GitHub docs](https://docs.github.com/en/code-security/dependabot/troubleshooting-dependabot/troubleshooting-dependabot-on-github-actions#accessing-secrets)), so without it, dependency-bump PRs build without the shared cache. Renovate pull requests use the Actions secret.

This app did not write any secret. The credentials you pasted to test the connection were used once and not stored.

## Copilot cloud agent

`.github/workflows/copilot-setup-steps.yml` already exists, so it was left alone. To use the cache from Copilot sessions, add the step from the [template](https://github.com/devarispbrown/nativelink-shared-cache/blob/main/templates/copilot-setup-steps.yml).

## What changes

- `.github/workflows/nativelink-build.yml`: builds with `bazel test //...` against the cache and posts the build receipt.
- `.bazelrc`: adds `--config=nativelink` for developer machines and local agent sessions. Every line is commented.
- .github/workflows/copilot-setup-steps.yml already exists and was not changed.

## Why

- CI and agent sessions share one cache, so an action built once is not rebuilt elsewhere.
- The workflow uses the existing [`TraceMachina/nativelink-action`](https://github.com/TraceMachina/nativelink-action), pinned by commit, in self-hosted mode.
- Pull requests from forks do not receive repository secrets. Their builds skip the shared cache, still pass, and upload nothing to it. They still restore the disk cache saved from `main`.

## How to verify

1. Add the secret, then merge.
2. The `nativelink-build` workflow runs on `main`. The first run fills the cache.
3. On the next pull request, the workflow posts one comment with the cache hit rate and is updated on every push.

## How to roll back

Revert this pull request and delete the `NATIVELINK_CLIENT_BUNDLE` secret. Nothing else was changed in the repository or its settings.

---
Opened by NativeLink Self-Hosted Setup. Agent setup notes: https://github.com/devarispbrown/nativelink-shared-cache/blob/main/docs/AGENTS.md
