#!/usr/bin/env python3
"""Pull every number for a bench run from GitHub into bench/results/<run-id>.json.

  python3 bench/collect.py --session p4          # every run in bench/state/p4.json
  python3 bench/collect.py --run 46953434609     # one run (no registry metadata)

Sources, per run (nothing is typed in by hand):
  - Actions API: run and job timestamps (queue time, job and step durations)
  - the job log (timestamped lines): setup-bazel's disk-cache restore and save
    groups, the restored key, and actions/cache's reported archive size
  - the run's `bench-raw` artifact, written by bench.yml:
      net.txt          /proc/net/dev byte counters at fixed points in the job
      runner.txt       nproc, memory, Azure region and VM size
      bep-metrics.json BEP BuildMetrics (actionSummary.runnerCount, timingMetrics)
      profile.json.gz  Bazel JSON trace profile (--noslim_profile)
  - bench/state/<session>.json: which scenario/role/trial each run was, and the
    disk-cache entries recorded before deletion (archive size from the API)
Existing result files are kept; pass --force to rebuild them.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import re
import statistics
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "devarispbrown/nativelink-demo-rust"
SCHEMA = 1


def gh_json(path: str):
    return json.loads(subprocess.run(["gh", "api", path], check=True, text=True, capture_output=True).stdout)


def gh_bytes(path: str) -> bytes:
    return subprocess.run(["gh", "api", path], check=True, capture_output=True).stdout


def ts(s: str | None) -> float | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None


def secs(a: str | None, b: str | None) -> float | None:
    return None if not (a and b) else round(ts(b) - ts(a), 3)


# --- BEP -------------------------------------------------------------------
NOT_ACTIONS = {"total", "internal"}


def bep_summary(text: str) -> dict:
    metrics = None
    for line in text.splitlines():
        if line.strip():
            ev = json.loads(line)
            if "buildMetrics" in ev:
                metrics = ev["buildMetrics"]
    if metrics is None:
        raise ValueError("no BuildMetrics event")
    runners = {r["name"]: int(r.get("count", 0)) for r in metrics.get("actionSummary", {}).get("runnerCount", [])}
    cacheable = sum(c for n, c in runners.items() if n not in NOT_ACTIONS)
    remote_hits = runners.get("remote cache hit", 0)
    disk_hits = runners.get("disk cache hit", 0)
    return {
        "runner_count": runners,
        "actions_cacheable": cacheable,
        "remote_cache_hits": remote_hits,
        "disk_cache_hits": disk_hits,
        "actions_executed": cacheable - remote_hits - disk_hits,
        "hit_rate": round((remote_hits + disk_hits) / cacheable, 4) if cacheable else None,
        "bazel_wall_ms": int(metrics.get("timingMetrics", {}).get("wallTimeInMs", 0)) or None,
        "bazel_cpu_ms": int(metrics.get("timingMetrics", {}).get("cpuTimeInMs", 0)) or None,
    }


# --- profile -----------------------------------------------------------------
def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 3)


def profile_summary(raw: bytes) -> dict:
    """Durations (ms) of cache lookups and downloads from the JSON trace.
    `check cache hit` (category `remote action cache check`) is one action-cache
    lookup per action; with --disk_cache only it is a local lookup.
    `Remote.download` is one fetch of an action's outputs from the remote cache."""
    trace = json.loads(gzip.decompress(raw))
    events = trace["traceEvents"] if isinstance(trace, dict) else trace
    check, download, upload = [], [], []
    for e in events:
        if e.get("ph") != "X" or "dur" not in e:
            continue
        ms = e["dur"] / 1000.0
        if e.get("cat") == "remote action cache check" and e.get("name") == "check cache hit":
            check.append(ms)
        elif e.get("name") == "Remote.download":
            download.append(ms)
        elif e.get("cat") == "Remote execution upload time":
            upload.append(ms)

    def stats(v):
        return {"n": len(v), "p50_ms": pct(v, 0.5), "p95_ms": pct(v, 0.95), "sum_ms": round(sum(v), 1)}

    return {"cache_check": stats(check), "remote_download": stats(download), "remote_upload": stats(upload)}


# --- net.txt -------------------------------------------------------------------
def net_summary(text: str) -> dict:
    pts, extra = {}, {}
    for line in text.splitlines():
        f = line.split()
        if len(f) == 4:
            pts[f[0]] = (float(f[1]), int(f[2]), int(f[3]))
        elif len(f) == 2:
            extra[f[0]] = int(f[1])

    def delta(a, b):
        if a in pts and b in pts:
            return {"rx_bytes": pts[b][1] - pts[a][1], "tx_bytes": pts[b][2] - pts[a][2],
                    "seconds": round(pts[b][0] - pts[a][0], 3)}
        return None

    return {
        "setup": delta("pre-setup", "post-setup"),      # bazelisk + repository cache + disk cache restore
        "fetch": delta("post-setup", "post-fetch"),     # external repositories + nativelink setup steps
        "build": delta("post-fetch", "post-build"),     # bazel test //...: cache traffic
        "disk_cache_bytes_after_restore": extra.get("disk-cache-bytes-after-restore"),
        "disk_cache_bytes_after_build": extra.get("disk-cache-bytes-after-build"),
    }


# --- job log -------------------------------------------------------------------
LOG_TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z) (.*)$")


