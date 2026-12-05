# Decisions

One page. Each entry: the choice, why, and what it costs.

## 1. A shared Bazel cache for CI and agents, not a Nix cache or a Cargo cache

- **Choice:** one NativeLink cache shared by CI, pull requests and agent sessions, set up by a GitHub App.
- **Why not Nix:** a Nix binary cache is a different protocol. NativeLink serves only the Remote Execution API (`ServicesConfig`, `nativelink-config/src/cas_server.rs:624` @ v1.9.1), so it would mean new server code, not NativeLink as shipped.
- **Why not a Cargo or sccache cache:** sccache and the Actions cache are free and do not use NativeLink, so they lead nowhere for Trace Machina. The demo workspace is still Rust; Bazel caches its compile actions.
- **The disk-cache objection:** setup-bazel's disk cache is free and tied or won on small edits. We measured it: it never stores a `Cargo.lock` bump ([`config.js:155-159`](https://github.com/bazel-contrib/setup-bazel/blob/0.19.2/config.js#L155-L159)), so each branch and rerun rebuilds one, 67.7 s vs. 6.0 s with the shared cache ([bench/REPORT.md](../bench/REPORT.md)).
- **Cost:** the generated workflow now runs both caches. Small edits pay a few seconds of network lookups, and a warm rebuild restores the 222 MB disk archive that the shared cache alone avoided. Break-even is about 7% of jobs following a dependency change (3–8% when resampling trials).

## 2. Extend nativelink-action; never fork it

- **Choice:** the setup pull request uses `TraceMachina/nativelink-action`, pinned by SHA, plus one upstream patch so `cache_url` alone works ([patches/nativelink-action/PR.md](../patches/nativelink-action/PR.md)).
- **Why:** customers already find that action; a second action would split them. Trace Machina's attribution (`attribution_url`) keeps working.
- **Cost:** until the patch merges, the workflow passes placeholder `api_key`/`account`/`prefix` and explicit BES URLs, or Bazel exits 38 ([RECON Q1](RECON.md)). mTLS flags go in `~/.bazelrc` because the action has no client-certificate inputs.

## 3. Host on one Fly.io Machine in Ashburn

- **Choice:** the released v1.9.1 image, one `shared-cpu-1x` 1 GB Machine in `iad`, a 10 GB volume as the fast tier, R2 behind it ([deploy/](../deploy/README.md)).
- **Why:** one-command deploy, raw TCP so NativeLink terminates mTLS itself, health checks, about $25 a month. Ashburn is close to the eastern Azure regions where most hosted runners land ([RECON Q6](RECON.md)).
- **Cost:** runners also land in western and central regions: 46.5 ms median connect from `centralus`, shared-cache lookups 17.6–84.6 ms p50. No high availability. The App runs separately, so a cache restart never takes setup down.

## 4. Auth is mutual TLS inside the one container

- **Choice:** NativeLink's own listener with `client_ca_file`; one repository secret holds CA, client certificate and key. Port 443 for CI, 8443 for the Copilot agent, whose firewall intercepts TLS on 443.
- **Why:** NativeLink has no token auth ([RECON Q2](RECON.md)). mTLS keeps the deployment to one container with no proxy.
- **Cost:** agents connect on 8443 to a second listener that trusts only a separate readers CA and serves instance `pr` with a read-only action cache (`read_only` applies per instance name, `nativelink-config/src/cas_server.rs:122-125,2038-2052` @ v1.9.1). Tested live 2026-12-03: a reader cannot write, reads CI's results, and each certificate is refused on the other port. CI certificates on 443 can still write, including from same-repository pull requests. No early revocation. Claude Code on the web cannot connect: its gateway intercepts TLS ([docs/AGENTS.md](AGENTS.md)).

## 5. App permissions: contents, workflows and pull requests write; no secrets access

- **Choice:** `contents: write`, `workflows: write`, `pull_requests: write`, `metadata: read` ([app/app.yml](../app/app.yml)). The App opens pull requests only after a passing connection test.
- **Why no secrets:** a setup tool that can write secrets can also overwrite them. The pull request tells the installer which one secret to add. `workflows: write` is required to add files under `.github/workflows`.
- **Cost:** one manual step (adding the secret). The prototype's connection test runs on the App's server with a pasted key, used once and not stored; before any listing it moves into the customer's own Actions.

## 6. The receipt stays minimal; history and dashboards are paid

- **Choice:** one comment per pull request: hit rate (disk and shared), actions executed, and the measured wall-time difference against the repository's last cold build ([actions/receipt](../actions/receipt/src/receipt.mjs)). No estimates, no history.
- **Why:** it proves the value in the customer's own CI without telemetry. Receipt history, certificate renewal and health checks are the paid self-serve plan; dashboards, SSO and autoscaling stay Enterprise ([marketplace/PLANS.md](../marketplace/PLANS.md)).
- **Cost:** a free user sees one build at a time. The time row compares against a different commit, and says so.

## Also decided

- **The App does not deploy the container.** Deployment is one command (`make deploy`) into the customer's own cloud account; the App never holds infrastructure credentials and owns every step after it: connection test, setup PR, receipt. Cost: one step outside the App.
- **License:** FSL-1.1-Apache-2.0, the same as NativeLink; files under `patches/` keep their upstream licenses.
- **`--jobs=64`:** a fully cached build is bound by lookup round trips: 30.1 s at the default vs. 7.0 s at 64 (runs [46955224878](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46955224878), [46955822426](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46955822426)).
- **Fork pull requests** build without the shared cache and never run with `pull_request_target`.
- **Cache down means a local build, not a red build.** The generated settings add `--remote_local_fallback`, `--incompatible_remote_local_fallback_for_remote_cache` and `--bes_upload_mode=fully_async`. Tested on Bazel 9.3.3 with the cache unreachable: exit 0 instead of 34 (cache) or 38 (build-event upload); with the cache up, the same hits.
- **A stalled cache costs seconds, not minutes.** (2026-12-05) The generated settings add `--remote_timeout=15` and `--remote_retries=1`. Against a server that accepts connections and never replies (Bazel 9.3.3, 5-action build, local fallback on), Bazel's defaults of 60 s and five retries added 368 s; these settings added 31 s, and the build passed. Cost: a healthy cache call slower than 15 s now fails over to a local build. Calls on the reference deployment are far below that (a fully cached 779-action build takes 7.0 s).
