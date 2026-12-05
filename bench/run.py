#!/usr/bin/env python3
"""Orchestrator: create branches in nativelink-demo-rust, dispatch
.github/workflows/bench.yml once per build, wait, and record which run is
which in bench/state/<session>.json. It measures nothing itself; collect.py
reads every number from GitHub afterwards.

  python3 bench/run.py --session p6 [--trials 3] [--strategies ...] [--scenarios ...]

Per trial and strategy: one fresh namespace and one cold `prep` build on
main (skipped for no-cache). Every scenario then starts from that warm main.
Scenarios cannot hit each other's outputs because each one sets the edited
crates' REVISION constant to its own value (S1=1, S2=2, S3=3, S4 history
40+h); S5 changes Cargo.lock instead.

  S1 warm parallel   4 agent branches off main, in parallel, one crate each
  S2 chained agents  agent1 -> agent2 -> agent3, each branched from the
                     previous agent's branch, run one after another
  S3 cross-branch    pr1 then pr2: two sibling branches with the same edit
  S4 bytes moved     one branch: warm0, three history commits (each changes a
                     BUILD file and telemetry), warm3
  S5 dependency bump dep1: branch with pin-project-lite 0.2.18 -> 0.2.19 in
                     Cargo.lock (39 crates depend on it, including polars and
                     tokio); dep1-rerun: same branch and commit again;
                     dep2: a sibling branch with the same bump

Lanes: one thread per strategy. Lanes that use the cache server (nativelink,
nativelink-zstd, combined) take a cross-process file lock for each prep and
each scenario, so only one of them loads the server at a time, also across
separate run.py processes. Every dispatch passes --jobs=64.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import re
import secrets
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "devarispbrown/nativelink-demo-rust"
LOCAL_REPO = Path.home() / "nativelink-takehome" / "nativelink-demo-rust"
WORKDIR = Path.home() / ".cache" / "nativelink-bench"
WORKFLOW = "bench.yml"
STRATEGIES = {"no-cache": "a", "disk-cache": "b", "nativelink": "c", "nativelink-zstd": "z", "combined": "d"}
USES_SERVER = {"nativelink", "nativelink-zstd", "combined"}
USES_DISK = {"disk-cache", "combined"}
SCENARIOS = ["S1", "S2", "S3", "S4", "S5"]
REV = {"S1": 1, "S2": 2, "S3": 3}
BUMP = ("pin-project-lite", "0.2.19")
POLL_SECONDS = 20
# Every lane gets the same --jobs, so --jobs is not a difference between strategies.
JOBS = "64"

_lock = threading.Lock()


def log(lane: str, msg: str) -> None:
    with _lock:
        print(f"{datetime.now().strftime('%H:%M:%S')} [{lane}] {msg}", flush=True)


TRANSIENT = ("TLS handshake timeout", "connection reset", "i/o timeout", "EOF", "502", "503", "504",
             "Could not resolve host", "timed out", "temporarily unavailable")


def sh(*args: str, cwd: Path | None = None) -> str:
    # gh, git and cargo over the network: retry transient failures (seen: TLS
    # handshake timeouts to api.github.com) instead of failing the scenario.
    for attempt in range(6):
        r = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
        if r.returncode == 0:
            return (r.stdout or "").strip()
        err = (r.stderr or "").strip()
        if attempt < 5 and args[0] in ("gh", "git", "cargo") and any(s in err for s in TRANSIENT):
            time.sleep(10 * (attempt + 1))
            continue
        raise RuntimeError(f"{' '.join(args)} failed ({r.returncode}): {err[-2000:]}")
    raise AssertionError("unreachable")


@contextmanager
def server_lock(strategy: str, lane: str):
    if strategy not in USES_SERVER:
        yield
        return
    WORKDIR.mkdir(parents=True, exist_ok=True)
    with open(WORKDIR / "server.lock", "w") as f:
        t0 = time.time()
        fcntl.flock(f, fcntl.LOCK_EX)
        if time.time() - t0 > 1:
            log(lane, f"waited {time.time() - t0:.0f} s for the server lock")
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


class Registry:
    """Run registry, one JSON file per session. Lists only grow."""

    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text()) if path.exists() else {}
        for k in ("runs", "caches", "complete", "trials"):
            self.data.setdefault(k, [])

    def add(self, kind: str, record: dict) -> None:
        with _lock:
            self.data[kind].append(record)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2) + "\n")
            tmp.replace(self.path)

    def done(self, trial: int, strategy: str, scenario: str) -> bool:
        return any((c["trial"], c["strategy"], c["scenario"]) == (trial, strategy, scenario) for c in self.data["complete"])

    def trial_ns(self, trial: int, strategy: str) -> str | None:
        """Namespace of a trial whose prep already succeeded (for resuming)."""
        for t in self.data["trials"]:
            if (t["trial"], t["strategy"]) == (trial, strategy):
                return t["namespace"]
        return None


class Lane:
    def __init__(self, strategy: str, session: str, reg: Registry, scenarios: list[str]):
        self.strategy = strategy
        self.session = session
        self.reg = reg
        self.scenarios = scenarios
        self.name = strategy
        self.cold = strategy == "no-cache"
        self.clone = WORKDIR / f"{session}-lane-{STRATEGIES[strategy]}"
        if not self.clone.exists():
            sh("git", "clone", "-q", str(LOCAL_REPO), str(self.clone))
            url = sh("git", "remote", "get-url", "origin", cwd=LOCAL_REPO)
            sh("git", "remote", "set-url", "origin", url, cwd=self.clone)
        sh("git", "fetch", "-q", "origin", "main", cwd=self.clone)
        self.base = sh("git", "rev-parse", "origin/main", cwd=self.clone)

    # -- git ---------------------------------------------------------------
    def set_revision(self, crate: str, rev: int) -> None:
        f = self.clone / "crates" / crate / "src" / "tuning.rs"
        text, n = re.subn(r"(?m)^pub const REVISION: u32 = \d+;$", f"pub const REVISION: u32 = {rev};", f.read_text())
        if n != 1:
            raise RuntimeError(f"no REVISION line in {f}")
        f.write_text(text)

    def branch(self, name: str, parent: str, edits: dict[str, int] | None = None,
               history: int | None = None, bump: bool = False) -> str:
        """Commit `edits` (crate -> REVISION), an optional BUILD-file history
        marker, and an optional Cargo.lock bump on top of `parent`; push as `name`."""
        c = self.clone
        sh("git", "checkout", "-q", "--detach", parent, cwd=c)
        msg = []
        for crate, rev in (edits or {}).items():
            self.set_revision(crate, rev)
            msg.append(f"{crate} REVISION={rev}")
        if history is not None:
            build = c / "crates" / "telemetry" / "BUILD.bazel"
            build.write_text(build.read_text() + f"# bench history {history}\n")
            msg.append(f"history {history}")
        if bump:
            sh("cargo", "update", "-q", "-p", BUMP[0], "--precise", BUMP[1], cwd=c / "third_party")
            msg.append(f"bump {BUMP[0]} to {BUMP[1]}")
        if msg:
            sh("git", "commit", "-q", "-am", "bench: " + ", ".join(msg), cwd=c)
        sha = sh("git", "rev-parse", "HEAD", cwd=c)
        sh("git", "push", "-q", "-f", "origin", f"{sha}:refs/heads/{name}", cwd=c)
        return sha

    # -- GitHub ------------------------------------------------------------
    def dispatch(self, ref: str, sha: str, ns: str, trial: int, scenario: str, role: str, measured: bool) -> dict:
        label = f"{self.session}/t{trial}/{self.strategy}/{scenario}/{role}/{ns}"
        sh("gh", "workflow", "run", WORKFLOW, "-R", REPO, "--ref", ref,
           "-f", f"strategy={self.strategy}", "-f", f"namespace={ns}", "-f", f"label={label}",
           "-f", f"jobs={JOBS}")
        title = f"bench {label}"
        for _ in range(60):
            time.sleep(5)
            runs = json.loads(sh("gh", "run", "list", "-R", REPO, "-w", WORKFLOW, "-e", "workflow_dispatch",
                                 "-L", "100", "--json", "databaseId,displayTitle"))
            hit = [r["databaseId"] for r in runs if r["displayTitle"] == title]
            if hit:
                log(self.name, f"dispatched {label} -> run {hit[0]}")
                return {"session": self.session, "trial": trial, "strategy": self.strategy, "scenario": scenario,
                        "role": role, "measured": measured, "namespace": ns, "ref": ref, "sha": sha,
                        "run_id": hit[0], "label": label, "dispatched_at": datetime.now(timezone.utc).isoformat()}
        raise RuntimeError(f"run for {label} did not appear")

    def wait(self, recs: list[dict]) -> None:
        pending = {r["run_id"]: r for r in recs}
        while pending:
            time.sleep(POLL_SECONDS)
            for rid in list(pending):
                run = json.loads(sh("gh", "api", f"repos/{REPO}/actions/runs/{rid}"))
                if run["status"] == "completed":
                    rec = pending.pop(rid)
                    rec["conclusion"] = run["conclusion"]
                    log(self.name, f"run {rid} {rec['role']}: {run['conclusion']}")
        for r in recs:
            self.reg.add("runs", r)
        for r in recs:
            if r["conclusion"] != "success":
                raise RuntimeError(f"run {r['run_id']} ({r['label']}) concluded {r['conclusion']}")

    def go(self, ref, sha, ns, trial, scenario, role, measured=True) -> dict:
        rec = self.dispatch(ref, sha, ns, trial, scenario, role, measured)
        self.wait([rec])
        return rec

    def snapshot_caches(self, ns: str, trial: int) -> None:
        """Record this namespace's disk-cache entries (collect.py reads their
        sizes), then delete them so they cannot be evicted mid-run or reused."""
        if self.strategy not in USES_DISK:
            return
        caches = json.loads(sh("gh", "api", "--paginate", f"repos/{REPO}/actions/caches?per_page=100",
                               "--jq", "[.actions_caches[]]"))
        mine = [c for c in caches if f"-disk-bench-{ns}-" in c["key"]]
        for c in mine:
            self.reg.add("caches", {"session": self.session, "trial": trial, "strategy": self.strategy,
                                    "namespace": ns, "id": c["id"], "key": c["key"], "ref": c["ref"],
                                    "size_in_bytes": c["size_in_bytes"], "created_at": c["created_at"]})
            sh("gh", "api", "-X", "DELETE", f"repos/{REPO}/actions/caches/{c['id']}")
        log(self.name, f"recorded and deleted {len(mine)} disk caches for {ns}")

    # -- scenarios -----------------------------------------------------------
    def scenario(self, trial: int, sc: str, ns: str) -> None:
        pre = f"bench/{ns}/{sc.lower()}"
        go = lambda ref, sha, role, measured=True: self.go(ref, sha, ns, trial, sc, role, measured)  # noqa: E731

        if sc == "S1":
            batch = []
            for crate in ["telemetry", "planner", "control", "api"]:
                sha = self.branch(f"{pre}/agent-{crate}", self.base, {crate: REV["S1"]})
                batch.append(self.dispatch(f"{pre}/agent-{crate}", sha, ns, trial, sc, f"agent-{crate}", True))
            self.wait(batch)
        elif sc == "S2":
            parent = self.base
            for i, crate in enumerate(["planner", "api", "telemetry"], start=1):
                parent = self.branch(f"{pre}/agent{i}", parent, {crate: REV["S2"]})
                go(f"{pre}/agent{i}", parent, f"agent{i}-{crate}")
        elif sc == "S3":
            for pr in ("pr1", "pr2"):
                sha = self.branch(f"{pre}/{pr}", self.base, {"planner": REV["S3"]})
                go(f"{pre}/{pr}", sha, f"{pr}-planner")
        elif sc == "S4":
            ref = f"{pre}/s4"
            sha = self.branch(ref, self.base)
            go(ref, sha, "warm0")
            for h in (1, 2, 3):
                sha = self.branch(ref, sha, {"telemetry": 40 + h}, history=h)
                if not self.cold:  # without a cache, history builds change nothing
                    go(ref, sha, f"history{h}", measured=False)
            go(ref, sha, "warm3")
        elif sc == "S5":
            sha = self.branch(f"{pre}/dep1", self.base, bump=True)
            go(f"{pre}/dep1", sha, "dep1")
            go(f"{pre}/dep1", sha, "dep1-rerun")
            sha2 = self.branch(f"{pre}/dep2", self.base, bump=True)
            go(f"{pre}/dep2", sha2, "dep2")

    def loop(self, trials: int, errors: list) -> None:
        for trial in range(1, trials + 1):
            todo = [sc for sc in self.scenarios if not self.reg.done(trial, self.strategy, sc)]
            if not todo:
                log(self.name, f"t{trial} already complete; skipping")
                continue
            ns = self.reg.trial_ns(trial, self.strategy)
            try:
                if ns is None:
                    ns = f"{self.session}-t{trial}-{STRATEGIES[self.strategy]}-{secrets.token_hex(2)}"
                    if not self.cold:
                        with server_lock(self.strategy, self.name):
                            log(self.name, f"t{trial} prep {ns}")
                            self.go("main", self.base, ns, trial, "prep", "prep", measured=False)
                    self.reg.add("trials", {"trial": trial, "strategy": self.strategy, "namespace": ns})
                for sc in todo:
                    with server_lock(self.strategy, self.name):
                        log(self.name, f"t{trial} {sc} start")
                        try:
                            self.scenario(trial, sc, ns)
                            self.reg.add("complete", {"trial": trial, "strategy": self.strategy,
                                                      "scenario": sc, "namespace": ns})
                        except Exception as e:  # keep the other scenarios going
                            errors.append((self.strategy, trial, sc, str(e)))
                            log(self.name, f"t{trial} {sc} FAILED: {e}")
            except Exception as e:
                errors.append((self.strategy, trial, "prep", str(e)))
                log(self.name, f"t{trial} prep FAILED: {e}")
                continue
            if all(self.reg.done(trial, self.strategy, sc) for sc in self.scenarios):
                self.snapshot_caches(ns, trial)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", required=True, help="short lowercase id, e.g. p6")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--plan", nargs="+", required=True,
                    help="strategy=S1,S2,... for each lane, e.g. no-cache=S1,S2 disk-cache=S1,S5")
    a = ap.parse_args()
    if not (a.session.isalnum() and a.session.islower()):
        ap.error("--session must be lowercase alphanumeric")
    plan = {}
    for item in a.plan:
        strat, _, scs = item.partition("=")
        if strat not in STRATEGIES or not scs or any(s not in SCENARIOS for s in scs.split(",")):
            ap.error(f"bad --plan item {item!r}")
        plan[strat] = scs.split(",")

    reg = Registry(HERE / "state" / f"{a.session}.json")
    WORKDIR.mkdir(parents=True, exist_ok=True)
    errors: list = []
    lanes = [Lane(s, a.session, reg, scs) for s, scs in plan.items()]
    threads = [threading.Thread(target=l.loop, args=(a.trials, errors), name=l.name) for l in lanes]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for e in errors:
        print("FAILED:", *e, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
