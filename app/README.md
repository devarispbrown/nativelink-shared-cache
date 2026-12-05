# NativeLink Self-Hosted Setup (GitHub App)

A GitHub App that connects repositories to a self-hosted NativeLink cache. Installing it does nothing to your repositories. Its setup page tests your cache, then opens one pull request per repository:

- `.github/workflows/nativelink-build.yml`: builds with the existing [`TraceMachina/nativelink-action`](https://github.com/TraceMachina/nativelink-action) (pinned by SHA, self-hosted mode) and posts a build receipt.
- `.github/workflows/copilot-setup-steps.yml`: points Copilot cloud agent sessions at the same cache.
- `.bazelrc`: a commented `--config=nativelink` section for developer machines and local agents.

The App writes no secrets. The pull request tells you the one secret to add. Rendering comes from [`../templates/`](../templates). Decisions: [`../docs/DECISIONS.md`](../docs/DECISIONS.md). Plans: [`../marketplace/PLANS.md`](../marketplace/PLANS.md).

## Run it locally (smee.io for webhooks)

```sh
cd app
npm install
export WEBHOOK_PROXY_URL=https://smee.io/<new channel>   # https://smee.io/new
npm run register      # open http://localhost:3000, click "Create the GitHub App"
npm start             # Probot on :3000, setup page at http://localhost:3000/setup
```

`npm run register` posts [`app.yml`](app.yml) through GitHub's manifest flow and writes the App's credentials to `app/.env` (mode 600, git-ignored). Then install the App from `https://github.com/apps/<slug>/installations/new`. GitHub sends you to the setup page.

## Setup page

1. **Test connection** calls REAPI `Capabilities/GetCapabilities` over mutual TLS with the bundle you paste, and explains a failure in plain words: DNS, refused or reset connection, timeout, rejected certificate, wrong CA, wrong hostname on the server certificate, or a non-gRPC answer. It runs from the App's server, so it only works for a cache reachable from the internet. The bundle is used for that one call and is not stored or logged.
2. **Open pull requests** appears after a passing test. It opens (or finds) the pull request in every repository the installation covers.

## Tests

```sh
npm test              # PR generation: file snapshots in test/__snapshots__, invariants
npm run typecheck
node --test ../actions/receipt/test   # receipt parser against real BEP fixtures
```

## Permissions

`contents: write`, `workflows: write`, `pull_requests: write`, `metadata: read`. No secrets access. Why each one: `docs/DECISIONS.md`.

## Acceptance results (2026-12-02)

Fresh test repository [`devarispbrown/nativelink-app-test`](https://github.com/devarispbrown/nativelink-app-test) (the demo workspace, no workflows), App running locally with smee.io webhooks, cache `nativelink-shared-cache-dpb.fly.dev`.

| Check | Result |
|---|---|
| Install → setup page → Test connection → PR | Test passed; [PR #1](https://github.com/devarispbrown/nativelink-app-test/pull/1) opened with 3 files (workflow, Copilot setup, `.bazelrc`). Commit created 05:33:35Z, PR 05:33:38Z: the App's part took about 3 s. |
| PR #1 before the secret existed | `nativelink-build` [run](https://github.com/devarispbrown/nativelink-app-test/actions/runs/46818003634) green without the cache: 779 actions ran locally. |
| Merge → workflow on `main` | [Run](https://github.com/devarispbrown/nativelink-app-test/actions/runs/46818066818) green: 779 of 779 remote cache hits, 80 s. The cache was already warm from `nativelink-demo-rust` (same action digests), so the first run in this repository hit. |
| Second run's receipt | [PR #2](https://github.com/devarispbrown/nativelink-app-test/pull/2) (`agent_edit.sh planner`): receipt comment shows **99.1% (772 of 779)**, 7 executed (the planner, control, sim chain), 1 min 14 s. |
| Fork PR | [PR #3](https://github.com/devarispbrown/nativelink-app-test/pull/3) from a fork: [run](https://github.com/devarispbrown/nativelink-app-test/actions/runs/46818398301) green; mTLS, nativelink-action, baseline and receipt steps skipped; 779 actions local, no remote runner; no comment. |
| Bad credentials | Test connection against the live cache: certificate from another CA → "The cache rejected the client certificate (unknown CA or bad certificate)…"; unserved port → "closed the connection before TLS finished…"; unknown host → "The name … does not resolve." |

Time row: fixed after the first acceptance pass, then changed on 2026-12-02 from an estimated CPU saving to a measured wall-time difference against the cold build (see `docs/DECISIONS.md`). The CPU figures below are from the earlier version. The cold baseline is now a workflow artifact, recorded by any run without remote hits, including the setup PR's run before the secret exists. Verified on [PR #4](https://github.com/devarispbrown/nativelink-app-test/pull/4): the run without the secret recorded 2.32 CPU-s per action over 779 actions ([run](https://github.com/devarispbrown/nativelink-app-test/actions/runs/46820134202)); the next run with the secret hit 779 of 779 and the receipt showed about 30.1 CPU-min saved, labeled as an estimate ([run](https://github.com/devarispbrown/nativelink-app-test/actions/runs/46821415150)).

## Container image

```sh
docker build -f app/Dockerfile -t nativelink-setup .     # from the repository root
```

Checked 2026-12-02: the image (311 MB) starts, `/ping` returns `PONG`, `/setup` serves the page, and rendering reads templates from `/srv/templates`. `app/fly.toml` describes a Fly deployment next to the cache; the prototype is not deployed.
