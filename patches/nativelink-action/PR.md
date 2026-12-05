# Draft pull request for TraceMachina/nativelink-action

Not opened. Review, then open from `devarispbrown:feat/self-hosted-without-api-key` into `TraceMachina/nativelink-action:main`. Delete everything above the line before sending.

---

**Title:** Allow self-hosted use with only `cache_url`

**Body:**

`api_key`, `account` and `prefix` are NativeLink Cloud identities, but the action requires them even when `cache_url` points at a self-hosted cache (`src/main.ts:157-159`). Self-hosted users without API keys pass placeholder values today, and two things go wrong:

- The placeholder key is sent as `x-nativelink-api-key` on every cache and BES call (`src/main.ts:228,230`).
- An empty `bes_url` falls back to `grpcs://bes-${prefix}.build-faster.nativelink.net` (`src/main.ts:178-185`). With a placeholder prefix, the build succeeds but Bazel exits **38**: `ERROR: The Build Event Protocol upload failed: All 4 retry attempts failed. UNAVAILABLE: bes-placeholder.build-faster.nativelink.net`. CI goes red. It also prints a results link to `https://app.nativelink.com/a/placeholder/build/...`.

### Change

- With `cache_url` set, `account` and `prefix` are optional, and `api_key` is needed only if the server uses API keys. Without `cache_url` nothing changes: all three are required and every default is derived from them.
- Each `.bazelrc` line is written only when its value exists:
  - `--remote_header` / `--bes_header` only when `api_key` is given (no blank credential).
  - `--bes_backend` only when `bes_url` is given or derivable from `prefix`.
  - `--bes_results_url` only when given or derivable from `account`.
- With `cache_url` and no `api_key`, the action logs that no API key header is sent. A deployment that issues keys gets the hint in the action log instead of an auth error later in the build.
- `attribution_url` with no build events is skipped with a warning: the ticket travels as a BES keyword, so without `--bes_backend` it would do nothing.
- Buck2: `http_headers` only when `api_key` is given.
- `action.yml` descriptions and the README's self-hosted section describe the new behavior, including that deployments with API keys keep passing `api_key`. `dist/` is rebuilt.

With Cloud inputs the output is identical to today, including a custom `cache_url` alongside them (covered by a test).

The first commit only reformats `README.md` with `pnpm format:write`: on `main` the README is not prettier-clean, and the lint job's prettier hook would rewrite it. It is split out so the second commit shows only the real change.

### Tests

- 10 new cases in `__tests__/main.test.ts`: self-hosted with only `cache_url`; with an API key; with explicit BES; Cloud inputs plus custom `cache_url` unchanged; each Cloud input still required without `cache_url`; Buck2 without a key; the no-API-key log line (shown only then); attribution skipped without build events.
- 6 of the new cases fail against `main`'s `src/main.ts`; the other 4 are regression guards.
- `pnpm test`: 59/59. Rerunning `pnpm format:write`, `pnpm coverage`, `pnpm package` produces no diff. `pnpm lint`: the same 12 `jest/expect-expect` warnings as `main`, none new. `git diff --check` is clean.

### Tested end to end

`dist/index.js` from this branch, run with only `INPUT_CACHE_URL` against a self-hosted NativeLink v1.9.1 (`ghcr.io/tracemachina/nativelink:v1.9.1`), Bazel 9.3.3:

- `.bazelrc` contains only `--remote_cache` and `--remote_timeout`. Two builds: remote cache hits on the second, exit 0.
- With `INPUT_BES_URL` set to the same server (`services.experimental_bep` enabled): BES events accepted, exit 0.

### Not in this change

Separate follow-ups, if wanted:

- `.bazelrc` is written without a trailing newline (`src/main.ts:265` on `main`), so `echo ... >> .bazelrc` afterwards joins the action's last line.
- No inputs for TLS client certificates (`--tls_client_certificate`, `--tls_client_key`) for self-hosted mTLS.
- Buck2 self-hosted addressing: `:443` and `tls: true` are hardcoded.

Both commits are signed. Contributed under this repository's `LICENSE` (BSL 1.1).
