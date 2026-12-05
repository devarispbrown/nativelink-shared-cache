#!/usr/bin/env bash
# Two-pass Bazel build against the shared cache. Prints remote cache hit counts
# from the Build Event Protocol (BuildMetrics.actionSummary.runnerCount; the
# measurement source chosen in docs/RECON.md Q8). Fails if the second pass
# has remote cache hits on fewer than 90% of cacheable actions.
#
#   smoke.sh <host:port> <client-dir>
#
# <client-dir> holds ca.crt, client.crt, client.key (made by certs.sh client).
set -euo pipefail
target=${1:?host:port required}
creds="$(cd "${2:?client cert directory required}" && pwd)"
here="$(cd "$(dirname "$0")/.." && pwd)"
out="${SMOKE_OUT:-$(mktemp -d)}"
mkdir -p "$out"

flags=(
  "--remote_cache=grpcs://${target}"
  "--tls_certificate=${creds}/ca.crt"
  "--tls_client_certificate=${creds}/client.crt"
  "--tls_client_key=${creds}/client.key"
  "--bes_backend=grpcs://${target}"
  "--remote_timeout=60"
  "--disk_cache=" # no disk cache: every hit below is a remote hit
)

cd "$here/smoke"
# A running Bazel server keeps the TLS context it built from the cert files.
# After certificates change at the same paths, BES handshakes fail until the
# server restarts (observed 2026-12-01, Bazel 9.3.3). Start fresh every time.
bazelisk shutdown >/dev/null 2>&1 || true
for pass in 1 2; do
  bazelisk clean >/dev/null 2>&1 || true
  bazelisk test //... "${flags[@]}" --build_event_json_file="$out/bep$pass.json" >"$out/bazel$pass.log" 2>&1 || {
    echo "pass $pass: bazel failed; last lines:" >&2
    tail -20 "$out/bazel$pass.log" >&2
    exit 1
  }
done

# Cacheable actions = every runner except "internal" (not cacheable) and
# "total". Bazel 9.3.3 reported total=182 while its runners summed to 183,
# so "total" is not used as the denominator.
ratio_line() {
  jq -r 'select(.buildMetrics) | .buildMetrics.actionSummary.runnerCount
    | (map({(.name): (.count|tonumber)}) | add) as $c
    | ([$c | to_entries[] | select(.key != "total" and .key != "internal") | .value] | add // 0) as $cacheable
    | ($c["remote cache hit"] // 0) as $hits
    | "\($hits) \($cacheable) \($c["total"])"' "$1"
}
read -r h1 c1 t1 < <(ratio_line "$out/bep1.json")
read -r h2 c2 t2 < <(ratio_line "$out/bep2.json")
echo "pass 1: ${h1}/${c1} cacheable actions were remote cache hits (${t1} actions total)"
echo "pass 2: ${h2}/${c2} cacheable actions were remote cache hits (${t2} actions total)"
echo "BEP files: $out"
if (( c2 == 0 )) || (( h2 * 100 < c2 * 90 )); then
  echo "FAIL: pass 2 hit rate below 90%" >&2
  exit 1
fi
echo "PASS: pass 2 hit rate $(( h2 * 100 / c2 ))%"
