# Validation notes: NativeLink v1.9.1 for a self-hosted CI cache

Date: 2026-12-01. Every result below comes from source at a pinned commit, a command run on this date, or an official doc URL. Items marked UNVERIFIED were not proven.

## Pinned sources

| Source | Ref |
|---|---|
| TraceMachina/nativelink | tag `v1.9.1` = `e2581651` (config, image). `upstream/main` = `e0b99223` (licenses, CONTRIBUTING) |
| TraceMachina/nativelink-action | `e51b024` (upstream main, 2026-10-23) |
| Local test rig | macOS arm64, Docker 29.6.2 (linux/aarch64), Bazelisk 1.31.0 |

Test configs: [`recon/fs-cache.json5`](recon/fs-cache.json5), [`recon/s3-fs-cache.json5`](recon/s3-fs-cache.json5), [`recon/fs-cache-mtls.json5`](recon/fs-cache-mtls.json5). Test workspace: one `rust_library`, one `rust_binary`, one `rust_test` (7 cacheable spawns).

## Verdicts

| # | Question | Verdict |
|---|---|---|
| 1 | nativelink-action self-hosted mode | **ADJUST**: works today with placeholder inputs and explicit BES URLs. Patch written. |
| 2 | Auth for a cache reachable from hosted runners | **GO**: mTLS, native, one container. Verified. |
| 3 | Store configs | **GO**: both validated (filesystem; S3 tier on MinIO and on Cloudflare R2), cache hit on second build. Two deployment gotchas. |
| 4 | Version pins | **GO** |
| 5 | Agent setup surface | **ADJUST**: live-tested. Copilot works on port 8443; both Copilot and Claude Code intercept TLS on 443; Claude Code cloud has no mTLS path; Codex untested. |
| 6 | Colocation | **ADJUST**: hosted runners span at least 4 Azure regions; < 20 ms is met for east-region runners only. |
| 7 | Marketplace paid plans | **GO** as the payment rail, with constraints. Trace Machina must be the publisher. |
| 8 | Bazel measurement surface | **GO**: BEP `BuildMetrics.actionSummary.runnerCount`. |
| 9 | Trace Machina's existing GitHub App | **(a) SEPARATE**, with one open question for Trace Machina. |

Stop conditions (Q1 or Q2 BLOCKED, Q9 OVERLAP): none hit.

---

## 1. nativelink-action self-hosted mode — ADJUST

### Source reading (e51b024)

- `api_key`, `account`, `prefix` are `required: true` in `action.yml` and read with `{ required: true }` (`src/main.ts:157-159`).
- `cache_url` overrides the Cloud CAS default (`src/main.ts:169-176`).
- An empty `bes_url` falls back to `grpcs://bes-${prefix}.build-faster.nativelink.net` (`src/main.ts:178-185`). An empty `bes_results_url` falls back to `https://app.nativelink.com/a/${account}/build` (`src/main.ts:187-194`). There is no way to turn BES off.
- The API key is always written twice: `--remote_header=x-nativelink-api-key=` and `--bes_header=x-nativelink-api-key=` (`src/main.ts:228,230`).
- An existing `.bazelrc` is kept and the action's lines are appended after it (`src/main.ts:217-225, 262-265`). The file is written with no trailing newline (`src/main.ts:265`). Anything appended to `.bazelrc` later with `echo >>` lands on the same line as `build --remote_timeout=600` (observed: `cat .bazelrc` output ran into the next line).
- **Headers:** only `x-nativelink-api-key`. No input for arbitrary `--remote_header`.
- **TLS:** `grpcs://` in `cache_url` gives server-side TLS with the system trust store. No inputs for `--tls_certificate`, `--tls_client_certificate`, or `--tls_client_key`. Buck2 hardcodes `tls: true` and `:443`, and strips only `grpcs://` (`src/main.ts:286-296`).

### Execution (action `dist/index.js` at e51b024, run with `INPUT_*` env vars; NativeLink v1.9.1 container; Bazel 9.3.3)

