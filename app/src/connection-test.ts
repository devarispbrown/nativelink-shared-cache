// "Test connection": one REAPI Capabilities/GetCapabilities call over mutual
// TLS, from the app server. Credentials are used for this call only: never
// logged, never stored.
//
// The request is a gRPC frame for an empty GetCapabilitiesRequest
// (instance_name ""): 1 byte uncompressed flag + 4 bytes length 0.
// The reference cache serves instance_name "" (deploy/config/cache.json5).
import http2 from 'node:http2'
import net from 'node:net'
import dns from 'node:dns/promises'

export interface Credentials {
  caPem: string
  certPem: string
  keyPem: string
}

export interface TestResult {
  ok: boolean
  /** Short label of the layer that failed or "ok". */
  stage: 'input' | 'dns' | 'connect' | 'tls' | 'grpc' | 'ok'
  /** Plain-English explanation for the setup page. */
  message: string
}

const PATH = '/build.bazel.remote.execution.v2.Capabilities/GetCapabilities'

/** Splits a pasted bundle (CA, client cert, key in that order) into parts. */
export function splitBundle(bundle: string): Credentials {
  const blocks = bundle.match(/-----BEGIN [A-Z ]+-----[\s\S]+?-----END [A-Z ]+-----/g) ?? []
  const certs = blocks.filter((b) => b.startsWith('-----BEGIN CERTIFICATE-----'))
  const key = blocks.find((b) => /-----BEGIN [A-Z ]*PRIVATE KEY-----/.test(b))
  if (certs.length < 2 || !key) {
    throw new Error('The bundle must contain two certificates (CA, then client) and one private key, as PEM.')
  }
  return { caPem: certs[0] + '\n', certPem: certs[1] + '\n', keyPem: key + '\n' }
}

function explain(err: NodeJS.ErrnoException & { code?: string }, host: string, port: number): TestResult {
  const code = err.code ?? ''
  const msg = err.message ?? String(err)
  if (code === 'ENOTFOUND' || code === 'EAI_AGAIN') {
    return { ok: false, stage: 'dns', message: `The name ${host} does not resolve. Check the hostname.` }
  }
  if (code === 'ECONNREFUSED') {
    return { ok: false, stage: 'connect', message: `${host}:${port} refused the connection. Nothing is listening on that port, or a firewall rejects it.` }
  }
  if (code === 'ECONNRESET') {
    return { ok: false, stage: 'connect', message: `${host}:${port} closed the connection before TLS finished. The port is probably not served (on Fly.io, a port not listed in fly.toml is reset).` }
  }
  if (code === 'ETIMEDOUT' || code === 'TIMEOUT') {
    return { ok: false, stage: 'connect', message: `No answer from ${host}:${port} within 10 seconds. The cache must be reachable from the internet for this test.` }
  }
  if (/certificate required|alert number 116/i.test(msg)) {
    return { ok: false, stage: 'tls', message: 'The cache rejected the client certificate (TLS alert "certificate required"). The client certificate is not signed by the CA the cache trusts.' }
  }
  if (/unknown ca|alert number 48|bad certificate|alert number 42/i.test(msg)) {
    return { ok: false, stage: 'tls', message: 'The cache rejected the client certificate (unknown CA or bad certificate). Issue a new client certificate from the cache\'s CA.' }
  }
  if (code === 'UNABLE_TO_VERIFY_LEAF_SIGNATURE' || code === 'SELF_SIGNED_CERT_IN_CHAIN' || code === 'DEPTH_ZERO_SELF_SIGNED_CERT') {
    return { ok: false, stage: 'tls', message: 'The cache\'s server certificate is not signed by the CA in the bundle. Use the CA certificate that issued the server certificate.' }
  }
  if (code === 'ERR_TLS_CERT_ALTNAME_INVALID') {
    return { ok: false, stage: 'tls', message: `The server certificate does not list ${host}. Reissue it with ${host} as a subject alternative name.` }
  }
  if (/KEY_VALUES_MISMATCH|key values mismatch/i.test(code + msg)) {
    return { ok: false, stage: 'input', message: 'The private key does not match the client certificate.' }
  }
  if (code.startsWith('ERR_OSSL') || /PEM|asn1|decoder/i.test(msg)) {
    return { ok: false, stage: 'input', message: `A certificate or key in the bundle could not be read (${code || 'PEM error'}).` }
  }
  return { ok: false, stage: 'connect', message: `Connection failed: ${code || msg}.` }
}

