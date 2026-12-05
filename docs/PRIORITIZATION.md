# Prioritization

Two frameworks for two questions. MoSCoW sets what the prototype had to include. Kano sorts what goes in the free pull request receipt and what goes in the paid plan. Which product problem to work on at all was ranked with RICE in the proposal repository: [RICE.md](https://github.com/devarispbrown/nativelink-proposal/blob/main/RICE.md) (private).

## MoSCoW: prototype scope

The test for **Must** is the demo itself: a team goes from install to a green pull request with cache hits, and every number shown is measured.

| | Item | Status |
|---|---|---|
| **Must** | One NativeLink container as a shared cache, with auth that works from GitHub-hosted runners | Done: mTLS on Fly.io ([deploy/](../deploy/README.md)) |
| | The App opens one setup pull request that uses `nativelink-action`, not a fork | Done ([app/](../app/README.md), [templates/](../templates/)) |
| | Fork pull requests build safely without secrets; no `pull_request_target` | Done ([PR #3](https://github.com/devarispbrown/nativelink-app-test/pull/3)) |
| | A receipt with measured numbers only | Done ([actions/receipt](../actions/receipt/src/receipt.mjs)) |
| | A benchmark against the free alternative, including where we lose | Done ([bench/REPORT.md](../bench/REPORT.md)) |
| **Should** | Connection test before the pull request opens | Done |
| | Copilot cloud agent setup steps | Done, on port 8443 ([docs/AGENTS.md](AGENTS.md)) |
| | Upstream patch so `cache_url` alone works in `nativelink-action` | Written, not yet opened upstream ([patches/](../patches/nativelink-action/PR.md)) |
| | Read-only cache listener for pull requests and agents | Not done; first roadmap item |
| **Could** | A live Copilot agent session in the benchmark | Not done; edits are scripted |
| | Receipt history across pull requests | Designed as a paid feature ([marketplace/PLANS.md](../marketplace/PLANS.md)) |
| | Hosting the App instead of running it with smee.io | Not done |
| **Won't** | GitLab, remote execution, multi-tenant hosting, billing, autoscaling, high availability | Out of scope for the single-container prototype |

## Kano: receipt features

Kano sorts features by how users react to having them or not. These classes are my judgment from building and using the receipt, not survey results. The first customer calls on the roadmap should test them.

| Feature | Kano class | Why | Plan |
|---|---|---|---|
| Correct hit rate from Bazel's own build events | Must-be | A wrong number ends trust in everything else | Free |
| No comment on fork pull requests; one comment, updated in place | Must-be | Noise or leaks would get the App uninstalled | Free |
| Actions executed vs. cached, split by disk and shared cache | Performance | More detail makes the hit rate believable | Free |
| Measured wall time vs. the last cold build | Performance | The number a team repeats to its manager; never estimated | Free |
| Hit-rate and time trend across pull requests | Attractive | Shows the cache paying off over weeks | Paid self-serve |
| Why a cache missed (which input changed) | Attractive | Turns a miss into a fix; needs execution logs | Paid self-serve, later |
| Builds started by agents vs. people | Attractive | Answers the agent question without telemetry | Paid self-serve |
| Estimated CPU or dollars saved | Reverse | Estimates invite argument; removed on 2026-12-02 for a measured time | Not shipped |
| Organization dashboards, SSO | Outside the receipt | Enterprise features; not rebuilt for free | Enterprise |
