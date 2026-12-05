#!/usr/bin/env python3
"""Build bench/REPORT.md and bench/chart.html from bench/results/*.json.

  python3 bench/report.py                 # sessions p6 and p7 (default)
  python3 bench/report.py --sessions p6 p7

Every number in both outputs is computed here from result files written by
collect.py. Nothing is typed in by hand; edit this script, not the outputs.

Aggregation
- A job is one workflow run. Job wall time is the Actions job duration
  (started_at to completed_at). Build step is the `bazel test //...` step.
- A scenario's value for one trial:
    S1 (4 agents in parallel): the slowest of the 4 jobs (time to all done).
    S2, S3, S5 (jobs run one after another): the sum of the jobs.
    S4 warm0 / warm3: one job each, reported as separate rows.
  Hit %, bytes, overhead and CPU are summed over the scenario's jobs.
- Each cell is the median over trials, with min and max. With n=3, p10 and
  p90 by nearest rank are the minimum and maximum, so whiskers show min-max.
- When one run was re-dispatched (p6 resume after the R2 key rotation), only
  the latest run per (session, trial, strategy, scenario, role) is used.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import random
import statistics
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORDER = ["no-cache", "disk-cache", "nativelink", "nativelink-zstd", "combined"]
LABEL = {
    "no-cache": "no cache",
    "disk-cache": "before: disk cache (setup-bazel)",
    "nativelink": "shared cache only",
    "nativelink-zstd": "shared cache only + zstd",
    "combined": "after: disk + shared cache",
}
SHORT = {"no-cache": "no cache", "disk-cache": "disk", "nativelink": "shared",
         "nativelink-zstd": "shared+zstd", "combined": "disk+shared"}
ROWS = [  # (row id, scenario, roles or None for all, how trials combine)
    ("S1", "S1", None, "max"),
    ("S2", "S2", None, "sum"),
    ("S3", "S3", None, "sum"),
    ("S4 warm0", "S4", ["warm0"], "sum"),
    ("S4 warm3", "S4", ["warm3"], "sum"),
    ("S5", "S5", None, "sum"),
]
ROW_TEXT = {
    "S1": "4 agents in parallel off a warm `main`, each editing a different crate. Value: slowest of the 4 jobs.",
    "S2": "3 chained agent sessions; each branches from the previous one and edits one more crate. Value: sum of 3 jobs.",
    "S3": "2 sibling PRs with the same edit, one after the other. Value: sum of 2 jobs.",
    "S4 warm0": "Warm rebuild of an already-built commit.",
    "S4 warm3": "Same, after 3 history commits that change a BUILD file.",
    "S5": "Dependency bump (`pin-project-lite` 0.2.19 in Cargo.lock): first build, rerun on the same branch, a sibling branch with the same bump. Value: sum of 3 jobs.",
}
TITLE = {"S1": "parallel agents", "S2": "chained agents", "S3": "two PRs, same edit", "S4 warm0": "warm rebuild",
         "S4 warm3": "warm rebuild after 3 commits", "S5": "dependency bump"}
PRICE = {
    "usd_per_min": 0.012,
    "sku": "linux_4_core",
    "label": "Linux 4-core (x64 larger runner)",
    "url": "https://docs.github.com/en/billing/reference/actions-runner-pricing",
    "fetched": "2026-12-02",
}
RUNNER_DOC = "https://docs.github.com/en/actions/reference/runners/github-hosted-runners"
REPO = "https://github.com/devarispbrown/nativelink-demo-rust"


# ---------------------------------------------------------------- data

def load(sessions):
    rows = [json.loads(p.read_text()) for p in sorted((HERE / "results").glob("*.json"))]
    rows = [r for r in rows if r.get("session") in sessions and r.get("measured")]
    latest = {}
    for r in rows:
        k = (r["session"], r["trial"], r["strategy"], r["scenario"], r["role"])
        if k not in latest or r["run_id"] > latest[k]["run_id"]:
            latest[k] = r
    # A strategy x scenario measured in two sessions: keep the later session only.
    by_cell = defaultdict(set)
    for (s, _t, st, sc, _r) in latest:
        by_cell[(st, sc)].add(s)
    keep = {cell: max(ss) for cell, ss in by_cell.items()}
    out = [r for k, r in latest.items() if keep[(k[2], k[3])] == k[0]]
    return out, len(rows) - len(latest)


def job_metrics(r):
    t, bep, net, dc = r["time_s"], r["bep"] or {}, r["net"], r["disk_cache"]
    archive = dc.get("restore_archive_bytes") or 0
    build_rx = (net.get("build") or {}).get("rx_bytes") or 0
    build_tx = (net.get("build") or {}).get("tx_bytes") or 0
    return {
        "job_s": t["job"],
        "job_nofetch_s": t["job"] - (t.get("step_fetch") or 0),
        "build_s": t["step_build"],
        "fetch_s": t.get("step_fetch"),
        "queue_s": t["queue"],
        "overhead_s": (t.get("disk_cache_restore") or 0) + (t.get("disk_cache_save") or 0),
        "cacheable": bep.get("actions_cacheable") or 0,
        "hits": (bep.get("remote_cache_hits") or 0) + (bep.get("disk_cache_hits") or 0),
        "executed": bep.get("actions_executed"),
        "cache_mb": (archive + build_rx) / 1e6,
        "archive_mb": archive / 1e6,
        "build_rx_mb": build_rx / 1e6,
        "build_tx_mb": build_tx / 1e6,
        "cpu_min": (bep.get("bazel_cpu_ms") or 0) / 60000,
        "billed_min": math.ceil(t["job"] / 60),
        "lookup_p50_ms": ((r.get("profile") or {}).get("cache_check") or {}).get("p50_ms"),
    }


def stat(vals):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    return {"n": len(v), "median": statistics.median(v), "min": v[0], "max": v[-1],
            "mean": statistics.fmean(v), "values": v}


def scenario_values(runs, row):
    """Per trial, combine a scenario's jobs into one value per metric."""
    _rid, sc, roles, how = row
    trials = defaultdict(list)
    for r in runs:
        if r["scenario"] == sc and (roles is None or r["role"] in roles):
            trials[(r["session"], r["trial"])].append(job_metrics(r))
    out = defaultdict(list)
    for jobs in trials.values():
        agg = max if how == "max" else sum
        out["job_s"].append(agg(j["job_s"] for j in jobs))
        out["build_s"].append(agg(j["build_s"] for j in jobs))
        out["job_nofetch_s"].append(agg(j["job_nofetch_s"] for j in jobs))
        for k in ("overhead_s", "cache_mb", "cpu_min", "billed_min", "cacheable", "hits", "build_tx_mb"):
            out[k].append(sum(j[k] for j in jobs))
        out["hit_pct"].append(100 * out["hits"][-1] / out["cacheable"][-1] if out["cacheable"][-1] else None)
        out["executed"].append(sum(j["executed"] or 0 for j in jobs))
        out["jobs"].append(len(jobs))
    return {k: stat(v) for k, v in out.items()}