/** True for addresses the setup page must not reach (SSRF guard). */
export function isPrivateAddress(address: string): boolean {
  if (net.isIPv4(address)) {
    const [a, b] = address.split('.').map(Number) as [number, number]
    return (
      a === 0 || a === 10 || a === 127 || // this network, private, loopback
      (a === 100 && b >= 64 && b <= 127) || // CGNAT
      (a === 169 && b === 254) || // link-local, cloud metadata
      (a === 172 && b >= 16 && b <= 31) ||
      (a === 192 && b === 168) ||
      a >= 224 // multicast, reserved
    )
  }
  const v6 = address.toLowerCase()
  if (v6.startsWith('::ffff:')) return isPrivateAddress(v6.slice(7))
  return v6 === '::' || v6 === '::1' || v6.startsWith('fc') || v6.startsWith('fd') || v6.startsWith('fe8') || v6.startsWith('fe9') || v6.startsWith('fea') || v6.startsWith('feb') || v6.startsWith('ff')
}

/**
 * Resolves the host once and refuses private destinations, so the setup page
 * cannot be used to probe the app server's network. The connection is then
 * pinned to the vetted address (no second lookup, no DNS rebinding).
 * ALLOW_PRIVATE_CACHE_HOSTS=1 turns the check off for local development.
 */
async function vetHost(host: string): Promise<{ address: string; family: number } | TestResult> {
  let addrs: { address: string; family: number }[]
  try {
    addrs = await dns.lookup(host, { all: true })
  } catch (err) {
    return explain(err as NodeJS.ErrnoException, host, 0)
  }
  if (process.env.ALLOW_PRIVATE_CACHE_HOSTS !== '1' && addrs.some((a) => isPrivateAddress(a.address))) {
    return { ok: false, stage: 'input', message: `${host} resolves to a private or reserved address. This test only reaches caches on the public internet.` }
  }
  return addrs[0]!
}

/** Calls GetCapabilities. Resolves with a result; never throws. */
export async function testConnection(host: string, port: number, creds: Credentials, timeoutMs = 10_000): Promise<TestResult> {
  const vetted = await vetHost(host)
  if ('ok' in vetted) return vetted
  return new Promise((resolve) => {
    let settled = false
    const done = (r: TestResult) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      try { session?.close() } catch { /* already closed */ }
      resolve(r)
    }
    let session: http2.ClientHttp2Session | undefined
    const timer = setTimeout(() => done(explain({ code: 'TIMEOUT', name: 'Error', message: 'timeout' }, host, port)), timeoutMs)
    try {
      session = http2.connect(`https://${host}:${port}`, {
        ca: creds.caPem,
        cert: creds.certPem,
        key: creds.keyPem,
        servername: host,
        ALPNProtocols: ['h2'],
        // Connect to the address vetted above, not a fresh lookup.
        // Node may ask for { all: true } (autoSelectFamily) and then expects a list.
        lookup: ((_h: string, opts: { all?: boolean }, cb: (...args: unknown[]) => void) =>
          opts?.all ? cb(null, [{ address: vetted.address, family: vetted.family }]) : cb(null, vetted.address, vetted.family)) as never,
      })
    } catch (err) {
      return done(explain(err as NodeJS.ErrnoException, host, port))
    }
    session.on('error', (err) => done(explain(err as NodeJS.ErrnoException, host, port)))
    const req = session.request({
      ':method': 'POST',
      ':path': PATH,
      'content-type': 'application/grpc',
      te: 'trailers',
    })
    let status: string | undefined
    let grpcMessage: string | undefined
    const record = (h: http2.IncomingHttpHeaders) => {
      if (h['grpc-status'] !== undefined) status = String(h['grpc-status'])
      if (h['grpc-message'] !== undefined) {
        const raw = String(h['grpc-message'])
        try {
          grpcMessage = decodeURIComponent(raw)
        } catch {
          grpcMessage = raw // malformed percent-encoding from the server
        }
      }
    }
    req.on('response', (headers) => {
      record(headers)
      if (headers[':status'] !== 200) {
        done({ ok: false, stage: 'grpc', message: `The endpoint answered HTTP ${headers[':status']}, not gRPC. Check that the host and port point at the NativeLink listener.` })
      }
    })
    req.on('trailers', record)
    // When the session fails, the stream errors with ERR_HTTP2_STREAM_CANCEL
    // and the session's error as `cause`; explain the cause.
    req.on('error', (err) => {
      const e = err as NodeJS.ErrnoException & { cause?: NodeJS.ErrnoException }
      done(explain(e.code === 'ERR_HTTP2_STREAM_CANCEL' && e.cause ? e.cause : e, host, port))
    })
    req.on('data', () => {})
    req.on('end', () => {
      if (status === '0') {
        done({ ok: true, stage: 'ok', message: `Connected to ${host}:${port}: the cache answered GetCapabilities over mutual TLS.` })
      } else if (status === '12') {
        done({ ok: false, stage: 'grpc', message: 'The server does not implement the Capabilities service. Check that capabilities is enabled for instance_name "".' })
      } else {
        done({ ok: false, stage: 'grpc', message: `The cache answered with gRPC status ${status ?? 'missing'}${grpcMessage ? `: ${grpcMessage}` : ''}.` })
      }
    })
    req.end(Buffer.from([0, 0, 0, 0, 0]))
  })
}
