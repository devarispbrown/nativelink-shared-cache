#!/usr/bin/env bash
# Issue the mTLS material for one environment (docs/RECON.md Q2).
#
#   certs.sh init   <env> [extra-dns-name]   CA + server cert (idempotent)
#   certs.sh client <env> <client-name>      new client cert signed by the CA
#   certs.sh readers-init <env>              second CA for read-only clients
#   certs.sh reader <env> <client-name>      client cert signed by the readers CA
#
# Read-only clients (agents, pull requests) connect to the "agents" listener,
# which trusts only the readers CA and serves a read-only action cache
# (config/cache.json5). Writer certs are refused there, and reader certs are
# refused on the writer listener.
#
# Output: deploy/.certs/<env>/ (git-ignored). Keys are EC P-256 in PKCS#8,
# which Bazel's --tls_client_key accepts (verified in RECON Q2).
set -euo pipefail

cmd=${1:?usage: certs.sh init|client <env> [arg]}
env_name=${2:?env name required (local, fly)}
dir="$(cd "$(dirname "$0")/.." && pwd)/.certs/${env_name}"
mkdir -p "$dir"
chmod 700 "$dir"
umask 077

CA_DAYS=${CA_DAYS:-365}
SERVER_DAYS=${SERVER_DAYS:-90}
CLIENT_DAYS=${CLIENT_DAYS:-30}

newkey() { openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$1" 2>/dev/null; }

case "$cmd" in
init)
  extra=${3:-}
  if [[ ! -f "$dir/ca.crt" ]]; then
    newkey "$dir/ca.key"
    openssl req -x509 -new -key "$dir/ca.key" -days "$CA_DAYS" \
      -subj "/CN=nativelink-shared-cache ${env_name} CA" -out "$dir/ca.crt" 2>/dev/null
    echo "created CA: $dir/ca.crt"
  else
    echo "CA exists: $dir/ca.crt"
  fi
  san="DNS:localhost,DNS:nativelink,IP:127.0.0.1"
  [[ -n "$extra" ]] && san="$san,DNS:$extra"
  if [[ ! -f "$dir/server.crt" ]] || ! openssl x509 -in "$dir/server.crt" -noout -ext subjectAltName 2>/dev/null | grep -q "${extra:-localhost}"; then
    newkey "$dir/server.key"
    openssl req -new -key "$dir/server.key" -subj "/CN=${extra:-localhost}" -out "$dir/server.csr" 2>/dev/null
    printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth\n' "$san" > "$dir/server.ext"
    openssl x509 -req -in "$dir/server.csr" -CA "$dir/ca.crt" -CAkey "$dir/ca.key" \
      -CAcreateserial -days "$SERVER_DAYS" -extfile "$dir/server.ext" -out "$dir/server.crt" 2>/dev/null
    rm -f "$dir/server.csr" "$dir/server.ext"
    echo "created server cert ($san)"
  else
    echo "server cert exists"
  fi
  # The server trusts client certs signed by this CA.
  cp "$dir/ca.crt" "$dir/client-ca.crt"
  ;;
client)
  name=${3:?client name required}
  [[ -f "$dir/ca.key" ]] || { echo "run: certs.sh init $env_name first" >&2; exit 1; }
  out="$dir/clients/$name"
  mkdir -p "$out"
  newkey "$out/client.key"
  openssl req -new -key "$out/client.key" -subj "/CN=$name" -out "$out/client.csr" 2>/dev/null
  printf 'extendedKeyUsage=clientAuth\n' > "$out/client.ext"
  openssl x509 -req -in "$out/client.csr" -CA "$dir/ca.crt" -CAkey "$dir/ca.key" \
    -CAcreateserial -days "$CLIENT_DAYS" -extfile "$out/client.ext" -out "$out/client.crt" 2>/dev/null
  rm -f "$out/client.csr" "$out/client.ext"
  cp "$dir/ca.crt" "$out/ca.crt"
  echo "client cert for '$name' (valid ${CLIENT_DAYS} days): $out/"
  openssl x509 -in "$out/client.crt" -noout -enddate
  ;;
readers-init)
  r="$dir/readers"; mkdir -p "$r"
  if [[ ! -f "$r/ca.crt" ]]; then
    newkey "$r/ca.key"
    openssl req -x509 -new -key "$r/ca.key" -days "$CA_DAYS" \
      -subj "/CN=nativelink-shared-cache ${env_name} readers CA" -out "$r/ca.crt" 2>/dev/null
    echo "created readers CA: $r/ca.crt"
  else
    echo "readers CA exists: $r/ca.crt"
  fi
  cp "$r/ca.crt" "$dir/reader-ca.crt"
  ;;
reader)
  name=${3:?client name required}
  r="$dir/readers"
  [[ -f "$r/ca.key" ]] || { echo "run: certs.sh readers-init $env_name first" >&2; exit 1; }
  out="$r/clients/$name"
  mkdir -p "$out"
  newkey "$out/client.key"
  openssl req -new -key "$out/client.key" -subj "/CN=$name (read-only)" -out "$out/client.csr" 2>/dev/null
  printf 'extendedKeyUsage=clientAuth\n' > "$out/client.ext"
  openssl x509 -req -in "$out/client.csr" -CA "$r/ca.crt" -CAkey "$r/ca.key" \
    -CAcreateserial -days "$CLIENT_DAYS" -extfile "$out/client.ext" -out "$out/client.crt" 2>/dev/null
  rm -f "$out/client.csr" "$out/client.ext"
  # The client verifies the server against the main CA.
  cp "$dir/ca.crt" "$out/ca.crt"
  cat "$out/ca.crt" "$out/client.crt" "$out/client.key" > "$out/bundle.pem"
  echo "read-only client cert for '$name' (valid ${CLIENT_DAYS} days): $out/"
  ;;
*)
  echo "unknown command: $cmd" >&2
  exit 1
  ;;
esac