| Test | Result |
|---|---|
| Only `cache_url` | Fails: `::error::Input required and not supplied: api_key`, exit 1, no `.bazelrc` written. |
| Placeholders (`api_key/account/prefix=placeholder`) + explicit `cache_url`, `bes_url`, `bes_results_url` pointing at the container | Works. Run 1: `182 processes: 176 internal, 7 darwin-sandbox`. Run 2 after `bazel clean`: `182 processes: 7 remote cache hit, 176 internal`. Bazel exit 0. |
| Does OSS NativeLink ignore `x-nativelink-api-key`? | **Yes.** The placeholder header was sent on every call; no rejection, 7/7 hits. Source agrees: no server code reads it. The only match in `*.rs` at v1.9.1 is the client tool `src/bin/cas_speed_check.rs:90`. |
| Does `services.experimental_bep` accept the action's BES stream? | **Yes.** Server logged `nativelink_service::bep_server` `publish_lifecycle_event` for both invocations at INFO, `BuildFinished … CommandSucceeded`. No BES error in Bazel. Config: `experimental_bep: { store: "BEP_STORE" }` (`nativelink-config/src/cas_server.rs:577-582, 690-693` @ v1.9.1). |
| Placeholders with default `bes_url` (what breaks) | Build succeeds (`4 remote cache hit`, `Build completed successfully`) but Bazel prints `ERROR: The Build Event Protocol upload failed: All 4 retry attempts failed. UNAVAILABLE: bes-placeholder.build-faster.nativelink.net` and **exits 38**. CI goes red. It also prints `Streaming build results to: https://app.nativelink.com/a/placeholder/build/…`, a link to a page that does not exist. |

### Candidate upstream PR

[`patches/nativelink-action/nativelink-action-self-hosted-cache-url.patch`](../patches/nativelink-action/nativelink-action-self-hosted-cache-url.patch). Fork branch `feat/self-hosted-without-api-key`, pushed at commit `8699bda`; the upstream PR is not opened yet. Details in [`patches/nativelink-action/README.md`](../patches/nativelink-action/README.md).

- `api_key`, `account`, `prefix` are required only when `cache_url` is empty.
- Each `.bazelrc` line is written only when its value exists: no blank credential header, no BES unless `bes_url` is given or derivable from `prefix`, no results URL unless given or derivable from `account`.
- Buck2 omits `http_headers` without an API key.
- Cloud behavior unchanged, including a custom `cache_url` with Cloud inputs.
- **Tests:** 8 new cases. Suite 57/57 pass. 4 of the new cases fail against unpatched `src/main.ts`; 4 are regression guards. Lint: same 12 pre-existing `jest/expect-expect` warnings, none new.
- **Executed:** patched `dist/index.js` with only `INPUT_CACHE_URL` wrote two lines (`--remote_cache`, `--remote_timeout`). Bazel: `7 remote cache hit`, exit 0. With `INPUT_BES_URL` added: BES events reached the container, exit 0.
- **Out of scope for this PR (separate candidates):** trailing newline on `.bazelrc`; TLS client-cert inputs; Buck2 self-hosted addressing (`:443` and `tls: true` hardcoded).

Pre-existing test issue found: the `writesBazelRc` helper is called without `await` in the existing tests (`__tests__/main.test.ts:88-90` and similar), which is what the 12 `jest/expect-expect` lint warnings flag.

**Verdict ADJUST.** Self-hosted works today only with placeholders and explicit `bes_url` + `bes_results_url`. The patch removes that. Not BLOCKED.

## 2. Auth for a cache reachable from GitHub-hosted runners — GO (mTLS)

### What NativeLink v1.9.1 supports natively

| Mechanism | Evidence | Auth? |
|---|---|---|
| Server TLS | `HttpListener.tls: Option<TlsConfig>` (`nativelink-config/src/cas_server.rs:849-854`); `cert_file`, `key_file` (`:706-713`) | Encryption only |
| **mTLS** | `TlsConfig.client_ca_file` "if client authentication is required for this endpoint", `client_crl_file` for revocation (`cas_server.rs:715-724`) | **Yes** |
| `experimental_identity_header` | `IdentityHeaderSpec { header_name, required }` (`cas_server.rs:584-595, 873-877`). Used only to build the telemetry layer: `OtlpLayer::new(server_cfg.experimental_identity_header.required)` (`src/lib.rs:535-540`) | **No.** Presence check and telemetry. No secret is validated. |
| Token / API-key header | No server code reads `x-nativelink-api-key` (see Q1) | **No** |

### Execution (stock v1.9.1 image, `client_ca_file` set, test CA + server cert + client cert, P-256)

- No client cert (`--tls_certificate=ca.crt` only): **build fails**. Bazel: `Failed to query remote execution capabilities`, `Build did NOT complete successfully`. Server: `ERROR nativelink: Failed to accept tls stream, err: Custom { kind: InvalidData, error: NoCertificatesPresented }` (8 times).
- With `--tls_client_certificate` and `--tls_client_key`: `176 processes: 4 remote cache hit, 172 internal`.

A rejected cert fails the build. It does not degrade to a local build. Fork PRs (no secrets) must skip the cache step entirely, not run it with a missing cert.

