# bench: shared NativeLink cache vs. Bazel disk cache

Measurements. Every number in the docs and the demo comes from
`results/*.json`, written by `collect.py` from GitHub. Nothing is typed in by
hand.

## Strategies

The cache strategy is the main thing that changes between runs. Every lane gets
`--jobs=64` (`run.py` passes it; see Pilot for why). Lane C also gets
`--remote_download_minimal`, because the generated workflow ships it; A and B
download every output. Every run uses
the same workflow, [`nativelink-demo-rust/.github/workflows/bench.yml`](https://github.com/devarispbrown/nativelink-demo-rust/blob/main/.github/workflows/bench.yml),
on `ubuntu-latest`, with the same bazelisk and repository caches, the same
`bazel fetch //...` step, and `bazel test //...`.

| | Strategy | Setup |
|---|---|---|
| A | `no-cache` | Plain Bazel. |
| B | `disk-cache` | `bazel-contrib/setup-bazel` 0.19.2 with `disk-cache: <name>` and `cache-save: ${{ github.event_name != 'pull_request' }}`, as its README recommends. |
| C | `nativelink` | The shared cache as `templates/nativelink-build.yml` sets it up: mTLS, `nativelink-action@e51b024`, `--remote_download_minimal` (RECON Q8), `--jobs=64` (see Pilot). |
| Z | `nativelink-zstd` | C plus `--remote_cache_compression` (zstd on the wire; server has `remote_cache_compression: true`). |
| D | `combined` | B and Z together: Bazel checks the disk cache first, then the shared cache. The generated workflow ships this since 2026-12-02 (`docs/DECISIONS.md`). |

**How B's cache key works.** This is the reason the scenarios are built the way
they are. setup-bazel keys the disk cache on a hash of `MODULE.bazel`, the
lockfile and every `BUILD` file ([`config.js:155-159`](https://github.com/bazel-contrib/setup-bazel/blob/0.19.2/config.js#L155-L159)).
A run that restores the exact key skips the save
([`post.js:71-74`](https://github.com/bazel-contrib/setup-bazel/blob/0.19.2/post.js#L71-L74)).
A branch that edits only `.rs` files has the same key as `main`. It restores
`main`'s cache and never saves its own outputs. GitHub also scopes caches by
branch. A run can restore caches from its own branch and the default branch,
and a pull request run can also restore from its base branch. A run cannot
restore from sibling branches, and a cache saved by a pull request run is
visible only to that pull request
([docs](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#restrictions-for-accessing-a-cache)).
So a PR stacked on agent 1's branch could read agent 1's cache, if agent 1 had
saved one. With the recommended configuration, agent 1 does not save one.

**Fresh namespace per cold run.** Each scenario instance gets a new namespace.
The workflow adds `build --remote_default_exec_properties=bench-namespace=<ns>`
for every strategy. Bazel puts exec properties in each action's cache key.
Checked on Bazel 9.3.3 against the Fly cache: the same value gave 5/5 remote
hits, and a new value gave 0/5. B also gets its own disk-cache name
(`bench-<ns>`). `run.py` records B's cache entries, including archive sizes
from the API, and then deletes them.

## Scenarios

| | Scenario | Runs (B and C) | What it tests |
|---|---|---|---|
| S1 | warm parallel | prep on `main`, then 4 branches off `main` in parallel, each with `agent_edit.sh` on a different crate (telemetry, planner, control, api) | The tie case. Both B and C have `main`'s outputs. |
| S2 | chained agents | prep on `main`; agent1 = main + planner; agent2 = agent1 + api; agent3 = agent2 + telemetry. Each branches from the previous agent's branch and starts after it finishes | Whether agent 2 and agent 3 reuse earlier sessions' outputs. B only has `main`'s. |
| S3 | cross-branch reuse | prep on `main`; pr1 and pr2 are separate branches off `main` with the same planner edit, run one after the other | Whether pr2 hits pr1's outputs. |
| S4 | bytes moved | one branch: cold prep, `warm0` (same commit again), three history commits (each changes `crates/telemetry/BUILD.bazel` and bumps telemetry), `warm3` (the last commit again) | Restore bytes and time before and after the cache grows. B: each BUILD change makes a new key that restores the previous archive by prefix and saves a larger one. |

Crate graph: `sim` depends on `control`, `planner` and `telemetry`;
`control` on `planner`; `api` on `telemetry`. An edit rebuilds the crate and
everything that depends on it.

The no-cache lane (A) runs only the measured builds. Prep and history builds
change nothing without a cache.

Only runs marked `measured` appear in the summary. Prep and history runs are
in `results/` too, flagged `measured: false`.

## Scheduling

`run.py` runs one lane per strategy in parallel. Inside a lane, runs are
sequential, except S1's four agents, which run together. Only lane C talks to
the cache server, so C runs never overlap other C runs. At most 12 jobs run at
once, under the 20 concurrent jobs GitHub allows public repositories on the
Free plan. Queue time (job `created_at` to `started_at`) is recorded
separately from build time.

## What is recorded per job (`results/<run-id>.json`)

| Field | Source |
|---|---|
| `time_s.queue`, `time_s.job`, `time_s.step_*` | Actions API: job and step timestamps |
| `time_s.disk_cache_restore` / `_save` | Job log: span of setup-bazel's `Restore cache for disk-bench-…` / `Save cache for …` group |
| `disk_cache.restore_archive_bytes` | Job log: actions/cache's `Cache Size: … (N B)` line; cross-checked against the cache API size recorded by `run.py` |
| `bep.*` (actions executed, cache hits, hit rate, Bazel wall time) | BEP `BuildMetrics.actionSummary.runnerCount` and `timingMetrics` (RECON Q8) |
| `net.setup` / `net.fetch` / `net.build` | `/proc/net/dev` receive and transmit bytes, read at the start and end of each phase |
| `profile.cache_check` p50/p95 | Bazel JSON trace (`--noslim_profile`): `check cache hit` events, one per action-cache lookup |
| `profile.remote_download` p50/p95 | Same trace: `Remote.download` events |
| `runner` | `nproc`, memory, and Azure region and VM size from IMDS |

## Report

[`REPORT.md`](REPORT.md) and [`chart.html`](chart.html) are generated by
`report.py` from `results/*.json` (sessions p6 and p7). Do not edit them by
hand; change `report.py` and rerun it. It also writes `site/index.html`, the
public page at https://nativelink-cache-bench.devaris.workers.dev, deployed as
Cloudflare Workers static assets:

```sh
cd bench && npx wrangler@4 deploy --assets site --name nativelink-cache-bench --compatibility-date 2026-12-01
```

## Running

```sh
gh auth switch -u devarispbrown
python3 bench/run.py --session p4                 # all lanes, 3 trials; resumable
python3 bench/collect.py --session p4             # results/<run-id>.json
python3 bench/summarize.py --session p4           # summary-p4.md / .json
python3 bench/report.py --sessions p6 p7          # REPORT.md, chart.html
```

## Limits

- Cache server: one Fly `shared-cpu-1x` machine with 1 GB of memory in `iad`
  (`deploy/fly.toml`), with a filesystem fast tier backed by R2. Hosted runners
  land in several Azure regions (RECON Q6), so latency varies by job.
- B is tested as setup-bazel documents it. A custom key that changes on every
  commit (for example, one that includes `github.sha`) would save from
  branches, but caches saved on a branch are still invisible to sibling
  branches. That variant is not measured here.
- The history commits in S4 are synthetic: they change a BUILD file and
  telemetry's source, the way a dependency or build-file change would.

## Pilot (`results/pilot/`)

Three runs on `main` that tested the workflow and the collector, and set the
`--jobs` choice (`docs/DECISIONS.md`, 2026-12-02). They are not part of any
session summary.

| Run | Strategy | Bazel wall (fully cached) | Lookup p50 | Runner |
|---|---|---|---|---|
| [46955231377](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46955231377) | disk-cache | 4.2 s (+2.3 s archive restore, 221 MB) | 0.4 ms | eastus2 |
| [46955224878](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46955224878) | nativelink, default `--jobs` (4) | 30.1 s | 131 ms | westus2 |
| [46955822426](https://github.com/devarispbrown/nativelink-demo-rust/actions/runs/46955822426) | nativelink, `--jobs=64` | 7.0 s | 55 ms | centralus |

## Session p6 (clean run, 2026-12-02)

`summary-p6.md` has every metric, as median [min-max] with n=3 for each
cell. Raw per-job data is in `results/`, and the run registry is in
`state/p6.json`. That is 232 runs, all `success`, all with complete
results. Two runs superseded by a resume were dropped (see the
summary header).

- Sessions p4 and p5 are not used. They ran concurrently from 11:57 to
  13:04 and both loaded the cache server.
- p6 was paused from 14:24 to 14:55 when the R2 access key stopped working
  (`AccessDenied`). It resumed with a new key from the registry, and
  interrupted scenarios re-ran from the start.
- Strategies `nativelink-zstd` and `combined` were added after the S1/S2
  pilot (see `docs/DECISIONS.md`). Every lane runs with `--jobs=64`.

## Session p7 (2026-12-02)

Strategy `combined` in S4 only, 3 trials, after the template switched to
`combined`. p6 did not run `combined` in S4. Same workflow, server and
scheduling as p6.
