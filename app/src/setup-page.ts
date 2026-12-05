// The setup page (GitHub App setup_url). Flow:
//   GET  /setup?installation_id&code   GitHub sends the installer here after
//                                      install; the OAuth code proves who they
//                                      are (request_oauth_on_install).
//   POST /setup/test                   "Test connection": one GetCapabilities
//                                      call. Credentials are not stored.
//   POST /setup/enable                 Opens one PR per selected repository.
import type { IncomingMessage, ServerResponse } from 'node:http'
import { randomBytes, timingSafeEqual } from 'node:crypto'
import { exchangeWebFlowCode } from '@octokit/oauth-methods'
import { Octokit } from '@octokit/rest'
import type { Probot } from 'probot'
import { splitBundle, testConnection, type TestResult } from './connection-test.js'
import { openSetupPr, type OpenPrResult } from './open-pr.js'
import { validateEndpoint, type CacheEndpoint } from './render.js'

export interface SetupConfig {
  clientId: string
  clientSecret: string
  receiptAction: string
  deployDocsUrl: string
}

interface Session {
  installationId: number
  login: string
  csrf: string
  expires: number
  /** Endpoint that passed "Test connection" in this session (no credentials). */
  tested?: CacheEndpoint
}

const SESSION_TTL_MS = 30 * 60 * 1000
const sessions = new Map<string, Session>()

function newSession(installationId: number, login: string): [string, Session] {
  const id = randomBytes(24).toString('hex')
  const s: Session = { installationId, login, csrf: randomBytes(16).toString('hex'), expires: Date.now() + SESSION_TTL_MS }
  sessions.set(id, s)
  return [id, s]
}

function getSession(req: IncomingMessage): [string, Session] | null {
  const cookie = req.headers.cookie ?? ''
  const id = /(?:^|;\s*)nl_setup=([a-f0-9]{48})/.exec(cookie)?.[1]
  if (!id) return null
  const s = sessions.get(id)
  if (!s || s.expires < Date.now()) {
    sessions.delete(id)
    return null
  }
  return [id, s]
}

function esc(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)
}