### Options

| Option | Containers | Notes |
|---|---|---|
| **A. mTLS only (recommended)** | 1 | Native, verified. Client cert + key as a repo secret. Bazel supports it with built-in flags. Revocation through `client_crl_file`. Cost: cert issuance and rotation are ours to build; no per-user identity. |
| B. Reverse proxy that checks a bearer token (Envoy, Caddy) in front of NativeLink | 2, or 1 custom image running two processes | Token UX matches Cloud's `x-nativelink-api-key`. Adds a component, a custom image, and a gRPC-aware proxy config. |
| C. IP allowlist of GitHub-hosted runner ranges | 1 | Rejected. Ranges are shared by all GitHub customers, so it is not auth. |
| D. Overlay network (Tailscale, WireGuard) | 1 + an agent on every client | Rejected for hosted runners and cloud agents. |

**Recommendation: A.** The nativelink-action has no TLS client-cert inputs. Pass the flags through `bazel-contrib/setup-bazel`'s `bazelrc` input ("Extra contents to write to user .bazelrc", `action.yml` @ 0.19.2). That avoids the action's missing trailing newline. Combining the two was not executed.

## 3. Store config — GO

Both configs ran on the released image `ghcr.io/tracemachina/nativelink:v1.9.1@sha256:47bcb8ea4c248192539db5d045ca3eae69cc8ae5a953c44b221eae7a9d16d4ad`. Field names checked against `nativelink-config/src/{cas_server,stores}.rs` and `nativelink-config/examples/{filesystem_cas,s3_compatible_backend}.json5` at v1.9.1.

**(a) Filesystem on a mounted volume:** [`recon/fs-cache.json5`](recon/fs-cache.json5)

```
docker run -p 50051:50051 -v nl-fs-data:/data -v ./fs-cache.json5:/config.json5:ro <image> /config.json5
```

| Run | Bazel summary |
|---|---|
| 1 (cold) | `182 processes: 176 internal, 7 darwin-sandbox.` |
| 2 (after `bazel clean`) | `182 processes: 7 remote cache hit, 176 internal.` |

**(b) S3-compatible slow tier with a filesystem fast tier:** [`recon/s3-fs-cache.json5`](recon/s3-fs-cache.json5). Tested against MinIO `RELEASE.2025-09-07T16-13-09Z` (local, plain HTTP) and Cloudflare R2 (HTTPS). Same config file for both; only env vars differ.

MinIO (`NL_S3_ENDPOINT=http://minio:9000`, `NL_S3_REGION=us-east-1`, `NL_S3_INSECURE_ALLOW_HTTP=true`):

| Run | Bazel summary |
|---|---|
| 1 (cold) | `182 processes: 176 internal, 7 darwin-sandbox.` Bucket afterwards: 7 objects under `ac/`, 24 under `cas/`. |
| 2 | `182 processes: 7 remote cache hit, 176 internal.` |
| 3 (new container, empty fast-tier directory, same bucket) | `182 processes: 7 remote cache hit, 176 internal.` Hits served from the bucket. |

Server logged 0 WARN/ERROR lines over runs 1-3.

Cloudflare R2: bucket `nativelink-recon`, location hint ENAM (`wrangler r2 bucket create --location enam`). `NL_S3_ENDPOINT=https://<account_id>.r2.cloudflarestorage.com`, `NL_S3_REGION=auto`, `NL_S3_INSECURE_ALLOW_HTTP=false`, CA bundle mounted, keys from an R2 API token (Object Read & Write, this bucket only) passed with `docker run --env-file`. Client: macOS on a home connection, not a hosted runner.

| Run | Bazel summary | BEP `wallTimeInMs` |
|---|---|---|
| 1 (cold) | `182 processes: 176 internal, 7 darwin-sandbox.` Bucket afterwards (S3 `ListObjectsV2`): `KeyCount` 32, 7 under `ac/`, 25 under `cas/`. | 9104 |
| 2 (fast tier warm) | `182 processes: 7 remote cache hit, 176 internal.` | 1071 |
| 3 (new container, empty fast-tier directory, same bucket) | `182 processes: 7 remote cache hit, 176 internal.` Hits served from R2. | 9829 |

Server logged 0 WARN/ERROR lines over R2 runs 1-3. `wrangler r2 bucket info` reported `object_count: 0` right after run 2 while the S3 listing showed 32 objects; the wrangler count lags.

Run 3 was slower than the cold build (9829 ms vs 9104 ms): with an empty fast tier, every lookup and blob went to R2 from a home connection, and this test workload compiles in a few seconds. Hits from the bucket are correct but not fast on this path. The fast tier carries the speed (run 2). Measure bucket-only hits again from a hosted runner next to the container before quoting any number.

