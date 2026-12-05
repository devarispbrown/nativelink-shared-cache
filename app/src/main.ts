// NativeLink Self-Hosted Setup: a GitHub App that connects repositories to a
// self-hosted NativeLink cache. Control plane only: it never runs or proxies
// the cache (docs/DECISIONS.md).
import { run, type ApplicationFunction } from 'probot'
import { setupHandler } from './setup-page.js'

function required(name: string): string {
  const v = process.env[name]
  if (!v) throw new Error(`${name} is not set. Run \`npm run register\` first, or set it in app/.env.`)
  return v
}

// Pinned receipt action (actions/receipt in this repository).
const DEFAULT_RECEIPT_ACTION =
  'devarispbrown/nativelink-shared-cache/actions/receipt@b027d83da87512629ba212ac34537a3691982280'

const appFn: ApplicationFunction = (app, { addHandler }) => {
  addHandler(
    setupHandler(app, {
      clientId: required('GITHUB_CLIENT_ID'),
      clientSecret: required('GITHUB_CLIENT_SECRET'),
      receiptAction: process.env.RECEIPT_ACTION ?? DEFAULT_RECEIPT_ACTION,
      deployDocsUrl: 'https://github.com/devarispbrown/nativelink-shared-cache/blob/main/deploy/README.md',
    }),
  )

  // Pull requests are opened from the setup page, after a successful
  // connection test, not from webhooks: the app needs the cache endpoint first.
  app.on('installation.created', async (context) => {
    const repos = (context.payload.repositories ?? []).map((r: { full_name: string }) => r.full_name)
    app.log.info({ installation: context.payload.installation.id, repos }, 'installed')
  })
  app.on('installation_repositories.added', async (context) => {
    const repos = context.payload.repositories_added.map((r: { full_name: string }) => r.full_name)
    app.log.info({ installation: context.payload.installation.id, repos }, 'repositories added')
  })
}

run(appFn).catch((err) => {
  console.error(err)
  process.exit(1)
})
