# deploy: one NativeLink container as a shared build cache

This directory runs one NativeLink container as a remote cache (no remote execution) that CI runners and coding-agent sessions share. It uses the released `ghcr.io/tracemachina/nativelink:v1.9.1` image, pinned by digest. Two files are added on top (see [`Dockerfile`](Dockerfile)): a CA bundle and the config.

- **Storage:** a filesystem fast tier on a volume, backed by an S3-compatible bucket (Cloudflare R2 when deployed, MinIO locally). Config: [`config/cache.json5`](config/cache.json5). Every key links to the v1.9.1 source line it comes from.
- **Auth:** mutual TLS. A client without a certificate signed by the cache's CA is rejected at the TLS handshake. NativeLink has no token auth (see [`../docs/RECON.md`](../docs/RECON.md) Q2).
- **Host:** one Fly.io Machine in `iad` (Ashburn) with one volume. [`fly.toml`](fly.toml).

Status: prototype. Not production-ready (see the last section).

## The three commands

Requires Docker with Compose, `bazelisk`, `openssl`, `jq`, `curl`, `make`.

```sh
make up      # build the image, issue local certs, start NativeLink + MinIO
make smoke   # two-pass Bazel build over mTLS; prints remote cache hit counts
make deploy  # push secrets and deploy to Fly.io (after the one-time setup below)
```

`make smoke` passes when the second pass gets remote cache hits on at least 90% of cacheable actions. Measured on 2026-12-01 from a clean state (volumes, certs, and env removed):

```
pass 1: 0/7 cacheable actions were remote cache hits (182 actions total)
pass 2: 7/7 cacheable actions were remote cache hits (182 actions total)
PASS: pass 2 hit rate 100%
```

Other targets: `make reject` (shows that a request without a certificate is refused), `make restart-test` (restarts the container, then runs the smoke test), `make logs`, `make down`.

### Deployed results (2026-12-01)

App `nativelink-shared-cache-dpb`, one Machine in `iad`, dedicated IPv4, R2 bucket `nativelink-recon`.

