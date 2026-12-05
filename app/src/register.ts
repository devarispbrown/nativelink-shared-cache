// One-time registration through GitHub's manifest flow: posts app.yml to
// GitHub, then exchanges the returned code for the app's credentials and
// writes them to app/.env (mode 600, git-ignored).
// https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest
import { createServer } from 'node:http'
import { readFileSync, writeFileSync, existsSync } from 'node:fs'
import { randomBytes } from 'node:crypto'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import YAML from 'yaml'

const here = path.dirname(fileURLToPath(import.meta.url))
const appDir = path.resolve(here, '..')
const port = Number(process.env.PORT ?? 3000)
const baseUrl = process.env.BASE_URL ?? `http://localhost:${port}`
const webhookUrl = process.env.WEBHOOK_PROXY_URL ?? `${baseUrl}/api/github/webhooks`
const owner = process.env.GITHUB_ORG // unset: register under the signed-in user
const state = randomBytes(16).toString('hex')

export function manifest(): Record<string, unknown> {
  const raw = readFileSync(path.join(appDir, 'app.yml'), 'utf8')
    .replaceAll('${BASE_URL}', baseUrl)
    .replaceAll('${WEBHOOK_URL}', webhookUrl)
  return YAML.parse(raw)
}

function esc(s: string) {
  return s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]!)
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? '/', baseUrl)
  if (url.pathname === '/') {
    const action = owner
      ? `https://github.com/organizations/${owner}/settings/apps/new?state=${state}`
      : `https://github.com/settings/apps/new?state=${state}`
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
    res.end(`<!doctype html><meta charset="utf-8"><title>Register app</title>
<h1>Register NativeLink Self-Hosted Setup</h1>
<p>Webhooks will go to <code>${esc(webhookUrl)}</code>; setup page at <code>${esc(baseUrl)}/setup</code>.</p>
<form method="post" action="${esc(action)}"><input type="hidden" name="manifest" value="${esc(JSON.stringify(manifest()))}">
<button type="submit">Create the GitHub App</button></form>`)
    return
  }
  if (url.pathname === '/register/callback') {
    if (url.searchParams.get('state') !== state) {
      res.writeHead(400).end('state mismatch')
      return
    }
    const code = url.searchParams.get('code') ?? ''
    const r = await fetch(`https://api.github.com/app-manifests/${encodeURIComponent(code)}/conversions`, {
      method: 'POST',
      headers: { accept: 'application/vnd.github+json', 'x-github-api-version': '2022-11-28' },
    })
    if (!r.ok) {
      res.writeHead(502).end(`conversion failed: HTTP ${r.status}`)
      return
    }
    const app = (await r.json()) as { id: number; slug: string; html_url: string; pem: string; webhook_secret: string; client_id: string; client_secret: string }
    const envPath = path.join(appDir, '.env')
    if (existsSync(envPath)) {
      res.writeHead(409).end('app/.env already exists; move it aside and register again')
      return
    }
    const lines = [
      `APP_ID=${app.id}`,
      `APP_SLUG=${app.slug}`,
      `PRIVATE_KEY="${app.pem.replace(/\n/g, '\\n')}"`,
      `WEBHOOK_SECRET=${app.webhook_secret}`,
      `GITHUB_CLIENT_ID=${app.client_id}`,
      `GITHUB_CLIENT_SECRET=${app.client_secret}`,
      `BASE_URL=${baseUrl}`,
      process.env.WEBHOOK_PROXY_URL ? `WEBHOOK_PROXY_URL=${process.env.WEBHOOK_PROXY_URL}` : '',
    ].filter(Boolean)
    writeFileSync(envPath, lines.join('\n') + '\n', { mode: 0o600 })
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
    res.end(`<!doctype html><meta charset="utf-8"><h1>Registered</h1><p>App <a href="${esc(app.html_url)}">${esc(app.slug)}</a> created. Credentials written to app/.env. Stop this server and run <code>npm start</code>.</p>`)
    console.log(`Registered ${app.slug} (id ${app.id}); credentials in ${envPath}. Install: https://github.com/apps/${app.slug}/installations/new`)
    return
  }
  res.writeHead(404).end()
})

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  server.listen(port, () => console.log(`Open ${baseUrl}/ to register the GitHub App.`))
}
