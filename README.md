# nativelink-shared-cache

A GitHub App that connects a Bazel repository's CI and its AI coding-agent sessions to one self-hosted [NativeLink](https://github.com/TraceMachina/nativelink) cache, through one pull request.

After a dependency bump, the next branch with the same bump ran its build step in **6.0 s with the shared cache vs. 67.7 s with Bazel's disk cache alone**, rebuilding 0 actions instead of 38 (median of 3 trials, [bench/REPORT.md](bench/REPORT.md), [results page](https://nativelink-cache-bench.devaris.workers.dev)). On small edits to a repository's own code, the disk cache alone was as fast or faster. The report says where and by how much.

Status: prototype, not production-ready ([Limitations](#limitations)).

Built by DeVaris Brown with Claude Code. [docs/AGENTS.md](docs/AGENTS.md) covers which agent environments, Claude Code included, can use the cache.


## Quickstart

You need a Fly.io account, a Cloudflare R2 bucket and an access key for it, Node 22 or later, and `docker`, `openssl`, `jq`, `make`, `fly` and `gh`. The repository you connect must build with Bazel.

1. **Deploy the cache.** In [`deploy/fly.toml`](deploy/fly.toml), set `app` to a new name and `NL_S3_ENDPOINT` and `NL_S3_BUCKET` to your R2 bucket. Put the bucket's keys in `~/.config/nativelink-recon/r2.env` as `NL_S3_ACCESS_KEY_ID=…` and `NL_S3_SECRET_ACCESS_KEY=…`. Then:
   ```sh
   cd deploy
   fly auth login
   make fly-init deploy        # one Machine in iad, a 10 GB volume, an IPv4, server certificates
   make client bundle          # writes .certs/fly/clients/ci/bundle.pem
   ```
2. **Run the App.** From `app/`:
   ```sh
   npm install
   export WEBHOOK_PROXY_URL=https://smee.io/<new channel>   # create one at https://smee.io/new
   npm run register      # open http://localhost:3000 and click "Create the GitHub App"
   npm start
   ```
   Install the App on your repository from the link `npm run register` prints. GitHub sends you to the setup page.
3. **Test and open the pull request.** On the setup page, enter `<app>.fly.dev`, paste `bundle.pem`, click **Test connection**, then **Open pull requests**.
4. **Add the secret and merge.**
   ```sh
   make -C deploy bundle-secret TARGET_REPO=<owner>/<repo>
   ```
   Merge the setup pull request. The `nativelink-build` workflow on the default branch fills the cache.
5. **Open any pull request.** Its build gets cache hits, and a comment shows the hit rate, actions executed, and the measured time against the cold build. Example: [PR #2](https://github.com/devarispbrown/nativelink-app-test/pull/2), 99.1% (772 of 779).

More detail: [app/README.md](app/README.md) (the App), [deploy/README.md](deploy/README.md) (the cache), [docs/AGENTS.md](docs/AGENTS.md) (agent sessions).

## What is in this repository

| Path | What it is |
|---|---|
| [`app/`](app/) | The GitHub App: setup page, connection test, setup pull request |
| [`templates/`](templates/) | Files the setup pull request adds: workflow, Copilot agent setup, `.bazelrc` section |
| [`actions/receipt/`](actions/receipt/) | The pull request receipt, read from Bazel's build events |
| [`deploy/`](deploy/) | One NativeLink v1.9.1 container with mTLS, a filesystem tier and R2 |
| [`bench/`](bench/) | Benchmark scripts, raw results and the generated report |
| [`patches/`](patches/) | Upstream changes this needs: [nativelink-action self-hosted mode](patches/nativelink-action/PR.md) |
| [`docs/`](docs/) | [DECISIONS](docs/DECISIONS.md), [TECHNICAL](docs/TECHNICAL.md), [PRIORITIZATION](docs/PRIORITIZATION.md), [RECON](docs/RECON.md) |
| [`marketplace/`](marketplace/PLANS.md) | Free and paid plan design (no billing code) |

## Security

- **Who can connect.** NativeLink terminates mutual TLS itself. A client without a certificate signed by the cache's CA is refused at the handshake ([deploy/README.md](deploy/README.md#deployed-results-2026-12-01): `tlsv13 alert certificate required`). NativeLink has no token auth ([RECON Q2](docs/RECON.md)).
- **Fork pull requests.** GitHub does not give secrets to workflows from forks, so those builds skip the shared cache, upload nothing to it, and still pass. They still restore the disk cache saved from the default branch. The workflow never uses `pull_request_target` ([templates/nativelink-build.yml](templates/nativelink-build.yml)).
- **Credentials.** The App has no access to secrets and writes none. You add one repository secret, `NATIVELINK_CLIENT_BUNDLE`. The connection test uses the pasted bundle for one call and does not store or log it ([app/README.md](app/README.md#setup-page)).
- **Rotation.** Client certificates last 30 days, server certificates 90, the CA 365. Rotate with `make client` and a new secret; restart long-running Bazel servers after rotating ([deploy/README.md](deploy/README.md#rotation)).
- **Agents cannot write the action cache.** Agent sessions connect on port 8443 to a listener that trusts only a separate readers CA (`make -C deploy reader CLIENT=<name>`) and serves instance `pr` with a read-only action cache. They read CI's results; they cannot write results the default branch would trust. A reader certificate is refused on 443 and a CI certificate on 8443 (tested on the deployed cache, 2026-12-03).
- **Not handled: pull requests from the same repository still write.** They use the CI certificate. Moving them to the reader listener needs the writer certificate scoped to the default branch, for example with a GitHub environment secret ([docs/TECHNICAL.md](docs/TECHNICAL.md#5-security-model)).
- **Not handled: early revocation.** NativeLink reads a revocation list at startup; this deployment does not use one and relies on short certificate lifetimes.
- **Not handled: the CA key.** It lives on the operator's machine in `deploy/.certs/` (git-ignored).

## Limitations

Not production-ready because:

- One Machine, one volume, one region. If it is down, builds fall back to local execution and still pass (generated settings, tested with the cache unreachable on Bazel 9.3.3). Hosted runners in regions far from Ashburn see higher latency.
- The bucket grows without bound. NativeLink's object store never deletes, and there is no lifecycle rule or backup.
- Fast-tier eviction limits are sized to the volume, not to a measured workload.
- One CA and one namespace for every client; no per-team isolation.
- No metrics or alerting beyond Fly's health check.
- The App runs on a laptop with smee.io for webhooks and has no Marketplace listing.
- The connection test runs on the App's server with a pasted private key. Before any listing it should run in the customer's own Actions.
- Measured on one 779-action Rust workspace with scripted edits ([bench/REPORT.md](bench/REPORT.md)).

What it would take: two Machines behind a load balancer with a shared bucket, a bucket lifecycle rule, pull requests on the read-only listener, a revocation list, per-team CAs, Prometheus metrics, the App hosted with a real webhook URL, and a benchmark on a larger customer workspace.

## Roadmap

1. **Pull requests on the read-only listener** (agents already are), then revocation. Closes the remaining poisoning gap above.
2. **Cache plan, $250 a month,** for the person who owns the build at a team that self-hosts. Phase 1 is the production licence for one cache deployment at a published price; remote execution in production and multi-site teams move to Fleet, priced per vCPU and available self-hosted or managed; then certificate renewal, health checks, config updates and receipt history, run in the customer's own Actions. Design: [marketplace/PLANS.md](marketplace/PLANS.md).
3. **Enterprise upgrade path.** Teams that need dashboards, SSO or autoscaling move to NativeLink Enterprise. The free and paid plans do not rebuild those features.
4. **GitLab**, if demand shows up after GitHub.
5. **Remote execution**, which needs a worker image with the customer's toolchain. Out of scope for the single-container prototype.

## License

[FSL-1.1-Apache-2.0](LICENSE), the same license as NativeLink. Each version becomes Apache-2.0 two years after release. Files under `patches/` keep their upstream licenses.