# ---------------------------------------------------------------- formatting

def f(x, unit="", digits=None):
    if x is None:
        return "-"
    if digits is None:
        digits = 0 if abs(x) >= 100 else 1
    s = f"{x:,.{digits}f}"
    if s.startswith("-0") and float(x) == 0:
        s = s[1:]
    return s + unit if unit == "%" else f"{s} {unit}".strip()


def cell(c, unit="", digits=None):
    if not c:
        return "not run"
    if c["min"] == c["max"]:
        return f"{f(c['median'], unit, digits)} (n={c['n']})"
    return f"{f(c['median'], unit, digits)} [{f(c['min'], '', digits)}-{f(c['max'], '', digits)}] (n={c['n']})"


def rng(vals, unit="", digits=None):
    lo, hi = min(vals), max(vals)
    return f(lo, unit, digits) if f(lo, "", digits) == f(hi, "", digits) else f"{f(lo, '', digits)}-{f(hi, unit, digits)}"


def usd(x):
    return f"-${-x:,.2f}" if x < 0 else f"${x:,.2f}"


def link(run_id):
    return f"[{run_id}]({REPO}/actions/runs/{run_id})"


# ---------------------------------------------------------------- report

def build(sessions):
    runs, superseded = load(sessions)
    by = defaultdict(list)
    for r in runs:
        by[r["strategy"]].append(r)
    table = {row[0]: {s: scenario_values(by[s], row) for s in ORDER} for row in ROWS}
    roles = defaultdict(lambda: defaultdict(list))
    for r in runs:
        roles[(r["scenario"], r["role"])][r["strategy"]].append(job_metrics(r))
    role_stats = {k: {s: {m: stat([j[m] for j in v[s]]) for m in v[s][0]} for s in v} for k, v in roles.items()}
    return runs, superseded, table, role_stats


def med(role_stats, sc, role, s, m):
    c = role_stats.get((sc, role), {}).get(s, {}).get(m)
    return c["median"] if c else None


