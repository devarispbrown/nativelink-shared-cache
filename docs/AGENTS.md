# Using the shared cache from coding agents

The cache uses mutual TLS: a client needs the CA certificate, a client certificate, and its key (`NATIVELINK_CLIENT_BUNDLE`, one PEM file). Whether an agent sandbox can use it depends on its network. Measured 2026-12-01 (docs/RECON.md, "Q5 live test").

| Agent | Status | How |
|---|---|---|
| GitHub Copilot cloud agent | **Works, on port 8443, read-only** | Setup PR adds `.github/workflows/copilot-setup-steps.yml`. Issue a reader certificate (`make -C deploy reader CLIENT=copilot`, which writes `.certs/fly/readers/clients/copilot/bundle.pem`) and add it as the **Agents** secret `NATIVELINK_READER_BUNDLE` (not the CI bundle: port 8443 refuses CI certificates, and the setup step's probe says so), plus the cache host on the Copilot firewall allowlist. Port 8443 serves a read-only action cache under instance `pr`: the agent reads CI's results and cannot write any. Port 443 does not work: the firewall intercepts TLS there. |
| Claude Code CLI on your machine | **Works** | `bazel build --config=nativelink //...` with your certificate paths in `.bazelrc.user` (see the `.bazelrc` section the setup PR adds). |
| Claude Code on the web | **Not supported** | Its egress gateway terminates TLS on 443 (certificate issuer "Anthropic … Egress Gateway") and resets other ports, at both "Limited" and "Full" network levels. A client certificate cannot reach the cache. |
| OpenAI Codex cloud | **Untested** | See below. |

## Setup script for a sandbox that can reach the cache

For an environment whose network passes TLS through unchanged (test it with `scripts/agent-probe/probe.sh` from nativelink-demo-rust first). Put the bundle in an environment variable named `NATIVELINK_CLIENT_BUNDLE`, then run:

```sh
umask 077; d="$HOME/.nativelink"; mkdir -p "$d"
printf '%s\n' "$NATIVELINK_CLIENT_BUNDLE" | awk -v dir="$d" '
  /-----BEGIN CERTIFICATE-----/ { n++; out = (n == 1) ? dir "/ca.crt" : dir "/client.crt" }
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/ { out = dir "/client.key" }
  out { print > out }
  /-----END / { out = "" }'
cat >> "$HOME/.bazelrc" <<RC
build --remote_cache=grpcs://<cache-host>:<port>
build --tls_certificate=$d/ca.crt
build --tls_client_certificate=$d/client.crt
build --tls_client_key=$d/client.key
build --remote_download_minimal
RC
```

- **Claude Code:** the environment's setup script runs before the session. Environment variables are readable by every command in the session.
- **Codex cloud:** secrets are "removed before the agent phase starts", so use an environment variable, not a secret, if the agent itself runs Bazel. Agent internet access is off by default: allow the cache host, and do not restrict methods to GET/HEAD/OPTIONS (gRPC uses POST).

If the sandbox only allows egress through an HTTP proxy that does not intercept TLS, Bazel needs `scripts/agent-probe/relay.py` (nativelink-demo-rust): Bazel's `--remote_proxy` accepts only a Unix socket.