function page(res: ServerResponse, status: number, body: string, cookie?: string): true {
  const headers: Record<string, string> = {
    'content-type': 'text/html; charset=utf-8',
    'cache-control': 'no-store',
    'content-security-policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'",
    'x-frame-options': 'DENY',
  }
  if (cookie) headers['set-cookie'] = cookie
  res.writeHead(status, headers)
  res.end(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>NativeLink Self-Hosted Setup</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#1f2328}
label{display:block;margin:.8rem 0 .2rem;font-weight:600}input,textarea{width:100%;box-sizing:border-box;font:inherit;padding:.4rem}
textarea{font-family:ui-monospace,monospace;font-size:13px;height:12rem;-webkit-text-security:disc}button{font:inherit;padding:.5rem 1rem;margin-top:1rem}
.ok{border-left:4px solid #1a7f37;padding:.5rem 1rem;background:#dafbe1}.fail{border-left:4px solid #cf222e;padding:.5rem 1rem;background:#ffebe9}
.note{color:#59636e;font-size:14px}code{font-size:90%}</style></head><body>${body}</body></html>`)
  return true
}

async function readForm(req: IncomingMessage): Promise<URLSearchParams> {
  const chunks: Buffer[] = []
  let size = 0
  for await (const chunk of req) {
    size += (chunk as Buffer).length
    if (size > 64 * 1024) throw new Error('form too large')
    chunks.push(chunk as Buffer)
  }
  return new URLSearchParams(Buffer.concat(chunks).toString('utf8'))
}

function csrfOk(s: Session, form: URLSearchParams): boolean {
  const a = Buffer.from(form.get('csrf') ?? '')
  const b = Buffer.from(s.csrf)
  return a.length === b.length && timingSafeEqual(a, b)
}

function form(s: Session, cfg: SetupConfig, values: Partial<Record<'host' | 'ciPort' | 'agentPort', string>> = {}, result?: TestResult): string {
  const v = { host: values.host ?? '', ciPort: values.ciPort ?? '443', agentPort: values.agentPort ?? '8443' }
  const resultHtml = result
    ? `<p class="${result.ok ? 'ok' : 'fail'}"><strong>${result.ok ? 'Pass' : 'Fail'}.</strong> ${esc(result.message)}</p>`
    : ''
  const enable = s.tested
    ? `<form method="post" action="/setup/enable"><input type="hidden" name="csrf" value="${s.csrf}">
<p>Next: open a pull request named <strong>Enable shared NativeLink cache</strong> in each repository you selected for this installation. No secrets are written; the pull request says which secret to add.</p>
<button type="submit">Open pull requests</button></form>`
    : ''
  return `<h1>Connect your repositories to a NativeLink cache</h1>
<p>Signed in as <strong>${esc(s.login)}</strong>, installation ${s.installationId}.</p>
<p>Don't have a cache yet? <a href="${esc(cfg.deployDocsUrl)}">Deploy one for me</a>: one container, step by step. This app does not host caches.</p>
<form method="post" action="/setup/test"><input type="hidden" name="csrf" value="${s.csrf}">
<label for="host">Cache hostname</label><input id="host" name="host" required value="${esc(v.host)}" placeholder="cache.example.com">
<label for="ciPort">Port for CI runners</label><input id="ciPort" name="ciPort" required value="${esc(v.ciPort)}">
<label for="agentPort">Port for Copilot cloud agent sessions</label><input id="agentPort" name="agentPort" required value="${esc(v.agentPort)}">
<label for="bundle">Client bundle (PEM: CA certificate, client certificate, private key). Masked on screen.</label>
<textarea id="bundle" name="bundle" required spellcheck="false"></textarea>
<p class="note">Used once for the test below, then discarded. It is not stored or logged, and it is not put in the pull request.</p>
<p class="note">The test runs from this app's server, so it only works for a cache that is reachable from the internet.</p>
<button type="submit">Test connection</button></form>
${resultHtml}${enable}`
}

export function setupHandler(app: Probot, cfg: SetupConfig) {
  return async (req: IncomingMessage, res: ServerResponse): Promise<boolean> => {
    const url = new URL(req.url ?? '/', 'http://localhost')
    if (!url.pathname.startsWith('/setup')) return false

    try {
      if (req.method === 'GET' && url.pathname === '/setup') {
        const code = url.searchParams.get('code')
        const installationId = Number(url.searchParams.get('installation_id'))
        if (!code || !Number.isInteger(installationId) || installationId <= 0) {
          const existing = getSession(req)
          if (existing) return page(res, 200, form(existing[1], cfg))
          return page(res, 400, '<h1>Install the app first</h1><p>Open this page from the GitHub App installation flow, which sends a sign-in code and the installation ID.</p>')
        }
        // Prove the person on this page can see the installation.
        const { authentication } = await exchangeWebFlowCode({ clientType: 'github-app', clientId: cfg.clientId, clientSecret: cfg.clientSecret, code })
        const user = new Octokit({ auth: authentication.token })
        const { data: me } = await user.rest.users.getAuthenticated()
        const installs = await user.paginate(user.rest.apps.listInstallationsForAuthenticatedUser, { per_page: 100 })
        if (!installs.some((i) => i.id === installationId)) {
          return page(res, 403, '<h1>Not allowed</h1><p>Your GitHub account does not have access to that installation.</p>')
        }
        const [id, s] = newSession(installationId, me.login)
        return page(res, 200, form(s, cfg), `nl_setup=${id}; Path=/setup; HttpOnly; Secure; SameSite=Lax; Max-Age=${SESSION_TTL_MS / 1000}`)
      }

      const current = getSession(req)
      if (!current) return page(res, 401, '<h1>Session expired</h1><p>Open the setup page again from the app\'s installation settings on GitHub.</p>')
      const s = current[1]

      if (req.method === 'POST' && url.pathname === '/setup/test') {
        const f = await readForm(req)
        if (!csrfOk(s, f)) return page(res, 403, '<h1>Form expired</h1><p>Reload the setup page and try again.</p>')
        const values = { host: (f.get('host') ?? '').trim(), ciPort: (f.get('ciPort') ?? '').trim(), agentPort: (f.get('agentPort') ?? '').trim() }
        const endpoint: CacheEndpoint = { host: values.host, ciPort: Number(values.ciPort), agentPort: Number(values.agentPort) }
        let result: TestResult
        try {
          validateEndpoint(endpoint)
          const creds = splitBundle(f.get('bundle') ?? '')
          result = await testConnection(endpoint.host, endpoint.ciPort, creds)
        } catch (err) {
          result = { ok: false, stage: 'input', message: (err as Error).message }
        }
        s.tested = result.ok ? endpoint : undefined
        app.log.info({ installation: s.installationId, host: endpoint.host, stage: result.stage, ok: result.ok }, 'connection test')
        return page(res, 200, form(s, cfg, values, result))
      }

      if (req.method === 'POST' && url.pathname === '/setup/enable') {
        const f = await readForm(req)
        if (!csrfOk(s, f)) return page(res, 403, '<h1>Form expired</h1><p>Reload the setup page and try again.</p>')
        if (!s.tested) return page(res, 400, '<h1>Test the connection first</h1>')
        const octokit = await app.auth(s.installationId)
        const repos = await octokit.paginate(octokit.rest.apps.listReposAccessibleToInstallation, { per_page: 100 })
        const started = Date.now()
        const results: (OpenPrResult | { repo: string; error: string })[] = []
        for (const r of repos) {
          try {
            results.push(await openSetupPr(octokit, r.full_name, s.tested, cfg.receiptAction))
          } catch (err) {
            app.log.error({ repo: r.full_name, err: (err as Error).message }, 'opening setup PR failed')
            results.push({ repo: r.full_name, error: (err as Error).message })
          }
        }
        const seconds = ((Date.now() - started) / 1000).toFixed(1)
        const items = results
          .map((r) =>
            'error' in r
              ? `<li><strong>${esc(r.repo)}</strong>: failed: ${esc(r.error)}</li>`
              : `<li><strong>${esc(r.repo)}</strong>: <a href="${esc(r.url)}">${r.created ? 'pull request opened' : 'pull request already open'}</a>${r.notes.length ? ` <span class="note">(${esc(r.notes.join(' '))})</span>` : ''}</li>`,
          )
          .join('')
        return page(res, 200, `<h1>Pull requests</h1><ul>${items || '<li>No repositories are selected for this installation.</li>'}</ul><p class="note">${results.length} repositories in ${seconds} s.</p><p>Each pull request lists the one secret to add before merging.</p>`)
      }
      return false
    } catch (err) {
      app.log.error({ err: (err as Error).message, path: url.pathname }, 'setup page error')
      return page(res, 500, `<h1>Something went wrong</h1><p>${esc((err as Error).message)}</p>`)
    }
  }
}