def write_report(sessions, runs, superseded, table, rs):
    R = lambda sc, role, s, m: med(rs, sc, role, s, m)  # noqa: E731
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE, capture_output=True, text=True).stdout.strip()
    md = []
    w = md.append

    # Headline
    d2 = {s: R("S5", "dep2", s, "job_s") for s in ("disk-cache", "combined")}
    b2 = {s: R("S5", "dep2", s, "build_s") for s in ("disk-cache", "combined")}
    x2 = {s: R("S5", "dep2", s, "executed") for s in ("disk-cache", "combined")}
    w("# Bench report: shared NativeLink cache vs. Bazel disk cache")
    w("")
    w(f"**After a dependency bump, the next branch with the same bump finished in {f(d2['combined'], 's', 0)} "
      f"with the shared cache next to the disk cache, vs. {f(d2['disk-cache'], 's', 0)} with the disk cache alone "
      f"(job wall time, median of 3). Its build step took {f(b2['combined'], 's')} vs. {f(b2['disk-cache'], 's')}: "
      f"{x2['combined']:.0f} vs. {x2['disk-cache']:.0f} actions rebuilt.**")
    w("")
    w("For small edits to first-party crates with a warm `main` (S1, S2), the disk cache alone was as fast or faster. "
      "That is in [Where the shared cache did not win](#where-the-shared-cache-did-not-win).")
    w("")
    w(f"Generated by `bench/report.py` at commit `{sha}` from {len(runs)} measured jobs in `bench/results/` "
      f"(sessions {', '.join(sessions)}). Do not edit by hand. Chart: [all configurations](chart.html).")
    w("")

    # Strategies
    w("## Strategies")
    w("")
    w("| Strategy | What runs |")
    w("|---|---|")
    w("| no cache | Plain Bazel. |")
    w("| disk cache | `bazel-contrib/setup-bazel` 0.19.2, `disk-cache` on, `cache-save` off for pull requests, as its README recommends. The best free alternative. |")
    w("| shared cache | The App's first template: nativelink-action (self-hosted, mTLS), `--remote_download_minimal`, `--jobs=64`. |")
    w("| shared cache + zstd | Same, plus `--remote_cache_compression`. |")
    w("| disk + shared cache + zstd | Both of the above together. Bazel checks the disk cache first. **This is what the generated workflow ships now** (`docs/DECISIONS.md`, 2026-12-02). |")
    w("")

    # Main table
    w("## Results by scenario")
    w("")
    w("Each cell: median [min-max] (n = trials). With n=3, p10 and p90 by nearest rank equal the minimum and maximum, "
      "so the range is shown instead of a p90 that the data cannot estimate.")
    w("")
    metrics = [
        ("job_s", "Job wall time", "s", None),
        ("job_nofetch_s", "Job wall time without the fetch step (see Variance)", "s", None),
        ("build_s", "Build step (`bazel test //...`)", "s", None),
        ("hit_pct", "Cache hit % (disk + shared)", "%", 1),
        ("executed", "Actions executed", "", 0),
        ("cache_mb", "Cache bytes downloaded (disk archive + build step)", "MB", None),
        ("overhead_s", "Disk cache restore + save", "s", None),
        ("cpu_min", "Bazel CPU time", "CPU-min", 1),
        ("billed_min", "Billed runner minutes (each job rounded up)", "min", 0),
    ]
    for rid, *_ in ROWS:
        w(f"### {rid}")
        w("")
        w(ROW_TEXT[rid])
        w("")
        w("| | " + " | ".join(SHORT[s] for s in ORDER) + " |")
        w("|---|" + "---|" * len(ORDER))
        for key, label, unit, digits in metrics:
            w(f"| {label} | " + " | ".join(cell(table[rid][s].get(key), unit, digits) for s in ORDER) + " |")
        w("")

    # Where it did not win
    w("## Where the shared cache did not win")
    w("")
    w("Build-step medians per job, disk cache alone vs. the two shared-cache setups. Positive = slower than disk cache.")
    w("")
    w("| Scenario | Job | disk | shared | shared vs. disk | disk+shared | disk+shared vs. disk |")
    w("|---|---|---|---|---|---|---|")
    losses = []
    for (sc, role) in sorted(rs):
        d, n, c = (R(sc, role, s, "build_s") for s in ("disk-cache", "nativelink", "combined"))
        if d is None:
            continue
        dn = None if n is None else n - d
        dc = None if c is None else c - d
        w(f"| {sc} | {role} | {f(d, 's')} | {f(n, 's')} | {'' if dn is None else f'{dn:+.1f} s'} | "
          f"{f(c, 's')} | {'' if dc is None else f'{dc:+.1f} s'} |")
        if dc is not None and dc > 0:
            bd, cd = rs[(sc, role)]["disk-cache"]["build_s"], rs[(sc, role)]["combined"]["build_s"]
            losses.append((sc, role, dc, cd["min"] <= bd["max"] and bd["min"] <= cd["max"]))
    w("")
    rx_n = [R(sc, r, "nativelink", "build_rx_mb") for (sc, r) in rs if sc in ("S1", "S2")]
    tx_c = {(sc, r): R(sc, r, "combined", "build_tx_mb") for (sc, r) in rs if R(sc, r, "combined", "executed")}
    lk = {s: [R(sc, r, s, "lookup_p50_ms") for (sc, r) in rs if sc in ("S1", "S2") and R(sc, r, s, "lookup_p50_ms")] for s in ("disk-cache", "nativelink")}
    zs = [(R(sc, r, "nativelink", "build_rx_mb"), R(sc, r, "nativelink-zstd", "build_rx_mb")) for (sc, r) in rs
          if R(sc, r, "nativelink-zstd", "build_rx_mb") and (R(sc, r, "nativelink", "build_rx_mb") or 0) > 50]
    ratios = [a / b for a, b in zs if b]
    arch = {role: R("S4", role, "disk-cache", "archive_mb") for role in ("warm0", "warm3")}
    w(f"- Disk+shared had a slower build step than "
      f"disk alone in {len(losses)} of {sum(1 for k in rs if R(k[0], k[1], 'combined', 'build_s') and R(k[0], k[1], 'disk-cache', 'build_s'))} jobs: " + ", ".join(f"{sc} {r} ({d:+.1f} s{', ranges overlap' if ov else ''})" for sc, r, d, ov in losses) + ". "
      f"In {sum(1 for *_, ov in losses if ov)} of those, the before and after trials overlap, so the difference is noise; "
      f"the results page counts the other {sum(1 for *_, ov in losses if not ov)} as slower. "
      f"Both caches already hold `main`'s outputs, so only the edited crates rebuild, and a disk-cache lookup is faster than a network one: "
      f"{rng(lk['disk-cache'], 'ms', 1)} at p50 against "
      f"{rng(lk['nativelink'], 'ms')} for the shared cache in Ashburn, from runners in several Azure regions.")
    w(f"- Without the disk cache, the shared cache downloaded {rng(rx_n, 'MB')} per S1/S2 job. With "
      f"`--remote_download_minimal`, Bazel fetches a dependency's outputs only when a local compile needs them, and "
      f"recompiling an edited crate needs all of them. That is why the generated workflow now includes the disk cache.")
    if tx_c:
        w(f"- Disk+shared uploads what it builds. Jobs that executed actions sent "
          f"{rng(list(tx_c.values()), 'MB')} during the build step to a `shared-cpu-1x` "
          f"server with 1 GB of memory. The two jobs where disk+shared was slowest relative to disk alone, S2 agent3 and "
          f"S5 dep1, rebuilt more than most. We think the uploads explain the gap, but we did not measure server CPU.")
    if ratios:
        w(f"- `--remote_cache_compression` cut bytes downloaded by {min(ratios):.1f}-{max(ratios):.1f}x "
          f"but did not make build steps faster. The server's CPU may be the limit; we did not measure it.")
    w(f"- We expected three history commits (S4) to grow the disk-cache archive and its restore time. It went from "
      f"{f(arch['warm0'], 'MB')} to {f(arch['warm3'], 'MB')}. Each commit changes one small crate, which adds little. "
      f"A longer history might grow it more; this run does not show that.")
    if R("S4", "warm0", "combined", "cache_mb") is not None:
        w(f"- Running both caches loses the bytes advantage on a warm rebuild (S4). The shared cache alone downloaded "
          f"{f(R('S4', 'warm0', 'nativelink', 'cache_mb'), 'MB')}; disk+shared restores the disk-cache archive first, "
          f"{f(R('S4', 'warm0', 'combined', 'cache_mb'), 'MB')}, the same as disk alone. Its build step took "
          f"{f(R('S4', 'warm0', 'combined', 'build_s'), 's')} vs. {f(R('S4', 'warm0', 'disk-cache', 'build_s'), 's')} for disk alone.")
    w(f"- The first build after a dependency bump (S5 dep1) was slower with disk+shared "
      f"({f(R('S5', 'dep1', 'combined', 'build_s'), 's')}) than with disk alone ({f(R('S5', 'dep1', 'disk-cache', 'build_s'), 's')}). "
      f"Both rebuilt the same {R('S5', 'dep1', 'disk-cache', 'executed'):.0f} actions, and disk+shared also uploaded them. "
      f"The savings start with the next build of that bump.")
    w("")

    # Variance
    w("## Variance")
    w("")
    noisy = []
    for rid, *_ in ROWS:
        for s in ORDER:
            for key in ("job_s", "build_s"):
                c = table[rid][s].get(key)
                if c and c["min"] > 0 and c["max"] / c["min"] >= 1.5:
                    noisy.append(f"{rid} {SHORT[s]} {key.replace('_s', '')}: {f(c['min'], 's')}-{f(c['max'], 's')}")
    w("Cells where the slowest trial took at least 1.5x the fastest:")
    w("")
    w("\n".join(f"- {x}" for x in noisy) if noisy else "- none")
    w("")
    fetch = {s: stat([job_metrics(r)["fetch_s"] for r in runs if r["strategy"] == s]) for s in ORDER}
    w("Every job also runs `bazel fetch //...` before the build, the same way for every strategy. "
      "setup-bazel's repository cache did not save in this repository, so each job fetched toolchains and crates: "
      "median " + ", ".join(f"{SHORT[s]} {f(fetch[s]['median'], 's')}" for s in ORDER if fetch[s]) +
      f" (range {rng([x for s in ORDER if fetch[s] for x in fetch[s]['values']], 's', 0)} across all jobs)"
      ". That time is in every job wall time and is not a cache-strategy effect. Its spread is larger than most "
      "differences between the cached strategies, so compare those with the build step or the job time without the "
      "fetch step. "
      "Runners landed in several Azure regions (see Method), which adds latency variance for the shared cache.")
    w("")

    # Cost
    w("## Cost: runner minutes per 100 agent sessions")
    w("")
    w(f"One agent session = one CI job. GitHub bills private repositories per job, rounding each job up to the next "
      f"minute. The benchmark ran on public-repository `ubuntu-latest` runners (4 vCPU, 16 GB), which are free; the "
      f"private-repository runner with the same size is the {PRICE['label']} at ${PRICE['usd_per_min']:.3f}/min "
      f"(SKU `{PRICE['sku']}`, [GitHub pricing]({PRICE['url']}), fetched {PRICE['fetched']}; runner sizes: "
      f"[reference]({RUNNER_DOC})). Private `ubuntu-latest` is 2 vCPU; it was not measured. "
      f"Mean billed minutes per job over all trials; the cache server's cost is not included.")
    w("")
    w("| Jobs | no cache | disk | disk+shared | saved per 100 vs. no cache | saved per 100 vs. disk | $ per 100 vs. disk |")
    w("|---|---|---|---|---|---|---|")
    groups = [
        ("S1 agents (4 roles)", [k for k in rs if k[0] == "S1"]),
        ("S2 chained agents (3 roles)", [k for k in rs if k[0] == "S2"]),
        ("S3 second PR (pr2)", [("S3", "pr2-planner")]),
        ("S5 builds after a bump (rerun, sibling)", [("S5", "dep1-rerun"), ("S5", "dep2")]),
        ("All measured jobs, equal weight", [k for k in rs if k[0] != "S4"] + [("S4", "warm0"), ("S4", "warm3")]),
    ]
    cost = {}
    for label, keys in groups:
        mean = {}
        for s in ("no-cache", "disk-cache", "combined"):
            vals = [j["billed_min"] for k in keys for j in [job_metrics(r) for r in runs
                    if (r["scenario"], r["role"]) == k and r["strategy"] == s]]
            mean[s] = statistics.fmean(vals) if vals else None
        vs_none = 100 * (mean["no-cache"] - mean["combined"]) if mean["combined"] is not None else None
        vs_disk = 100 * (mean["disk-cache"] - mean["combined"]) if mean["combined"] is not None else None
        cost[label] = (mean, vs_none, vs_disk)
        w(f"| {label} | {f(mean['no-cache'], 'min', 2)} | {f(mean['disk-cache'], 'min', 2)} | {f(mean['combined'], 'min', 2)} | "
          f"{f(vs_none, 'min', 0)} | {f(vs_disk, 'min', 0)} | {usd(vs_disk * PRICE['usd_per_min'])} |")
    w("")
    s5 = cost["S5 builds after a bump (rerun, sibling)"]
    al = cost["All measured jobs, equal weight"]
    w(f"**Cost line:** per 100 agent sessions that rebuild after a dependency bump, the shared cache next to the disk cache "
      f"saves {f(s5[2], 'runner-minutes', 0)} vs. the disk cache alone ({usd(s5[2] * PRICE['usd_per_min'])} at "
      f"${PRICE['usd_per_min']:.3f}/min) and {f(s5[1], 'runner-minutes', 0)} vs. no cache "
      f"({usd(s5[1] * PRICE['usd_per_min'])}). Across all measured job types weighted equally: {f(al[2], 'min', 0)} vs. disk cache, "
      f"{f(al[1], 'min', 0)} vs. no cache. A negative number means disk+shared used more minutes.")
    w("")

    # Method
    w("## Method")
    w("")
    vm = Counter(r["runner"].get("vm_size") for r in runs)
    loc = Counter(r["runner"].get("location") for r in runs)
    nproc = Counter(r["runner"].get("nproc") for r in runs)
    w(f"- **Runners:** GitHub-hosted `ubuntu-latest` on a public repository. vCPUs: "
      + ", ".join(f"{k} ({v} jobs)" for k, v in nproc.most_common()) + ". VM sizes: "
      + ", ".join(f"`{k}` ({v})" if k else f"unknown, IMDS did not answer ({v})" for k, v in vm.most_common()) + ". Azure regions: "
      + ", ".join(f"{k} ({v})" if k else f"unknown ({v})" for k, v in loc.most_common()) + ".")
    w("- **Cache server:** NativeLink `v1.9.1` (`ghcr.io/tracemachina/nativelink:v1.9.1@sha256:47bcb8ea…`), one Fly.io "
      "`shared-cpu-1x` machine with 1 GB of memory in `iad` (`deploy/fly.toml`), filesystem fast tier on a volume, R2 slow "
      "tier (`deploy/config/cache.json5`), mTLS. Server-side compression enabled (`remote_cache_compression: true`).")
    w("- **Client:** Bazel 9.3.3 (`.bazelversion`), `TraceMachina/nativelink-action@e51b024`, "
      "`bazel-contrib/setup-bazel@f34d6a05` (0.19.2), `--jobs=64` on every strategy.")
    w(f"- **Workspace:** [`nativelink-demo-rust`]({REPO}), 779 cacheable actions (Rust crates via rules_rust). "
      "Workflow: `.github/workflows/bench.yml`. Each job's commit SHA is in the run list below.")
    w("- **Isolation:** each trial uses a fresh namespace, added to every action key with "
      "`--remote_default_exec_properties=bench-namespace=<ns>` and used as the disk-cache name. Only one shared-cache "
      "lane talks to the server at a time (file lock in `run.py`). Queue time is recorded separately and excluded.")
    w("- **Measurement sources:** Actions API (job and step times), job log (disk-cache restore and save, archive size), "
      "BEP `BuildMetrics` (`actionSummary.runnerCount`, `timingMetrics.cpuTimeInMs`), Bazel JSON profile (cache lookup "
      "latency), `/proc/net/dev` (bytes per step). Details: `bench/README.md`.")
    per = Counter(r["session"] for r in runs)
    w(f"- **Sessions:** " + ", ".join(f"{k}: {v} measured jobs" for k, v in sorted(per.items())) +
      ". p7 ran disk+shared in S4 after the template decision; everything else is p6"
      f". Sessions p4 and p5 are excluded (they overlapped on the server). Superseded re-dispatches dropped: {superseded}.")
    w("")
    w("### Reproduce")
    w("")
    w("```sh")
    w("python3 bench/run.py --session p6 --trials 3 --plan no-cache=S1,S2,S3,S4,S5 disk-cache=S1,S2,S3,S4,S5 \\")
    w("    nativelink=S1,S2,S3,S4,S5 nativelink-zstd=S1,S2,S3,S5 combined=S1,S2,S3,S5")
    w("python3 bench/run.py --session p7 --trials 3 --plan combined=S4")
    w("python3 bench/collect.py --session p6 && python3 bench/collect.py --session p7")
    w("python3 bench/report.py")
    w("```")
    w("")
    w("To check one number: find its scenario, job and strategy in the run list, open the runs, and read the same field "
      "from `bench/results/<run-id>.json` or from the run's `bench-raw` artifact (30-day retention).")
    w("")
    w("<details><summary>Run list (every measured job)</summary>")
    w("")
    w("| Scenario | Job | Strategy | Session/trial | Run | Commit | Job s | Build s | Executed |")
    w("|---|---|---|---|---|---|---|---|---|")
    for r in sorted(runs, key=lambda r: (r["scenario"], r["role"], ORDER.index(r["strategy"]), r["session"], r["trial"])):
        j = job_metrics(r)
        w(f"| {r['scenario']} | {r['role']} | {SHORT[r['strategy']]} | {r['session']}/t{r['trial']} | {link(r['run_id'])} | "
          f"`{r['head_sha'][:7]}` | {j['job_s']:.0f} | {j['build_s']:.1f} | {j['executed']} |")
    w("")
    w("</details>")
    (HERE / "REPORT.md").write_text("\n".join(md) + "\n")
    return md, cost, sha


