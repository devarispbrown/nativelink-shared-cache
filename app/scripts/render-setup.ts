// Render the setup pull request's files with the App's own renderer and write
// them into a working tree. Used to prepare a repository that
// looks as if the setup PR had been merged, without clicking through the App.
//
//   npx tsx app/scripts/render-setup.ts <owner/repo> <worktree> [host]
import fs from 'node:fs'
import path from 'node:path'
import { renderSetupPr } from '../src/render.ts'

const [repo, out, host = 'nativelink-shared-cache-dpb.fly.dev'] = process.argv.slice(2)
if (!repo || !out) {
  console.error('usage: render-setup.ts <owner/repo> <worktree> [host]')
  process.exit(2)
}
// The receipt pin the running App uses (app/src/main.ts).
const main = fs.readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8')
const pin = /'([\w.-]+\/[\w.-]+\/actions\/receipt@[0-9a-f]{40})'/.exec(main)
if (!pin) throw new Error('receipt action pin not found in app/src/main.ts')
const bazelrcPath = path.join(out, '.bazelrc')
const pr = renderSetupPr({
  endpoint: { host, ciPort: 443, agentPort: 8443 },
  repo: {
    fullName: repo,
    defaultBranch: 'main',
    bazelrc: fs.existsSync(bazelrcPath) ? fs.readFileSync(bazelrcPath, 'utf8') : null,
    hasCopilotSetup: false,
  },
  receiptAction: pin[1],
})
for (const [file, content] of Object.entries(pr.files)) {
  fs.mkdirSync(path.dirname(path.join(out, file)), { recursive: true })
  fs.writeFileSync(path.join(out, file), content)
}
console.log(`${Object.keys(pr.files).join(' ')} (receipt ${pin[1].split('@')[1].slice(0, 7)})`)