| Check | Result |
|---|---|
| Health check (`/status` on 8080) | `1 total, 1 passing` in `fly status` |
| From a GitHub-hosted runner ([run 46759217039](https://github.com/devarispbrown/nativelink-shared-cache/actions/runs/46759217039), runner in Azure `centralus`) | pass 1: 0/7 remote cache hits; pass 2: 7/7 (100%) |
| Request without a client certificate, same runner | Rejected: `tlsv13 alert certificate required` (curl exit 56). Control request with a certificate completed TLS. |
| TCP connect time, same runner, 10 samples | 25.1 to 50.8 ms, median 46.5 ms. Above the 20 ms target; `centralus` is not an east region (RECON Q6). |
| `fly machine restart`, then the smoke test from a laptop | pass 1: 7/7 hits; the fast tier on the volume survived the restart. |

### One-time Fly.io setup

```sh
fly auth login
make fly-init                    # app, 10 GB volume, dedicated IPv4
make deploy                      # issues server certs, stages secrets, deploys
make client CLIENT=ci            # client certificate for CI
make gh-secrets CLIENT=ci        # store it as GitHub repo secrets for deploy-smoke.yml
make smoke-remote CLIENT=ci      # same smoke test against the deployed cache
```

The bucket keys are read from `~/.config/nativelink-recon/r2.env` (`NL_S3_ACCESS_KEY_ID`, `NL_S3_SECRET_ACCESS_KEY`). Override it with `R2_ENV=...`. Secrets are piped to `fly secrets import` and `gh secret set` and are never printed.

## Which clients can use it

The cache listens on two public ports with the same mTLS listener. Tested 2026-12-01 (docs/RECON.md, "Q5 live test"):

| Client | Port | Status |
|---|---|---|
| GitHub-hosted Actions runners | 443 | Works (deploy-smoke workflow, 7/7 hits) |
| GitHub Copilot cloud agent | **8443** | Works from the agent shell (7/7 hits). Since 2026-12-03, 8443 is a separate read-only listener: it trusts only the readers CA (`make reader CLIENT=<name>`) and serves instance `pr` with a read-only action cache. Add the cache host to the repository's Copilot firewall allowlist. Port 443 does not work: the firewall intercepts TLS there. |
| Local machines, including local agent sessions | 443 | Works. Behind an HTTP CONNECT proxy, use `scripts/agent-probe/relay.py` from nativelink-demo-rust, because Bazel's `--remote_proxy` takes only a Unix socket. |
| Claude Code on the web | — | Not supported. Its egress gateway terminates TLS on 443 and resets other ports, so a client certificate cannot reach the cache. Same result with network set to Limited and to Full. |
| Codex cloud | — | Untested. Secrets are removed before the agent phase, so credentials would have to be environment variables. |

## How a client gets credentials

1. An operator issues a certificate: `make client CLIENT=<name>`. This writes `ca.crt`, `client.crt`, and `client.key` to `deploy/.certs/fly/clients/<name>/` (git-ignored). Client certificates are valid for 30 days.
2. The operator hands those three files to the client through a secret store. For GitHub Actions, `make gh-secrets CLIENT=<name>` stores them as `NL_CA_CRT`, `NL_CLIENT_CRT`, `NL_CLIENT_KEY`.
3. The client points Bazel at the cache:

```
build --remote_cache=grpcs://<app>.fly.dev:443   # :8443 from Copilot cloud agent
build --tls_certificate=/path/ca.crt
build --tls_client_certificate=/path/client.crt
build --tls_client_key=/path/client.key
```

Fork pull requests do not receive repository secrets. A build that points at the cache without a certificate fails rather than building locally (RECON Q2), so workflows must skip the cache configuration when the secrets are empty.

## Rotation

| What | Lifetime | How to rotate |
|---|---|---|
| Client certificate | 30 days (`CLIENT_DAYS`) | Issue a new one with `make client CLIENT=<name>` and replace the client's secrets. **Restart long-lived Bazel servers (`bazel shutdown`)**: a running Bazel server keeps the TLS context from the old files, and its BES uploads fail after the files change (observed 2026-12-01, Bazel 9.3.3). The old certificate stays valid until it expires. |
| Server certificate | 90 days (`SERVER_DAYS`) | Delete `deploy/.certs/fly/server.crt`, then `make deploy`. Clients are unaffected because they trust the CA, not the server certificate. |
| CA | 365 days (`CA_DAYS`) | Delete `deploy/.certs/fly/`, then `make deploy` and reissue every client certificate. Clients fail until they get new files. Trusting old and new CAs at once during a changeover is untested. |
| Revoking one client early | not wired | NativeLink supports a revocation list (`client_crl_file`, `nativelink-config/src/cas_server.rs:720-724` @ v1.9.1), read once at startup (`src/lib.rs:733-740`). Adding one requires a CRL and a restart. This prototype relies on short certificate lifetimes instead. |

## Cost estimate (per month)

Prices from [fly.io/docs/about/pricing](https://fly.io/docs/about/pricing/) and [developers.cloudflare.com/r2/pricing](https://developers.cloudflare.com/r2/pricing/), read 2026-12-01.

Assumptions: running 24/7; 50 GB stored in R2; 3 million writes (Class A) and 20 million reads (Class B) to R2 per month; 100 GB downloaded by clients. Fast-tier hits do not touch R2. Free allowances are applied for R2 only; Fly's $5 monthly usage credit (for accounts with a card) is not subtracted.

| Item | Unit price | Quantity | Monthly |
|---|---|---|---|
| Fly Machine `shared-cpu-1x`, 1 GB | $6.70/month | 1 | $6.70 |
| Fly volume | $0.15/GB-month | 10 GB | $1.50 |
| Fly dedicated IPv4 (required for raw TCP) | $2/month | 1 | $2.00 |
| Fly outbound data, North America | $0.02/GB | 100 GB | $2.00 |
| R2 storage | $0.015/GB-month, first 10 GB free | 40 GB billed | $0.60 |
| R2 Class A (`PutObject`, `ListObjects`) | $4.50/million, first 1 million free | 2 million billed | $9.00 |
| R2 Class B (`GetObject`, `HeadObject`) | $0.36/million, first 10 million free | 10 million billed | $3.60 |
| R2 egress | free | | $0.00 |
| **Total** | | | **about $25** |

The R2 operation counts are guesses, not measurements. They are the least certain line, and they scale with build volume.

## Not production-ready because

- **No high availability.** One Machine. When it or its host is down, every client builds without the cache (or fails, if its workflow does not skip the cache).
- **The volume is tied to one host.** Fly volumes are "tied to that hardware" ([docs](https://fly.io/docs/volumes/overview/)). Losing the host loses the fast tier. R2 holds the durable copy.
- **No bucket backups or lifecycle.** NativeLink's object store backend "will never delete files" (`nativelink-config/src/stores.rs:88-90` @ v1.9.1). The bucket grows without bound unless a lifecycle rule is added. The bucket has no versioning or backup. The Fly volume was created with scheduled snapshots on and 5 retained (`fly volumes create` output); restoring from one has not been tested.
- **Eviction is not tuned.** The fast-tier limits (`7gb` CAS, `1gb` AC) are sized to the 10 GB volume, not measured against a real workload.
- **No multi-tenant isolation.** One namespace. Any client with a CI certificate can read every entry and write action results; a leaked CI certificate can poison the action cache until it expires. Reader certificates (port 8443) cannot write action results.
- **No early revocation.** See the Rotation table.
- **Manual CA.** The CA key lives on an operator's machine in `deploy/.certs/`.
- **Build events are not kept.** The Build Event Protocol store is in memory and is lost on restart.
- **No metrics or alerting** beyond Fly's health check on `/status`.
- **Open-file limit is low.** On Fly, NativeLink logs `The new open file limit (10240) is below the recommended value of 24576. Consider raising max_open_files.` Not tuned.
- **Single region.** Hosted runners in regions far from Ashburn see higher latency (RECON Q6).