**Gotchas found (both apply to R2/S3, not only local tests):**

1. **The released image has no CA certificates.** The S3 store refuses to start: `Failed to load CA root certificates for the TLS client: unexpected error: No CA certificates were loaded from the system. Mount a CA bundle into the container and point SSL_CERT_FILE or SSL_CERT_DIR at it.` Fix used: `-v <ca-bundle>:/etc/ssl/certs/ca-certificates.crt:ro -e SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt`. Source: `nativelink-store/src/common_s3_utils.rs:76-85` @ v1.9.1.
2. **The S3 client is HTTPS-only by default.** A plain-HTTP endpoint fails with `Failed request in S3Store: client error (Connect)` and Bazel waits out its retries (one test run hung past 10 minutes at `--remote_timeout=600`). `insecure_allow_http: true` enables HTTP; it is for local testing only (`stores.rs:1537-1541`, `common_s3_utils.rs:60-63, 87-91`). R2 and S3 use HTTPS, so production configs leave it `false`.

Also: `instance_name: ""` in all services, because the action writes no `--remote_instance_name` (`src/main.ts:227-231` @ e51b024). The upstream examples use `"main"`.

A failure seen during testing: when MinIO's disk was full (`XMinioStorageFull`), the CAS upload path failed and Bazel logged `CANCELLED: Failed to call onReady` with 0 hits. The fix was storage, not config. A full slow tier costs every hit, not only the writes.

## 4. Version pins — GO

| Component | Pin | Evidence |
|---|---|---|
| NativeLink | `v1.9.1` (released 2026-12-01T07:02:25Z), tag commit `e2581651` | `gh release view -R TraceMachina/nativelink` |
| NativeLink image | `ghcr.io/tracemachina/nativelink:v1.9.1@sha256:47bcb8ea4c248192539db5d045ca3eae69cc8ae5a953c44b221eae7a9d16d4ad` (index). linux/amd64 `sha256:125c99b15cc36356393650234b21d757bee1c08c14d904a612ec3c59259f1043`, linux/arm64 `sha256:bfefc38cdbe81c52a4cd535a252c578339a26eaef2dd60a16447eef9d708f009` | `docker buildx imagetools inspect` |
| Bazel | `9.3.3` (2026-11-19) | `gh release view -R bazelbuild/bazel`; ran as `Build label: 9.3.3` |
| rules_rust | `0.75.0` (2026-10-26), on BCR | `gh release view -R bazelbuild/rules_rust`; BCR `modules/rules_rust/metadata.json`. Built and tested the workspace with Bazel 9.3.3. |
| bazel-contrib/setup-bazel | `0.19.2` = commit `f34d6a05eae3c24acab7fa54587492daeaeffdab` | `gh api repos/bazel-contrib/setup-bazel/git/tags/...` |
| setup-bazel disk-cache input | `disk-cache` (default `"false"`; a string value is used as the cache key) | `action.yml:24-27` and `README.md:110-114` @ 0.19.2 |

v1.9.1 was released the same day as this recon. Re-check for a patch release before deploying.

## 5. Agent setup surface — ADJUST

