# Technical deep dive: one shared NativeLink cache for CI and agents

Study notes, 2026-12-02. Every claim carries a source. Citation forms:

- `path:lines @ v1.9.1` is NativeLink source at tag `v1.9.1` (commit `e2581651`), read with `git show v1.9.1:<path>`.
- `demo:path:lines @ 8a81f91` is [`nativelink-demo-rust`](https://github.com/devarispbrown/nativelink-demo-rust) at commit `8a81f91`.
- `path:lines` is this repository. `bench/REPORT.md` is generated, so it is cited by section, not line.
- `run N` is `https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/N`. `results/N.json` is `bench/results/N.json`.
- "(inference)" marks reasoning from the cited facts that was not tested. "(unverified)" marks a claim with no source in hand.

The deployment: NativeLink v1.9.1 released image, one Fly.io `shared-cpu-1x` machine with 1 GB of memory in `iad` (`deploy/fly.toml:5,73-74), a 10 GB volume at `/data` (`deploy/fly.toml:36-38`), config `deploy/config/cache.json5. Cache only, no remote execution (`cache.json5:125`).

## 1. The request path, end to end

### What the client computes

Bazel turns each action into an REAPI `Action` message: a digest of the `Command` (arguments, environment variables, output paths, platform properties) plus the digest of the input root (a Merkle tree of every input file's content digest). The SHA-256 of that `Action` is the action digest, which is the Action Cache key ([REAPI `remote_execution.proto`](https://github.com/bazelbuild/remote-apis/blob/main/build/bazel/remote/execution/v2/remote_execution.proto), messages `Action` and `Command`). Platform properties are in the key: in our checks, the same `--remote_default_exec_properties` value gave 5/5 remote hits and a new value gave 0/5 (`bench/README.md:40-45`). The bench uses that to give each trial a fresh namespace.

The server advertises SHA-256 and BLAKE3 as digest functions (`nativelink-service/src/capabilities_server.rs:180-185 @ v1.9.1`).

### The sequence

```mermaid
sequenceDiagram
    participant B as Bazel (runner)
    participant L as NativeLink listener :50051 (mTLS)
    participant AC as AcServer
    participant CAS as CasServer / ByteStreamServer
    participant F as Filesystem fast tier (/data)
    participant R as R2 slow tier
    B->>L: TLS handshake with client certificate
    L-->>B: rejected if no cert or wrong CA (build fails)
    B->>L: GetCapabilities
    L-->>B: zstd, SHA-256/BLAKE3, AC update_enabled
    loop every cacheable action (779 in the demo)
        B->>AC: GetActionResult(action digest)
        AC->>F: has + read AC entry
        alt not in fast tier
            AC->>R: GET ac/<digest>, then fill fast tier
        end
        alt hit
            AC-->>B: ActionResult (output digests)
            B->>CAS: ByteStream Read / BatchReadBlobs, only for outputs a local step needs
            CAS->>F: read blob (R2 on fast-tier miss)
        else NotFound
            AC-->>B: NotFound
            B->>B: execute locally (sandboxed)
            B->>CAS: FindMissingBlobs(output digests)
            CAS->>R: HEAD cas/<digest> per blob
            B->>CAS: ByteStream Write / BatchUpdateBlobs for missing blobs
            CAS->>F: write temp file, verify hash, rename
            CAS->>R: PUT in parallel
            B->>AC: UpdateActionResult(action digest, result)
            AC->>F: overwrite entry
            AC->>R: overwrite entry
        end
    end
    B->>L: Build Event Protocol stream (BEP)
```

The order of client calls on a miss (FindMissingBlobs, then upload, then UpdateActionResult) follows the REAPI spec comments; I did not read Bazel's client code (unverified for Bazel 9.3.3 specifically).

### Step to code to config

| Step | NativeLink code @ v1.9.1 | `deploy/config/cache.json5` |
|---|---|---|
| TLS and client-cert check | Listener builds a `WebPkiClientVerifier` from `client_ca_file`, plus CRLs if `client_crl_file` is set: `src/lib.rs:726-755`. Config struct `TlsConfig`: `nativelink-config/src/cas_server.rs:706-724` | `tls` block, lines 113-117 |
| Service wiring | `AcServer::new` `src/lib.rs:443`, `CasServer::new` `:453`, `ByteStreamServer::new` `:488`, `CapabilitiesServer::new` `:499`, `BepServer::new` `:527` | `services`, lines 122-132 |
| GetCapabilities | `capabilities_server.rs:135`; reports `update_enabled = false` when the AC is read only, `:172-188` | `capabilities`, line 129 |
| GetActionResult | `ac_server.rs:82-118`: decode the stored `ActionResult` and return it. NotFound is expected and not logged (`:110-114`, `:191-195`) | `ac`, line 124, store `AC_MAIN_STORE` lines 68-94 |
| Fast-then-slow read | `FastSlowStore::get_part`: check fast tier, read it, else fall through to slow and populate fast: `nativelink-store/src/fast_slow_store.rs:1151-1240` | `fast_slow`, lines 71-93 |
| FindMissingBlobs | `cas_server.rs:291-319` calls `has_many` on the store | `cas`, line 123 |
| BatchReadBlobs | `cas_server.rs:394` | `cas`, line 123 |
| ByteStream Read | `bytestream_server.rs:843` (`inner_read`), `:1311` (`inner_read_compressed`, zstd) | `bytestream` line 130; `remote_cache_compression: true` line 129 |
| ByteStream Write | `bytestream_server.rs:968` (`inner_write`), `:1130` (oneshot), `:1227` (compressed) | same |
| BatchUpdateBlobs | `cas_server.rs:321` | `cas`, line 123 |
| Hash and size check on upload | `nativelink-store/src/verify_store.rs:111-130` | `verify`, lines 25-27 |
| UpdateActionResult | `ac_server.rs:120-165`: reject if `read_only` (`:129-134`), else `update_oneshot` the encoded result under the action digest (`:150-163`) | `ac`, line 124 |
| Build events | `bep_server.rs:83` (lifecycle), `:145` (tool event stream) | `experimental_bep` line 131, `BEP_STORE` memory store lines 95-100 |

`instance_name` is `""` everywhere because nativelink-action writes no `--remote_instance_name` (`cache.json5:120-121`; `docs/RECON.md:144).

A missing or wrong client certificate fails the build; it does not fall back to local execution. Bazel printed `Failed to query remote execution capabilities` and the server logged `NoCertificatesPresented` (`docs/RECON.md:84-87`).

## 2. Why hermeticity decides the hit rate

A remote cache hit needs a byte-identical action digest. Anything in the `Command` or in an input's content that differs between two machines gives a different key and a miss. A changed output also changes the input root of every action that consumes it, so one leak spreads downstream.

| What leaks | How it enters the key | What the demo does | Source |
|---|---|---|---|
| Environment variables | `Command.environment_variables` | `--incompatible_strict_action_env` gives actions a fixed environment | `demo:.bazelrc:2 @ 8a81f91`; [flag docs](https://bazel.build/reference/command-line-reference#flag--incompatible_strict_action_env) |
| Network during actions | Outputs can depend on what was fetched | `--sandbox_default_allow_network=false` | `demo:.bazelrc:1` |
| Toolchain version | Toolchain files are inputs | Rust 1.99.1 downloaded and pinned by rules_rust | `demo:MODULE.bazel:12-22` |
| Host C toolchain | Not hermetic: the C linker and the compiler used by `psm`'s build script come from the host | Accepted gap, listed as not done | `demo:README.md:87` |
| Absolute paths | Output base path in command lines or in object files | `zstd-sys` removed; `-ffile-prefix-map` for `psm` | below |
| Timestamps | Would change output bytes, so downstream input roots | No specific handling. After the fixes, 1,436 of 1,436 output digests matched across two clean builds, so no timestamp reached an output in that build | run [46785397712](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46785397712) |
| Platform properties | `Command.platform` | Used on purpose for bench isolation | `bench/README.md:40-45` |

The detector is `demo:scripts/determinism_check.sh:14-53`. It builds `//...` twice from nothing, each time in a different output base with its own empty disk cache, writes `--execution_log_json_file` for each, and diffs every action digest and every output digest. On a mismatch it diffs the first differing target's command line and environment after replacing each output base path with `<output_base>` (`:37-44`). CI runs it in `workspace-checks.yml`.

### One miss, diagnosed from the execution log and fixed

This is a predicted cross-machine miss, found by comparing two execution logs. It was not observed as a miss against the Fly cache. The comparison and its output are real; the "two machines" are two output bases on one runner.

1. Commit `a3ccc7c` added Polars, which pulls in `stacker` and then `psm` (`demo:MODULE.bazel:37-42`). The determinism job failed in run [46779196373](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46779196373) and again in [46781772162](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46781772162).
2. Run [46783447811](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46783447811) (commit `dd99435`, the version of the script that prints the diff) logged:
   - `actions with digests: a=962 b=962`, then `FAIL: action digests differ`. The differing Rustc actions were `//crates/api:{api,api_lib,api_test}`, `//crates/sim:{sim,sim_lib,sim_test}` and `//crates/telemetry:{telemetry,telemetry_test}`.
   - The first differing target was `//crates/api:api`, and its command line and environment diff was empty once output base paths were masked. So the key differed through an input, not through the command line.
   - The output digest diff named the input: `bazel-out/k8-fastbuild/bin/external/rules_rust++crate+crates__psm-0.1.32/_bs.out_dir/2759c6e58623ef3d-x86_64.o`, hash `fe53639813ed…` in build a and `2d9c0637cf64…` in build b.
3. Diagnosis (commit `7e6d8ca` message and `demo:MODULE.bazel:37-42`): `psm`'s Cargo build script assembles a `.o` with the `cc` crate, and the object embeds the absolute execroot path. The `.o` differs per output base, so `psm`'s rlib differs, so every crate that links it gets a new key.
4. Fix: a `crate.annotation` sets `ASMFLAGS` and `CFLAGS` to `-ffile-prefix-map=$${pwd}=.` for `psm`. rules_rust replaces `${pwd}` with the execroot (`demo:MODULE.bazel:43-50`, citing `cargo_build_script_runner/bin.rs:155` @ rules_rust 0.75.0).
5. Result: run [46785397712](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46785397712) at `7e6d8ca` logged `PASS: all 962 action digests identical` and `PASS: all 1436 output digests identical`.

The earlier case had the same shape. In run [46776473545](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46776473545) (`fa0cd2f`, 513 actions per build) the Rustc digests of `async_compression`, `compression_codecs`, `tower_http` and `//crates/api` differed. Commit `a974537` says `zstd-sys` put the absolute output-base path into dependent rustc command lines; the README calls it link flags (`demo:README.md:83`). That run's script did not yet print the command-line diff, so the "command line" part rests on the commit message. The fix removed the C codec: `tower-http` now uses only pure-Rust codecs. Run [46777900996](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46777900996) passed with 584/584 action and 849/849 output digests.

No saved execution-log diff file exists in either repository. The evidence is the CI job logs above.

Why it matters for a shared cache: a client whose output base differs from the writer's misses every action downstream of a leaking crate (`demo:README.md:86`). On hosted runners the checkout path is the same for every job, so CI-to-CI hits may survive a leak like this, while a laptop or an agent sandbox with a different home directory would miss (inference).

## 3. The store model: filesystem fast tier over a bucket

### Layout

- CAS: `verify` (size and hash) wrapping `fast_slow` of `filesystem` (`/data/cas`, `max_bytes: 7gb`) over `experimental_cloud_object_store` with `provider: "aws"` pointed at R2, key prefix `cas/` (`cache.json5:21-67`).
- AC: `fast_slow` of `filesystem` (`/data/ac`, `max_bytes: 1gb`) over the same bucket, key prefix `ac/`. No `verify`, because AC values are not content addressed (`cache.json5:68-94`; `nativelink-config/src/stores.rs:1246-1259 @ v1.9.1` says verification "should be set to false for AC").
- `provider: "aws"` is served by `S3Store` (`nativelink-store/src/default_store_factory.rs:67-68 @ v1.9.1`).

### Eviction

- Fast tier: `FilesystemStore` keeps an `EvictingMap` (`filesystem_store.rs:858-859`), an LRU (`nativelink-util/src/evicting_map.rs:28,121-126`). `max_bytes` triggers eviction; `evict_bytes`, `max_seconds`, `max_count` are optional and unset here (`stores.rs:1334-1357`).
- Slow tier: nothing in our config evicts from R2. `S3Store` can treat objects as expired after `consider_expired_after_s` (`s3_store.rs:239-254`), which we do not set. Whether an R2 lifecycle rule exists on the bucket: (unverified). With no expiry, an evicted fast-tier blob is always refetchable from R2.
- Restart with an empty fast tier still hits, served from the bucket. Recon showed it, and showed it slow from a home connection: 9,829 ms versus 1,071 ms with a warm fast tier (`docs/RECON.md:127-137`).

### Sizing the fast tier

- Volume 10 GB (`fly.toml:38`): 7 GB CAS, 1 GB AC, the rest for temp files (`cache.json5:38-40`).
- One cold build of the demo leaves 1,069,738,363 bytes in a local Bazel disk cache (`results/46974544336.json`, `net.disk_cache_bytes_after_build`). So the CAS fast tier holds roughly six full copies of the demo's outputs before LRU eviction starts (inference: the disk cache layout is not the same as NativeLink's, and builds share most blobs).

### Concurrent writes from parallel jobs

- CAS writes are safe by construction. The key is the content hash, and `verify` rejects any upload whose hash or size does not match its digest (`verify_store.rs:111-130`). Two jobs uploading the same digest upload the same bytes.
- `FastSlowStore::update` sends each chunk to both tiers at once and waits for both (`fast_slow_store.rs:925-961`).
- `FilesystemStore` writes to a temp file, flushes and syncs, then renames into the content path (`filesystem_store.rs:1846-1902`). The rename publishes the file before it enters the map, so readers only see complete files (`:1904-1907`). A duplicate of an identical file is dropped (`:1914-1919`). When two generations of a key race, the newer generation wins (`:911-918`).
- ByteStream gives each upload its own stream; a second writer with the same upload UUID gets a new one (`bytestream_server.rs:705-760`).
- In `S3Store`, an upload is a `PutObject` or a multipart upload (`s3_store.rs:392,434,580`), so a later write of a key replaces the earlier one. For CAS that is harmless.
- The AC is last writer wins, per tier. `UpdateActionResult` overwrites the entry under the action digest with no compare-and-swap (`ac_server.rs:150-163`). The fast-tier write and the R2 write run independently (`fast_slow_store.rs:957-961`), so two jobs writing different results for one key could leave a different winner in each tier (inference). Reads prefer the fast tier (`:1170-1190`), so a fresh container could start serving R2's version (inference). With deterministic actions both writers send the same result, which is why section 2 matters here too.
- A hit is not checked for completeness. `GetActionResult` returns the stored `ActionResult` without checking that its output blobs exist (`ac_server.rs:106-108`). NativeLink has a `completeness_checking` store for that (`stores.rs:331,1265-1272`), not used here. Because R2 never evicts in this setup, outputs should not go missing (inference).
- Existence checks go to R2. With the default `slow_direction` (`Both`, `stores.rs:1065-1069`), `has_with_results` asks the slow store first and "intentionally *NEVER*" checks the fast store, so data that exists only in the fast tier gets re-uploaded to the slow tier (`fast_slow_store.rs:790-791,843-848`). `S3Store` answers with one `HeadObject` per digest (`s3_store.rs:223-235,297-316`). Every FindMissingBlobs on the upload path therefore costs R2 round trips. It also waits on in-flight slow writes of the same key, so parallel jobs uploading the same blob do not both upload it (`:76-83,803-841`).

## 4. Latency budget

### Request counts and per-request cost

Every measured cache run issues 779 action-cache lookups, one per cacheable action: 157 of 157 measured p6 runs with a cache have `profile.cache_check.n == 779` (computed over `bench/results/*.json`). The profile event is Bazel's `check cache hit` (`docs/RECON.md:254`; `bench/README.md:85`).

| Lane, scenario | Lookup p50 per run | Lookup p95 per run | Runs |
|---|---|---|---|
| Disk cache, S1 (4 agents) | 0.36-0.51 ms | 2.80-5.69 ms | 12 runs, e.g. `results/46976166032.json` |
| Shared cache, S1 | 17.1-104.2 ms | 43.8-131.6 ms | 12 runs, e.g. `results/47020052391.json` (p50 17.1), `results/47005870524.json` (p50 104.2) |
| Shared cache, S4 warm0/warm3 | 11.7-102.5 ms | 35.8-136.2 ms | `results/47024562600.json`, `results/46997897676.json` and 4 more |
| Disk + shared, S1 | 0.32-0.54 ms | 2.76-4.51 ms | 12 runs, all hits from disk (`bep.remote_cache_hits` = 0) |

Per-job medians of the S1 shared p50 are 34, 22, 18 and 85 ms for api, control, planner and telemetry (`bench/summary-p6.md:23,43,63,83), the 17.6-84.6 ms quoted in `docs/DECISIONS.md:23. The spread follows where the runner landed: runners came from at least 11 Azure regions (`bench/REPORT.md`, Method), and the server is in one.

Network cost is count times latency, divided by how many lookups overlap:

- Serial worst case: 779 x 17.6 ms = 13.7 s; 779 x 84.6 ms = 65.9 s (arithmetic).
- Pilot, fully cached, same 779 hits. Default `--jobs` (4): lookup p50 130.6 ms, summed lookup time 91.2 s, Bazel wall 30.1 s (`results/pilot/46955224878.json`, run [46955224878](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46955224878)). `--jobs=64`: p50 54.9 ms, summed 45.5 s, wall 7.0 s (`results/pilot/46955822426.json`, run [46955822426](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46955822426)). A fully cached build is bound by lookup round trips, and `--jobs` sets how many are in flight. The template now sets `--jobs=64` (`templates/nativelink-build.yml:102).
- Even at `--jobs=64` the effective overlap (summed lookup time over wall) was 2.1-9.2 in S4 and 0.5-2.2 in S1 (computed from `profile.cache_check.sum_ms` and `bep.bazel_wall_ms`, the S1 and S4 shared runs above). In S1, lookups barely overlapped. A likely cause is that lookups wait on the dependency graph and on local recompiles of edited crates (inference, not traced).

### Bytes moved, and what `--remote_download_minimal` does

`--remote_download_minimal` tells Bazel not to download remote outputs unless needed ([flag docs](https://bazel.build/reference/command-line-reference#flag--remote_download_minimal); recon check `docs/RECON.md:256`).

- When every action hits (S4), it moves almost nothing. Warm rebuild of the same commit: shared cache 0.5 MB received in the build step versus a disk-cache archive restore of 221.6-221.7 MB. After three history commits: 0.5-1.1 MB versus 237.1-237.5 MB (`net.build.rx_bytes` and `disk_cache.restore_archive_bytes` in `results/46996638641.json`, `results/47024562600.json`, `results/47012016183.json`, `results/46984878009.json`, `results/46996528259.json`, and others; `bench/REPORT.md`).
- When a crate is edited (S1, S2), it moves a lot. Recompiling an edited crate needs its dependencies' rlibs, so Bazel fetches them on demand. Per-job medians: 645-1,326 MB received per job (`bench/REPORT.md`). Single runs reached 1,614 MB (`results/47020028745.json`). A few runs report near 0 MB together with no Azure region, which looks like a measurement gap, not a real zero (`results/47022287783.json`, inference).
- zstd on the wire (`--remote_cache_compression`) cut bytes 2.7-12.2x but did not make build steps faster (`bench/REPORT.md`). Server CPU was not measured.
- The profile's `Remote.download` p50 is about 0.001 ms in every lane (`bench/summary-p6.md:25`), so it does not capture the transfers. Use `/proc/net/dev` bytes instead.

### When the shared cache loses to local disk (S1)

S1: four agents in parallel off a warm `main`, each editing one crate; every lane had 99.3% hits (`bench/REPORT.md` S1 table).

| Build step, slowest of 4 jobs (median of 3) | Disk | Shared | Disk + shared |
|---|---|---|---|
| `bazel test //...` | 19.9 s | 69.8 s | 30.4 s |
| Bytes downloaded (archive + build) | 887 MB | 2,861 MB | 887 MB |

Source: `bench/REPORT.md` S1 table. The disk cache wins here for two measured reasons: a lookup costs about 0.4 ms instead of 17-104 ms, and the edited crate's dependencies are already on local disk instead of 645+ MB away. The shared cache won when the work was new to the runner but not to the cache: after a dependency bump, the next branch's build step took 6.0 s with disk + shared versus 67.7 s with disk alone (`bench/REPORT.md`). That is why the template ships both, with Bazel checking the disk cache first (`bench/README.md`, strategy D).

## 5. Security model

```mermaid
flowchart LR
    subgraph GH["GitHub Actions (customer repository)"]
        SR["Same-repo push / PR job<br/>secret NATIVELINK_CLIENT_BUNDLE"]
        FK["Fork PR job<br/>no secrets"]
        AG["Copilot agent session<br/>Agents secret, port 8443"]
        RC["Receipt action<br/>baseline artifact"]
    end
    subgraph FLY["Fly.io machine (iad), raw TCP passthrough"]
        TLS["Listener :50051<br/>mTLS, client_ca_file"]
        SVC["AC / CAS / ByteStream / BEP<br/>one instance, AC writable"]
        HL["Health :8080<br/>plain HTTP, not public"]
        FS["Fast tier /data"]
    end
    subgraph CF["Cloudflare R2"]
        BK["Bucket: cas/ and ac/"]
    end
    SR -- "client cert: read + write" --> TLS
    AG -- "client cert: read + write" --> TLS
    FK -. "skips cache step, builds locally" .-> FK
    TLS --> SVC
    SVC --> FS
    SVC -- "S3 API, access key" --> BK
    RC -. "trusts baselines from same-repo runs only" .-> SR
```

What protects the cache today:

- Transport and admission. The listener requires a client certificate signed by our CA (`cache.json5:111-117`; `src/lib.rs:726-755`). Without one the TLS handshake fails (`docs/RECON.md:84`). Fly passes raw TCP on 443 and 8443 to port 50051, so NativeLink terminates TLS itself (`deploy/fly.toml:45-58`).
- No other auth exists in v1.9.1. No server code reads `x-nativelink-api-key`, and `experimental_identity_header` only feeds telemetry (`docs/RECON.md:75-80`). `git grep peer_certificates` at v1.9.1 finds nothing in the services, so the certificate's identity is never mapped to a permission.
- Fork PRs get no secrets, so the cache step is skipped and the job builds without the cache and still passes. The workflow never uses `pull_request_target` (`templates/nativelink-build.yml:17-19,40-41,73). This matters because a rejected certificate fails the build instead of degrading (`docs/RECON.md:87`).
- The receipt trusts a cold baseline only from an artifact whose `repository_id` and `head_repository_id` are this repository (`actions/receipt/src/receipt.mjs:110-123), and forks never upload one (`templates/nativelink-build.yml:144-149`).

What it does not protect against:

- Cache poisoning by any certificate holder. The AC is writable by every certificate (`ac_server.rs:120-165`; `read_only` defaults to false, `nativelink-config/src/cas_server.rs:122-125`). A holder can call `UpdateActionResult` for a real action digest with an `ActionResult` that points at a malicious blob. The blob passes `verify`, since its digest matches its own bytes; only AC values go unchecked. Every later build that computes that action digest downloads and uses it (inference from the code paths in section 1). `deploy/README.md:118 records the same gap.
- Why fork PRs must not get the cache: running fork code with a write-capable certificate is the poisoning path above, which is also why `pull_request_target` is excluded (inference; the template states the rule, `templates/nativelink-build.yml:17-19`).
- Revocation is slow. Client certificates last 30 days, and early revocation is not wired (`deploy/README.md:70,87-90`). NativeLink reads a CRL from `client_crl_file` (`cas_server.rs:720-723`) once, when the listener starts (`src/lib.rs:733-743`), so adding a revocation needs a restart.
- No tenant isolation: one CA, one namespace, everyone reads everything (`deploy/README.md:118`).
- The R2 access key on the server can read and write the whole bucket, bypassing mTLS (`docs/RECON.md:127`, "Object Read & Write, this bucket only").

What v1.9.1 already offers to close the AC gap:

- `services.ac[].read_only: true` (`AcStoreConfig`, `nativelink-config/src/cas_server.rs:116-126`). `UpdateActionResult` then returns `PermissionDenied` (`ac_server.rs:129-134`), and capabilities report `update_enabled: false` so Bazel stops trying (`capabilities_server.rs:172-188`). The flag is written per services block, but it takes effect per instance name: `action_cache_read_only_by_instance()` collects it across every server block, and a later entry for the same instance name wins (`nativelink-config/src/cas_server.rs:2038-2052`). Capabilities read that one map (`capabilities_server.rs:172-179`). So two listeners that both serve `instance_name: ""` cannot differ: one setting silently overrides the other, and main's CI could stop writing without an error. The working pattern is two instance names on the same AC store: `main` writable for default-branch CI, `pr` with `read_only: true` for pull requests and agents, selected on the client with `--remote_instance_name` (the upstream security-hardening doc describes routing by instance name: `web/apps/docs/content/docs/operate/security-hardening.mdx:235-243` @ v1.9.1). Which clients can reach which name is decided by the listener: this deployment runs a second listener on 50052 (public port 8443) that trusts only a separate readers CA and serves only `pr` (`deploy/config/cache.json5`, server "agents"). Tested on the deployed cache 2026-12-03 with the smoke workspace: a reader certificate built new actions and a rerun still missed (it wrote nothing); a CI certificate then wrote them and the reader got them as hits; a reader certificate on 443 and a CI certificate on 8443 both failed with `UNAVAILABLE: ssl exception`. The Copilot setup steps add `--remote_instance_name=pr`. nativelink-action has no instance-name input, so CI pull requests still use the writer listener. `read_only` does not block CAS uploads, which stay safe because of `verify`.
- `client_crl_file` for revocation, with the restart caveat.
- Per-client certificates already exist (`make client CLIENT=<name>`, `deploy/README.md:70`); with no identity-based authorization they help only with revocation and audit.

## 6. What I would change in NativeLink after this

Shipped already:

- `--check` for offline config validation: [TraceMachina/nativelink#3291](https://github.com/TraceMachina/nativelink/pull/3291), merged and in v1.9.1 (`git log v1.9.1` has `4fd93892`; flag handled in `src/bin/nativelink.rs:71,99-106 @ v1.9.1`). Related merged: [#3298](https://github.com/TraceMachina/nativelink/pull/3298), [#3299](https://github.com/TraceMachina/nativelink/pull/3299), [#3312](https://github.com/TraceMachina/nativelink/pull/3312). Open: [#3307](https://github.com/TraceMachina/nativelink/pull/3307), [#3310](https://github.com/TraceMachina/nativelink/pull/3310), [#3311](https://github.com/TraceMachina/nativelink/pull/3311), [#3349](https://github.com/TraceMachina/nativelink/pull/3349), [#3350](https://github.com/TraceMachina/nativelink/pull/3350) (`gh pr list -R TraceMachina/nativelink --author devarispbrown --state all`, 2026-12-02).
- nativelink-action self-hosted patch: `cache_url` alone is enough; no placeholder API key header; no BES unless configured. Fork branch `feat/self-hosted-without-api-key`, commit `8699bda` on top of upstream `e51b024`, pushed to `devarispbrown/nativelink-action`. PR text drafted, not opened (`patches/nativelink-action/PR.md`, `patches/nativelink-action/nativelink-action-self-hosted-cache-url.patch).

Proposed, each small enough to send upstream:

1. Authorize AC writes by certificate identity. Map a client certificate's subject or SAN to read or write per instance, so one instance can serve CI writers and agent readers. Touches `nativelink-config/src/cas_server.rs` (`TlsConfig`, `AcStoreConfig`), `src/lib.rs:726-755` (pass the peer certificate into request extensions) and `nativelink-service/src/ac_server.rs:120-134`.
2. Reload the CRL without a restart, on a timer or on file change. Touches `src/lib.rs:733-743`.
3. Ship CA roots in the released image. Today the S3 store refuses to start without a mounted bundle and `SSL_CERT_FILE` (`docs/RECON.md:141`; error text `nativelink-store/src/common_s3_utils.rs:76-85`). The image copies only `/bin` (`flake.nix:276-299 @ v1.9.1`), although `cacert` is already a build input (`flake.nix:145`). Touches `flake.nix` `nativelinkImageFor`.
4. A cache-only option to answer existence checks from the fast tier. On a server with no workers, the reason for always asking the slow store (worker uploads, `fast_slow_store.rs:843-848`) does not apply, and each FindMissingBlobs costs one R2 `HeadObject` per digest. Touches `nativelink-config/src/stores.rs` (`FastSlowSpec`, `:1086-1149`) and `fast_slow_store.rs:740-851`. The alternative with no code change is wrapping the slow store in `existence_cache` (`stores.rs:450,1221-1233`); I have not measured either.
5. A documented example for this exact shape: shared CI cache, fast tier over a bucket, `completeness_checking` on the AC, a writable instance name for CI and a read-only one for pull requests and agents. Touches `nativelink-config/examples/`. It would have saved most of RECON Q2 and Q3.
6. In nativelink-action, follow-ups already scoped out of the patch: TLS client-certificate inputs, the missing trailing newline in `.bazelrc`, and Buck2 self-hosted addressing (`docs/RECON.md:65`). Touches `src/main.ts` and `action.yml` in that repository.

## Sources

NativeLink @ v1.9.1 (`e2581651`):
- `src/lib.rs:443-527, 726-755`; `src/bin/nativelink.rs:71, 99-106`; `flake.nix:145, 276-299`
- `nativelink-config/src/cas_server.rs:116-126, 259-276, 706-724`
- `nativelink-config/src/stores.rs:331, 450, 1065-1069, 1086-1149, 1221-1233, 1238-1259, 1265-1272, 1334-1357`
- `nativelink-service/src/ac_server.rs:39-222`; `cas_server.rs:291-319, 321, 394`; `bytestream_server.rs:705-760, 843, 968, 1130, 1227, 1311`; `capabilities_server.rs:135, 172-188`; `bep_server.rs:83, 145`
- `nativelink-store/src/fast_slow_store.rs:76-83, 740-851, 853-1000, 1151-1240`; `filesystem_store.rs:858-859, 911-918, 1846-1960`; `s3_store.rs:223-260, 297-316, 392, 434, 580`; `verify_store.rs:111-130`; `default_store_factory.rs:67-68`; `common_s3_utils.rs:76-85`
- `nativelink-util/src/evicting_map.rs:28, 121-126`

nativelink-demo-rust @ `8a81f91`: `.bazelrc:1-6`, `MODULE.bazel:12-50`, `README.md:62, 82-87`, `scripts/determinism_check.sh:1-53`; commits `a974537`, `a3ccc7c`, `dd99435`, `7e6d8ca`.

CI runs (nativelink-demo-rust, workspace-checks): [46776473545](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46776473545), [46777900996](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46777900996), [46779196373](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46779196373), [46781772162](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46781772162), [46783447811](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46783447811), [46785397712](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46785397712).

Bench runs: pilot [46955224878](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46955224878), [46955822426](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46955822426); per-job data in `bench/results/<run-id>.json` (session p6); `bench/summary-p6.md; `bench/REPORT.md` and `bench/README.md`.

This repository: `deploy/config/cache.json5`, `deploy/fly.toml`, `deploy/README.md:70-118`, `docs/RECON.md`, `templates/nativelink-build.yml`, `actions/receipt/src/receipt.mjs:110-123`, `patches/nativelink-action/`. `docs/DECISIONS.md:22-29`.

Docs: [REAPI remote_execution.proto](https://github.com/bazelbuild/remote-apis/blob/main/build/bazel/remote/execution/v2/remote_execution.proto); Bazel flags [`--remote_download_minimal`](https://bazel.build/reference/command-line-reference#flag--remote_download_minimal), [`--incompatible_strict_action_env`](https://bazel.build/reference/command-line-reference#flag--incompatible_strict_action_env).

Upstream PRs: [nativelink pulls by devarispbrown](https://github.com/TraceMachina/nativelink/pulls?q=author%3Adevarispbrown); fork branch [devarispbrown/nativelink-action@feat/self-hosted-without-api-key](https://github.com/devarispbrown/nativelink-action/tree/feat/self-hosted-without-api-key).