# ---------------------------------------------------------------- chart

CHART = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>All Configurations</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Schibsted+Grotesk:wght@400..900&family=Martian+Mono:wght@400;600&display=swap">
<style>
:root{--bg:#FAFAF7;--fg:#0A0A0A;--fg2:#5E5E5A;--grid:#E5E3DE;--s1:#D6D3CC;--s2:#9A9A93;--s3:#E8A49B;--s4:#8F2A22;--s5:#DC3F33}
body{margin:0;background:var(--bg);color:var(--fg);font:18px/1.4 'Schibsted Grotesk',Arial,sans-serif}
main{max-width:1400px;margin:0 auto;padding:24px 16px}
h1{font-size:30px;margin:0 0 6px}p{margin:4px 0;color:var(--fg2)}
.controls{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}
button{font:inherit;font-size:16px;padding:6px 14px;border-radius:6px;border:1px solid var(--grid);background:var(--bg);color:var(--fg);cursor:pointer}
button[aria-pressed=true]{background:var(--fg);color:var(--bg);border-color:var(--fg)}
svg text{font-family:'Schibsted Grotesk',Arial,sans-serif}
.legend{display:flex;gap:18px;flex-wrap:wrap;margin:8px 0 4px;font-size:17px}
.legend span{display:inline-flex;align-items:center;gap:6px}.sw{width:14px;height:14px;border-radius:3px;display:inline-block}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(400px,1fr));gap:20px;margin-top:8px}
.panel h2{font-size:20px;margin:0}.panel p{font-size:14px;min-height:4.2em}
svg{width:100%;height:auto;overflow:visible}
svg text{fill:var(--fg2);font-size:13px}svg .val{fill:var(--fg);font-size:13px;font-weight:600}
#tip{position:fixed;pointer-events:none;background:var(--bg);color:var(--fg);border:1px solid var(--grid);border-radius:6px;padding:8px 10px;font-size:15px;display:none;box-shadow:0 2px 8px #0003}
table{border-collapse:collapse;font-size:15px;margin-top:16px;width:100%}td,th{border-bottom:1px solid var(--grid);padding:4px 8px;text-align:right}td:first-child,th:first-child{text-align:left}
.note{font-size:14px;margin-top:16px}
@media (max-width:480px){.grid{grid-template-columns:1fr}}
</style></head><body><main>
<p style="font:13px 'Martian Mono',monospace;letter-spacing:.06em;text-transform:uppercase;margin-bottom:18px"><a href="index.html" style="color:var(--fg2)">← Results</a></p>
<h1>Shared NativeLink cache vs. Bazel disk cache</h1>
<p>Seconds. Median of n trials per bar; whiskers span the slowest and fastest of 3 trials. Hover a bar for values.</p>
<div class="controls" role="group" aria-label="Metric">
<button data-m="build_s" aria-pressed="true">Build step</button>
<button data-m="job_nofetch_s" aria-pressed="false">Job wall time without fetch step</button>
<button data-m="job_s" aria-pressed="false">Job wall time</button>
<button id="tbl" aria-pressed="false">Table</button>
</div>
<div class="legend" id="legend"></div>
<div class="grid" id="grid"></div>
<div id="table" hidden></div>
<p class="note">No-cache bars are cut at the top of each panel (marked ≈) so the cached strategies stay readable; their value is printed on the bar. Every job also runs an identical <code>bazel fetch</code> step (__FETCH__); its spread is larger than most differences between cached strategies, so the other two views remove it. Source: bench/REPORT.md, generated by bench/report.py from bench/results/*.json at commit __SHA__.</p>
<div id="tip" role="tooltip"></div>
</main>
<script>
const D=__DATA__;
const S=D.order, C=s=>`var(--s${S.indexOf(s)+1})`;
let metric='build_s';
const fmt=v=>v==null?'-':v===0?'0':(v>=10?Math.round(v).toLocaleString():v.toFixed(1));
const nice=m=>{const e=Math.pow(10,Math.floor(Math.log10(m))),f=m/e,st=(f<=1.5?0.25:f<=3?0.5:f<=6?1:2)*e;return [st,Math.ceil(m/st)*st]};
document.getElementById('legend').innerHTML=S.map(s=>`<span><i class="sw" style="background:${C(s)}"></i>${D.label[s]}</span>`).join('');
const tip=document.getElementById('tip');
function panel(row){
  const W=440,H=310,L=46,B=36,T=34,cells=S.map(s=>[s,D.rows[row].cells[s]?.[metric]]);
  const cached=cells.filter(([s,c])=>c&&s!=='no-cache');
  const [step,top]=nice(Math.max(...cached.map(([,c])=>c.max))*1.12||1);
  const y=v=>T+(H-T-B)*(1-Math.min(v,top)/top), bw=(W-L-10)/S.length, inner=bw-8;
  let g='';
  for(let v=0;v<=top+1e-9;v+=step){const yy=y(v);g+=`<line x1="${L}" x2="${W}" y1="${yy}" y2="${yy}" stroke="var(--grid)"/><text x="${L-6}" y="${yy+4}" text-anchor="end">${v===0?'0':Number.isInteger(v)?fmt(v):v.toFixed(1)}</text>`}
  cells.forEach(([s,c],i)=>{const x=L+6+i*bw;
    if(!c){g+=`<text x="${x+inner/2}" y="${H-B-6}" text-anchor="middle">not run</text>`;return}
    const cut=c.median>top, yt=y(c.median), h=H-B-yt;
    g+=`<g class="bar" data-s="${s}" data-row="${row}"><rect x="${x-3}" y="${T}" width="${inner+6}" height="${H-B-T}" fill="transparent"/>`+
       `<path d="M${x},${H-B} V${yt+4} q0,-4 4,-4 h${inner-8} q4,0 4,4 V${H-B} Z" fill="${C(s)}"/>`;
    if(cut){g+=`<path d="M${x-2},${T+14} l${inner/3},-6 l${inner/3},6 l${inner/3+4},-6" stroke="var(--bg)" stroke-width="5" fill="none"/>`+
       `<text class="val" x="${x+inner/2}" y="${T-6}" text-anchor="middle">≈${fmt(c.median)}</text>`}
    else{const y1=y(c.max),y0=y(c.min),cx=x+inner/2;
       g+=`<line x1="${cx}" x2="${cx}" y1="${y1}" y2="${y0}" stroke="var(--fg)" stroke-width="2"/><line x1="${cx-6}" x2="${cx+6}" y1="${y1}" y2="${y1}" stroke="var(--fg)" stroke-width="2"/><line x1="${cx-6}" x2="${cx+6}" y1="${y0}" y2="${y0}" stroke="var(--fg)" stroke-width="2"/>`+
       `<text class="val" x="${x+inner/2}" y="${y1-6}" text-anchor="middle">${fmt(c.median)}</text>`}
    g+=`<text x="${x+inner/2}" y="${H-B+18}" text-anchor="middle">${D.short[s]}</text></g>`});
  return `<section class="panel"><h2>${D.rows[row].title}</h2><p>${D.rows[row].text}</p><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${row} ${({job_s:'job wall time',job_nofetch_s:'job wall time without fetch',build_s:'build step'})[metric]} in seconds by strategy">${g}<line x1="${L}" x2="${W}" y1="${H-B}" y2="${H-B}" stroke="var(--fg2)"/></svg></section>`}
function table(){let h=`<table><tr><th>Scenario</th>${S.map(s=>`<th>${D.short[s]}</th>`).join('')}</tr>`;
  for(const r in D.rows)h+=`<tr><td>${r}</td>${S.map(s=>{const c=D.rows[r].cells[s]?.[metric];return `<td>${c?`${fmt(c.median)} [${fmt(c.min)}–${fmt(c.max)}] n=${c.n}`:'not run'}</td>`}).join('')}</tr>`;
  return h+'</table>'}
function draw(){document.getElementById('grid').innerHTML=Object.keys(D.rows).map(panel).join('');document.getElementById('table').innerHTML=table();
  document.querySelectorAll('.bar').forEach(b=>{b.addEventListener('mousemove',e=>{const c=D.rows[b.dataset.row].cells[b.dataset.s][metric];
    tip.innerHTML=`<b>${D.label[b.dataset.s]}</b><br>${b.dataset.row}: median ${fmt(c.median)} s<br>min–max ${fmt(c.min)}–${fmt(c.max)} s · n=${c.n}`;
    tip.style.display='block';tip.style.left=Math.min(e.clientX+14,innerWidth-260)+'px';tip.style.top=(e.clientY+14)+'px'});
    b.addEventListener('mouseleave',()=>tip.style.display='none')})}
document.querySelectorAll('button[data-m]').forEach(b=>b.onclick=()=>{metric=b.dataset.m;document.querySelectorAll('button[data-m]').forEach(x=>x.setAttribute('aria-pressed',x===b));draw()});
document.getElementById('tbl').onclick=e=>{const t=document.getElementById('table');t.hidden=!t.hidden;e.target.setAttribute('aria-pressed',!t.hidden)};
draw();
</script></body></html>
"""


def write_chart(table, runs):
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE, capture_output=True, text=True).stdout.strip()
    data = {"order": ORDER, "label": LABEL, "short": SHORT, "rows": {}}
    for rid, *_ in ROWS:
        cells = {}
        for s in ORDER:
            c = {m: table[rid][s].get(m) for m in ("job_s", "job_nofetch_s", "build_s")}
            if c["job_s"]:
                cells[s] = {m: {k: round(v[k], 2) for k in ("median", "min", "max")} | {"n": v["n"]} for m, v in c.items()}
        data["rows"][rid] = {"title": html.escape(f"{rid}: {TITLE[rid]}"), "text": html.escape(ROW_TEXT[rid].replace("`", "")), "cells": cells}
    fx = [job_metrics(r)["fetch_s"] for r in runs if job_metrics(r)["fetch_s"] is not None]
    out = CHART.replace("__DATA__", json.dumps(data)).replace("__SHA__", sha).replace("__FETCH__", rng(fx, "s", 0).replace("-", "–"))
    (HERE / "chart.html").write_text(out)


# ---------------------------------------------------------------- public page

GH = "https://github.com/devarispbrown/nativelink-shared-cache/blob/main"
SITE_CSS = """
.hero{margin:18px 0 8px;font-size:22px;color:var(--fg);max-width:1100px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:16px;margin:20px 0 28px}
.tile{border:1px solid var(--grid);border-radius:10px;padding:16px 18px}
.tile .k{font-size:15px;color:var(--fg2)}.tile .v{font-size:40px;font-weight:700;color:var(--fg);line-height:1.15;margin:6px 0 2px}
.tile .v small{font-size:20px;font-weight:600;color:var(--fg2)}.tile .d{font-size:15px;color:var(--fg2)}
section.block{margin:44px 0 0}section.block h2{font-size:26px;margin:0 0 10px}
section.block li{margin:8px 0;color:var(--fg)}section.block p{color:var(--fg)}
code{font-size:.9em}a{color:var(--s1)}
"""


def md_inline(text):
    import re
    t = html.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`(.+?)`", r"<code>\1</code>", t)
    t = re.sub(r"\[(.+?)\]\((.+?)\)", r'<a href="\2">\1</a>', t)
    return t


FOLLOW = [("S5", "dep1-rerun"), ("S5", "dep2")]


def breakeven(rs, metric="build_s", draws=5000, seed=7):
    """Share of jobs that must follow a dependency change for "after" to be faster on average.

    gain = mean change over follow-up jobs (rerun, other branch); other = mean change over every
    other measured job type, equal weight. Break-even share p solves p*gain + (1-p)*other = 0.
    Range: bootstrap, resampling each cell's trials with replacement (p10-p90 of 5,000 draws)."""
    keys = [k for k in rs if "combined" in rs[k] and "disk-cache" in rs[k]]

    def calc(pick):
        ch = {k: statistics.median(pick(rs[k]["combined"][metric]["values"])) -
                 statistics.median(pick(rs[k]["disk-cache"][metric]["values"])) for k in keys}
        gain = statistics.fmean(ch[k] for k in FOLLOW)
        other = statistics.fmean(v for k, v in ch.items() if k not in FOLLOW)
        return gain, other, (other / (other - gain) if other > 0 else 0.0)

    gain, other, p = calc(lambda v: v)
    rnd = random.Random(seed)
    ps = sorted(calc(lambda v: [rnd.choice(v) for _ in v])[2] for _ in range(draws))
    return {"gain": gain, "other": other, "p": p, "lo": ps[int(0.1 * draws)], "hi": ps[int(0.9 * draws)],
            "n_other": len(keys) - len(FOLLOW)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", nargs="+", default=["p6", "p7"])
    a = ap.parse_args()
    runs, superseded, table, rs = build(a.sessions)
    md, cost, sha = write_report(a.sessions, runs, superseded, table, rs)
    write_chart(table, runs)
    import site_gen
    site_gen.write_site(table, runs, rs, md, cost, sha)
    print(f"{len(runs)} jobs -> REPORT.md, chart.html, site/index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