| Platform | Setup file / place | Secrets | Network | Source |
|---|---|---|---|---|
| GitHub Copilot cloud agent | `.github/workflows/copilot-setup-steps.yml`, job must be named `copilot-setup-steps`. Allowed keys: `steps`, `permissions`, `runs-on`, `services`, `snapshot`, `timeout-minutes` (max 59). Other settings "will be ignored". | **Agents** secrets and variables (Settings → Secrets and variables → Agents). Secrets in the `copilot` environment were "automatically migrated to the new repository-level **Agents** type". Exposed as env vars to setup steps and the agent. | Firewall on by default. It applies to the agent's Bash tool, "does not apply … to processes started in configured Copilot setup steps". Allowlist by domain or URL; can be disabled. "The firewall is not compatible with self-hosted runners." | [customize the agent environment](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/customize-the-agent-environment), [secrets and variables](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/configure-secrets-and-variables), [firewall](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-the-firewall) |
| Claude Code on the web | Setup script in the environment dialog at claude.ai/code. Runs as root on Ubuntu 24.04 before Claude Code launches; skipped when a cached environment exists. `SessionStart` hooks in the repo's `.claude/settings.json` run in cloud sessions too. | Env vars in `.env` format; "any command Claude runs can read" them. Network secrets are injected by Anthropic's proxy for listed hosts. | Levels None / Limited (default) / Full; custom hosts under **Allowed domains**. "Cloud sessions … run behind an HTTP/HTTPS network proxy." | [cloud environments](https://code.claude.com/docs/en/cloud-environments) |
| OpenAI Codex cloud | Setup script, plus optional maintenance script on cached-container resume; container cached up to 12 hours. | Env vars last the whole task. Secrets "are only available to setup scripts … removed before the agent phase starts." | "By default, Codex blocks internet access during the agent phase." Setup has internet. Allowlist presets; an optional mode restricts to `GET`, `HEAD`, `OPTIONS`. | [cloud environment](https://learn.chatgpt.com/docs/environments/cloud-environment), [internet access](https://learn.chatgpt.com/docs/cloud/internet-access) |

**What this means for one shared mTLS cache:**

- Every platform needs the cache host added to an allowlist.
- Codex: the client key cannot be a secret if Bazel runs in the agent phase. It must be an env var or a file written during setup. Whether a file written from a secret during setup persists into the agent phase is UNVERIFIED. The GET/HEAD/OPTIONS-only mode would block gRPC (gRPC uses POST; inference).
- Claude Code: all traffic passes an HTTP/HTTPS proxy. Whether gRPC over HTTP/2 reaches an arbitrary host, and whether the proxy passes mTLS through or terminates TLS, is **UNVERIFIED**. If it terminates TLS, mTLS cannot work from Claude Code cloud sessions.
- Copilot: setup steps are not firewalled, but a build the agent runs from its Bash tool is.

**Verdict ADJUST.** A live test against a public endpoint follows below. If gRPC or mTLS fails through a proxy, the fallback is local or self-hosted-runner agent sessions for the demo. Record that result before building the agent setup files.

### Q5 live test (2026-12-01)

Probe: [`nativelink-demo-rust/scripts/agent-probe/probe.sh`](https://github.com/devarispbrown/nativelink-demo-rust/tree/main/scripts/agent-probe). It tests one layer at a time: credentials, proxy variables, DNS, TCP, CONNECT through the proxy, the issuer of the server certificate (interception check), gRPC `Capabilities/GetCapabilities` over mTLS with curl, and a two-pass Bazel build. Target: the deployed cache `nativelink-shared-cache-dpb.fly.dev` (Fly, raw TCP passthrough on 443 and 8443). Each agent has its own client certificate (CN `copilot`, `claude`).

| Sandbox | Port | Result | Evidence |
|---|---|---|---|
| Local laptop, direct | 443 | PASS. Issuer = cache CA; `grpc-status=0`; Bazel 6/7 then 7/7 | probe output in this session |
| Local laptop, through an HTTP CONNECT proxy (Bazel via `relay.py` Unix socket) | 443 | PASS. TLS end to end; Bazel 7/7 and 7/7 | same |
| Plain GitHub Actions run of `copilot-setup-steps.yml` (push) | 443 | FAIL at credentials: Agents secrets are not given to ordinary Actions runs | [run 46767827996](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46767827996) |
| Copilot cloud agent, setup steps | 443 | PASS. 68.4 ms connect; issuer = cache CA; Bazel 1/7 then 7/7 | [run 46767957585](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46767957585) |
| Copilot cloud agent, agent shell, host not allowlisted | 443 | FAIL at DNS: `[Errno -5] No address associated with hostname` (firewall) | [PR #2](https://github.com/devarispbrown/nativelink-demo-rust/pull/2) |
| Copilot cloud agent, agent shell, host allowlisted | 443 | FAIL: **TLS intercepted**. 4.1 ms connect; issuer `O = mkcert development CA, CN = mkcert runner@…`; HTTP 502 | [PR #4](https://github.com/devarispbrown/nativelink-demo-rust/pull/4) |
| Copilot cloud agent, agent shell, host allowlisted | 8443 | **PASS.** 24.1 ms connect; issuer = cache CA; `grpc-status=0`; Bazel 7/7 and 7/7 | [PR #6](https://github.com/devarispbrown/nativelink-demo-rust/pull/6) |
| Claude Code on the web, network Limited + allowed domains | 443 | FAIL: **TLS intercepted**. 4.2 ms "direct" connect; issuer `O = Anthropic, CN = Egress Gateway SDS Issuing CA (production)`; `grpc-status=14` "upstream connect error … remote connection failure" | output pasted by the user |
| Claude Code on the web, same environment | 8443 | FAIL: direct TCP `Connection refused`; proxy answers `200 Connection Established` to CONNECT, then resets at TLS start (`errno=104`) | output pasted by the user. Same session as the 443 run; its checkout was at `03c39cf`, so the agent ran the `origin/main` copy of the probe (only change: `NL_CACHE_PORT`). |
| Claude Code on the web, network **Full** | 443 | FAIL: same as Limited. 5.2 ms connect; issuer `O = Anthropic, CN = Egress Gateway SDS Issuing CA (production)`; `grpc-status=14` | output pasted by the user (new session) |
| Claude Code on the web, network **Full** | 8443 | FAIL: same as Limited. Direct `Connection refused`; CONNECT `200`, then reset at TLS start (`errno=104`) | same |
| Codex cloud | — | Not tested (no Codex account). Doc findings above stand. | |

Findings:

- **Both cloud agent sandboxes intercept TLS on port 443**, including for allowlisted hosts. A client certificate cannot reach NativeLink through them, so mTLS on 443 fails.
- **Copilot works on a non-443 port.** Its interception applies to 443 only. Whether 8443 needs the allowlist entry was not tested (keep it).
- **Claude Code cloud has no working path for mTLS** at either network level tested (Limited with allowed domains, and Full): 443 is terminated by the gateway, other ports are reset.
- **Setup phases are different from agent phases.** Copilot's setup steps are not behind the firewall (documented, and confirmed: PASS on 443). Warming or checking the cache in setup works even where the agent shell cannot reach it.
- **Bazel cannot use an HTTP proxy for the remote cache** (`--remote_proxy` takes a Unix socket only). `relay.py` bridges that and keeps TLS end to end; it works only when the proxy does not intercept TLS.

**Verdict for Q5: ADJUST, with a design decision pending.** mTLS-only auth supports CI runners, Copilot (on 8443), and local agent sessions. It does not support Claude Code cloud sessions. See `docs/DECISIONS.md`.

## 6. Colocation — ADJUST

Measured from GitHub-hosted `ubuntu-latest` runners: workflow [`recon-latency.yml`](https://github.com/devarispbrown/nativelink-demo-rust/blob/main/.github/workflows/recon-latency.yml), run [46753017169](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46753017169), 6 parallel jobs. Each value is the median of 10 TCP connect times (`curl -w %{time_connect}`), in ms. Runner region from Azure IMDS.

| Target | s1 northcentralus | s2 eastus2 | s3 eastus | s4 eastus | s5 (IMDS no answer) | s6 southcentralus |
|---|---|---|---|---|---|---|
| AWS us-east-1 (S3 endpoint) | 23.3 | 9.6 | 5.2 | 4.9 | 60.2 | 44.3 |
| AWS us-east-2 | 21.4 | 38.7 | 25.2 | 22.7 | 53.4 | 45.4 |
| AWS us-west-2 | 65.4 | 112.3 | 86.8 | 83.4 | 2.7 | 61.2 |
| Hetzner Ashburn | 16.8 | 6.2 | 2.6 | 2.4 | 79.7 | 36.5 |
| Hetzner Hillsboro | 52.5 | 74.2 | 67.3 | 67.0 | 7.0 | 52.8 |
| Cloudflare R2 (anycast edge) | 3.4 | 7.0 | 3.3 | 2.6 | 7.6 | 15.6 |
| DigitalOcean nyc1 / sfo3 speedtest | fail | fail | fail | fail | fail | fail (probe invalid; host did not answer HTTPS) |

Findings:

- **Hosted runners are not in one region.** 6 jobs landed in at least 4 Azure regions (eastus, eastus2, northcentralus, southcentralus), plus one that IMDS did not identify. Its numbers (us-west-2 2.7 ms, Hillsboro 7.0 ms) point to a western region (inference).
- **Pick: the US-East / Ashburn (Northern Virginia) area** for the container host: Azure eastus, AWS us-east-1, or Hetzner Ashburn. It is under 10 ms for eastus and eastus2 runners (3 of 6 jobs), 17-23 ms for northcentralus, and 36-80 ms for southcentralus and the western runner.
- **< 20 ms target:** met for 3 of 6 jobs (4 of 6 with Hetzner Ashburn). Not achievable for all runners from one host.
- **Bucket:** R2's connect time is to Cloudflare's nearest edge, not to the bucket's storage region. Edge-to-storage latency was not measured. With the filesystem fast tier, the bucket is on the path only for fast-tier misses.
- Not measured: an Azure-hosted candidate VM (no host deployed for this test). Sample size is 6 jobs from one run.

## 7. GitHub Marketplace paid plans — GO (as the rail), with constraints

All from docs.github.com:

- **Plan types:** "free, flat rate, or per-unit." **Per-unit** = "a set fee on either a monthly or yearly basis for each user in an organization." ([pricing plans](https://docs.github.com/en/apps/github-marketplace/selling-your-app-on-github-marketplace/pricing-plans-for-github-marketplace-apps))
- **Free trials:** "a fixed length of 14 days", for flat-rate or per-unit plans. (same)
- **Publisher:** paid apps "must be owned by an organization that is a verified publisher". Verification checks 2FA for the org and a verified domain. ([requirements](https://docs.github.com/en/apps/github-marketplace/creating-apps-for-github-marketplace/requirements-for-listing-an-app), [publisher verification](https://docs.github.com/en/apps/github-marketplace/github-marketplace-overview/applying-for-publisher-verification-for-your-organization))
- **Install minimum:** "GitHub Apps should have a minimum of 100 installations." ("should", not "must".) (requirements)
- **Billing duties:** handle Marketplace purchase events for new purchases, upgrades, downgrades, cancellations, and free trials; support monthly and annual billing. (requirements) Financial onboarding is required for paid plans. ([about](https://docs.github.com/en/apps/github-marketplace/github-marketplace-overview/about-github-marketplace-for-apps))
- **Fee:** GitHub remits 95%, keeps 5%. ([developer agreement](https://docs.github.com/en/site-policy/github-terms/github-marketplace-developer-agreement)) Payout after reaching US$500 in a month, at the end of the following month. ([receiving payment](https://docs.github.com/en/apps/github-marketplace/selling-your-app-on-github-marketplace/receiving-payment-for-app-purchases))
- **Review:** "an onboarding expert will contact you." Review duration: UNVERIFIED (not stated). ([draft listing](https://docs.github.com/en/marketplace/listing-on-github-marketplace/creating-a-draft-github-marketplace-listing))

Implications:

- The listing and the paid plan must belong to Trace Machina's verified org, not to this prototype's account.
- Per-unit pricing is per user (seat), not per GB or per build. Usage-based pricing does not fit the Marketplace rail; flat-rate tiers or per-seat do.
- "Free to install" with a paid plan later fits: a listing can start free and add paid plans.

## 8. Bazel measurement surface (Bazel 9.3.3) — GO

| Source | What it gave on this workspace | Assessment |
|---|---|---|
| **BEP `BuildMetrics`** (`--build_event_json_file`) | `actionSummary.runnerCount`: `{"name":"remote cache hit","count":7,"execKind":"Remote"}` (run 2). With `--disk_cache`: `{"name":"disk cache hit","count":7}`. `timingMetrics.wallTimeInMs`. | One event per invocation. Separates remote-cache hits from disk-cache hits, which the side-by-side baseline needs. Matches the console `processes:` line. |
| Execution log, JSON (`--execution_log_json_file`) | 7 spawns with `"runner": "remote cache hit"` in run 2; 331 KB for this tiny build. | Per-spawn detail. Bazel's help says "Prefer --execution_log_compact_file, which is significantly smaller and cheaper to produce." |
| Execution log, compact (`--execution_log_compact_file`) | Not run. | zstd-compressed `ExecLogEntry` protos (help text). Needs a proto parser. |
| `--profile` | 7 events, category `remote action cache check`, name `check cache hit`, 1.27-4.70 ms each (17.0 ms total, loopback). Downloads appear as `Remote.download` in category `general information`. | Where remote-cache latency appears. Use for diagnosis, not counting. |

- **`--remote_download_minimal` ("build without the bytes")** works with the demo's tests: `bazel test //src:all --remote_download_minimal` gave `7 remote cache hit`, test `(cached) PASSED`, exit 0. `bazel run //src:hello --remote_download_minimal` printed `hello, nativelink` (the binary was fetched on demand).
- **`--build_event_json_file` implies `--bes_upload_mode=wait_for_upload_complete`** (Bazel help text). Measure its cost when a remote BES is also set.

**Source of truth for the receipt and the benchmark: BEP `BuildMetrics.actionSummary.runnerCount` from `--build_event_json_file`.** Reasons: it is one event per build, so it is cheap to parse; it separates remote and disk cache hits; it is the same data the console prints; and the same BEP stream already reaches NativeLink's `experimental_bep` store (Q1), so a server-side receipt can later read the same numbers. **Time saved** is not in BEP. It must be the difference between measured wall times (`timingMetrics.wallTimeInMs`) of a baseline and a cached build, never an estimate. Use the compact execution log only to debug misses.

## 9. Trace Machina's existing GitHub App — (a) SEPARATE

Evidence (nativelink-action e51b024):

- **What it does:** build attribution only. The action requests a GitHub OIDC token (default audience `nativelink.com`) and calls `POST {attribution_url}/v1/ci/token-exchange` with `{"token": idToken}` (`src/main.ts:103-111`). The response is `{ticketId, keyword, repository, account}` (`src/main.ts:54-59`); the test fixture keyword is `nl_ticket:<id>` (`__tests__/main.test.ts:270-273`). The action appends `build --bes_keywords=<keyword>` and masks the ticket, "a six-hour bearer credential" (`src/main.ts:145-150, 250`). Any refusal returns 403 with the hint "Check that this repository is enabled in NativeLink under Settings → Repositories" (`src/main.ts:112-118`). Added in commit `640e933` (2026-08-30, PR #16), whose message describes attribution only.
- **Cloud only (probable):** every default endpoint is NativeLink Cloud (`*.build-faster.nativelink.net`, `app.nativelink.com`), the ticket carries a Cloud `account`, and enablement happens in the NativeLink app. `attribution_url` and `attribution_audience` are configurable, but nothing shows an on-prem version.
- **Permissions:** UNVERIFIED. `gh api /apps/<slug>` returned 404 for 9 likely slugs, so the App is private or uses another slug.
- **Public source or listing:** none. `gh repo list TraceMachina` (33 repos) shows no App source. Marketplace search for "nativelink" lists two Actions and no App. `github-app.nativelink.com` does not resolve in DNS (checked through 1.1.1.1). Indirect sign of a private implementation: `//github-app/api:api_test` appears in `tools/test-bazel-retry.py:124` in the nativelink repo (added 2026-12-01).

**Verdict (a) SEPARATE.** It handles Cloud build attribution; it does not do setup, open PRs, or provision a cache. Build our App as a self-hosted onboarding flow designed to merge into theirs: same org-install model, and our setup PR can later include `attribution_url` when the customer has it.

Open question for Trace Machina:

> Is the NativeLink GitHub App behind `/v1/ci/token-exchange` only for NativeLink Cloud build attribution, or does it (or will it) also open PRs, write workflow files, or provision cache credentials? What repository permissions and webhook events does it request, and is there a version that runs against on-prem NativeLink Enterprise?

---

## Also recorded

### GitHub Actions cache limits (as of 2026-12-01)

- 10 GB per repository by default; can be raised by enterprise, org, or repo admins; "Any usage beyond 10 GB is billed to your account." Entries unused for 7 days are evicted. No limit on entry count. Up to 200 uploads/minute and 1,500 downloads/minute per repo. ([dependency caching](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching))
- Price: "Actions cache | $0.07 USD" per the billing page (unit as shown there). ([Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions))
- Changelog: pay-as-you-go above 10 GB on Pro, Team, Enterprise ([2025-11-20](https://github.blog/changelog/2025-11-20-github-actions-cache-size-can-now-exceed-10-gb-per-repository)); hourly eviction ([2025-09-29](https://github.blog/changelog/2025-09-29-new-date-for-enforcement-of-cache-eviction-policy)); 200 uploads/minute rate limit ([2026-01-16](https://github.blog/changelog/2026-01-16-rate-limiting-for-actions-cache-entries)); read-only cache for untrusted triggers ([2026-06-26](https://github.blog/changelog/2026-06-26-read-only-actions-cache-for-untrusted-triggers)); `cache-mode` setting ([2026-09-10](https://github.blog/changelog/2026-09-10-control-github-actions-cache-access-with-cache-mode)).

This is the disk-cache baseline's ceiling. A remote cache is not bound by it.

### Marketplace listing: Apps vs Actions

- **Apps are reviewed.** Requirements include a relevant description, a privacy policy link, a support link or email, publisher contact information, a logo, feature card and screenshots, and a pricing plan. Free apps need only these general requirements. ([requirements](https://docs.github.com/en/apps/github-marketplace/creating-apps-for-github-marketplace/requirements-for-listing-an-app), [about](https://docs.github.com/en/apps/github-marketplace/github-marketplace-overview/about-github-marketplace-for-apps))
- **Actions are not reviewed:** "Actions are published to GitHub Marketplace immediately and aren't reviewed by GitHub as long as they meet these requirements": a public repo, a single root `action.yml`, a unique name, and 2FA. ([publish an action](https://docs.github.com/en/actions/how-tos/create-and-publish-actions/publish-in-github-marketplace))
- Paid Actions: UNVERIFIED. The pricing docs cover only Apps.

### Other findings

- **License mismatch in nativelink-action:** `LICENSE` is BSL 1.1; `package.json:38` says `FSL-1.1-Apache-2.0`; GitHub's license API returns `NOASSERTION`. Logged in `docs/DECISIONS.md`.

