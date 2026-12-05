# nativelink-action patches

## nativelink-action-self-hosted-cache-url.patch

A two-commit series (`git format-patch e51b024..HEAD`); apply with `git am`.

- **Fork branch:** [`devarispbrown/nativelink-action:feat/self-hosted-without-api-key`](https://github.com/devarispbrown/nativelink-action/tree/feat/self-hosted-without-api-key):
  1. `984f9c4` Format README with prettier (formatter output only; upstream `main` is not prettier-clean)
  2. `8699bda` Allow self-hosted use with only cache_url

  Both SSH-signed; GitHub reports both verified. No co-author trailers.
- **Upstream PR:** not opened. Draft text: [`PR.md`](PR.md).
- **Applies to:** TraceMachina/nativelink-action `e51b024` (checked with `git am` on a clean worktree).
- **License:** BSL 1.1, per TraceMachina/nativelink-action `LICENSE` at `e51b024` (its `package.json` says `FSL-1.1-Apache-2.0`; the `LICENSE` file governs).
- **What it does:** with `cache_url`, `account` and `prefix` are optional and `api_key` is needed only for servers with API keys. Header, BES, and results-URL lines are written only when their values exist. Logs a hint when no API key header is sent; skips attribution with a warning when no build events are sent. Includes rebuilt `dist/`.
- **Tests:** 10 new cases; suite 59/59. 6 of the new cases fail on `main`'s `src/main.ts`; 4 are regression guards. Lint: same 12 pre-existing warnings, none new.
- **Review:** revised after a CTO/CPO review (2026-12-02): no-API-key hint for deployments that issue keys, attribution guard, README/`action.yml` wording for Enterprise users, README reflow split into its own commit.
- **Upstream CI preview:** the lint job's pre-commit hooks rerun `pnpm format:write`, `pnpm test` + `pnpm coverage`, and `pnpm package`; rerun locally, none changed a file. `git diff --check` is clean.
