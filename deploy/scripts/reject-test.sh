#!/usr/bin/env bash
# Shows that the cache rejects a client without a certificate, and that the
# same request with a certificate gets through TLS (control).
#
#   reject-test.sh <host:port> <client-dir>
set -uo pipefail
target=${1:?host:port required}
creds=${2:?client cert directory required}
url="https://${target}/"

echo "== without client certificate (expect rejection)"
if out=$(curl -sS --http2 --max-time 15 --cacert "$creds/ca.crt" -o /dev/null -w '%{http_code}' "$url" 2>&1); then
  echo "FAIL: request without a certificate was accepted (HTTP $out)" >&2
  exit 1
fi
echo "rejected: $out"

echo "== with client certificate (control: TLS must succeed)"
if ! code=$(curl -sS --http2 --max-time 15 --cacert "$creds/ca.crt" \
  --cert "$creds/client.crt" --key "$creds/client.key" -o /dev/null -w '%{http_code}' "$url" 2>&1); then
  echo "FAIL: request with a certificate did not complete TLS: $code" >&2
  exit 1
fi
echo "accepted at TLS layer (HTTP $code from the gRPC server)"
echo "PASS"