def log_summary(text: str) -> dict:
    """setup-bazel logs each cache inside a group: `Restore cache for <name>` and
    `Save cache for <name>`. The group's span is the restore or save time."""
    lines = []
    for raw in text.splitlines():
        m = LOG_TS.match(raw.lstrip("\ufeff"))
        if m:
            lines.append((ts(m.group(1)), m.group(2)))
    out = {"disk_restore": None, "disk_save": None, "restored_key": None, "restore_exact": None,
           "restore_archive_bytes": None, "save_archive_bytes": None}

    def span(start_pat: str):
        for i, (t, msg) in enumerate(lines):
            if re.search(start_pat, msg):
                for t2, msg2 in lines[i + 1:]:
                    if msg2.startswith("##[endgroup]") or msg2.startswith("##[group]"):
                        return i, round(t2 - t, 3)
                return i, None
        return None, None

    i, s = span(r"##\[group\]Restore cache for disk-bench-")
    if i is not None:
        out["disk_restore"] = {"seconds": s}
        for _, msg in lines[i:i + 200]:
            if m := re.search(r"Cache Size: ~\d+ MB \((\d+) B\)", msg):
                out["restore_archive_bytes"] = int(m.group(1))
            if m := re.search(r"Successfully restored cache from (\S+)", msg):
                out["restored_key"] = m.group(1)
            if "Failed to restore" in msg:
                out["restored_key"] = None
            if msg.startswith("##[endgroup]"):
                break
    i, s = span(r"##\[group\]Save cache for disk-bench-")
    if i is not None:
        out["disk_save"] = {"seconds": s}
        for _, msg in lines[i:i + 200]:
            if m := re.search(r"Cache Size: ~\d+ MB \((\d+) B\)", msg):
                out["save_archive_bytes"] = int(m.group(1))
            if msg.startswith("##[endgroup]"):
                break
    return out


# --- per run -------------------------------------------------------------------
# Phase durations come from the job's own clock (net.txt timestamps), not the
# Actions API: the API's step `completed_at` is sometimes null.


def collect(run_id: int, meta: dict, caches: list[dict]) -> dict:
    run = gh_json(f"repos/{REPO}/actions/runs/{run_id}")
    jobs = gh_json(f"repos/{REPO}/actions/runs/{run_id}/jobs")["jobs"]
    if len(jobs) != 1:
        raise ValueError(f"expected 1 job, got {len(jobs)}")
    job = jobs[0]

    arts = gh_json(f"repos/{REPO}/actions/runs/{run_id}/artifacts")["artifacts"]
    art = next(a for a in arts if a["name"] == "bench-raw")
    z = zipfile.ZipFile(io.BytesIO(gh_bytes(f"repos/{REPO}/actions/artifacts/{art['id']}/zip")))
    names = set(z.namelist())

    def read(n):
        return z.read(n) if n in names else None

    runner = dict(l.split("=", 1) for l in read("runner.txt").decode().splitlines() if "=" in l)
    imds = json.loads(runner.get("imds", "null") or "null")
    logtext = gh_bytes(f"repos/{REPO}/actions/jobs/{job['id']}/logs").decode("utf-8", "replace")
    lg = log_summary(logtext)

    net = net_summary(read("net.txt").decode())
    key = lg["restored_key"]
    restored_entry = next((c for c in caches if c["key"] == key), None) if key else None

    return {
        "schema": SCHEMA,
        "run_id": run_id,
        "run_url": run["html_url"],
        "head_sha": run["head_sha"],
        "conclusion": run["conclusion"],
        **{k: meta.get(k) for k in ("session", "trial", "strategy", "scenario", "role", "measured", "namespace", "ref", "label")},
        "runner": {"nproc": int(runner["nproc"]), "mem_gb": int(runner["mem_gb"]),
                   "location": (imds or {}).get("location"), "vm_size": (imds or {}).get("vmSize"),
                   "name": job.get("runner_name")},
        "time_s": {
            "queue": secs(job["created_at"], job["started_at"]),
            "job": secs(job["started_at"], job["completed_at"]),
            "step_setup": (net["setup"] or {}).get("seconds"),
            "step_fetch": (net["fetch"] or {}).get("seconds"),
            "step_build": (net["build"] or {}).get("seconds"),
            "disk_cache_restore": (lg["disk_restore"] or {}).get("seconds"),
            "disk_cache_save": (lg["disk_save"] or {}).get("seconds"),
        },
        "disk_cache": {
            "restored_key": key,
            "restore_archive_bytes": lg["restore_archive_bytes"],
            "restore_archive_bytes_api": restored_entry["size_in_bytes"] if restored_entry else None,
            "save_archive_bytes": lg["save_archive_bytes"],
        },
        "net": net,
        "bep": bep_summary(read("bep-metrics.json").decode()) if read("bep-metrics.json") else None,
        "profile": profile_summary(read("profile.json.gz")) if read("profile.json.gz") else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--session")
    g.add_argument("--run", type=int, nargs="+")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    outdir = HERE / "results"
    outdir.mkdir(exist_ok=True)
    if a.session:
        state = json.loads((HERE / "state" / f"{a.session}.json").read_text())
        todo = [(r["run_id"], r) for r in state["runs"] if r.get("conclusion") == "success"]
        caches = state.get("caches", [])
    else:
        todo, caches = [(rid, {}) for rid in a.run], []

    failed = 0
    for rid, meta in todo:
        path = outdir / f"{rid}.json"
        if path.exists() and not a.force:
            continue
        try:
            res = collect(rid, meta, caches)
        except Exception as e:
            failed += 1
            import traceback; traceback.print_exc()
            continue
        path.write_text(json.dumps(res, indent=2) + "\n")
        print(f"{rid}: {res.get('label') or ''} build {res['time_s']['step_build']} s")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
