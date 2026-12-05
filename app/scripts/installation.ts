// Demo helper, run with the App's own credentials from app/.env.
//
//   npx tsx scripts/installation.ts                      # list what the App can see
//   npx tsx scripts/installation.ts --expect owner/repo  # exit 0 only if it sees exactly that repo
//   npx tsx scripts/installation.ts --open-pr owner/repo # open the setup PR the way the setup page does
//
// "Open pull requests" on the setup page opens one PR in every repository the
// installation can see, so before a demo the installation must see only the
// demo repository. A gh login cannot read App installations; the App's key can.
// Prints no credentials.
import fs from 'node:fs'
import { Probot } from 'probot'
import { openSetupPr } from '../src/open-pr.ts'

const envPath = new URL('../.env', import.meta.url)
for (const line of fs.readFileSync(envPath, 'utf8').split('\n')) {
  const i = line.indexOf('=')
  if (i > 0 && !(line.slice(0, i) in process.env)) process.env[line.slice(0, i)] = line.slice(i + 1).replace(/^"|"$/g, '')
}
const appId = process.env.APP_ID
const privateKey = process.env.PRIVATE_KEY?.replace(/\\n/g, '\n')
if (!appId || !privateKey) throw new Error('APP_ID and PRIVATE_KEY must be set in app/.env')

const [flag, target] = process.argv.slice(2)
const probot = new Probot({ appId, privateKey, logLevel: 'warn' })
const appOctokit = await probot.auth()
const { data: installs } = await appOctokit.rest.apps.listInstallations()
if (installs.length !== 1) throw new Error(`expected one installation, found ${installs.length}`)
const inst = installs[0]!
const octokit = await probot.auth(inst.id)
const repos = (await octokit.paginate(octokit.rest.apps.listReposAccessibleToInstallation, { per_page: 100 })).map((r) => r.full_name)
const configure = `https://github.com/settings/installations/${inst.id}`

if (flag === '--expect') {
  if (inst.repository_selection === 'selected' && repos.length === 1 && repos[0] === target) {
    console.log(`App sees only ${target}`)
    process.exit(0)
  }
  console.log(`App sees ${inst.repository_selection === 'all' ? 'all repositories' : repos.join(', ') || 'nothing'}; select only ${target} at ${configure}`)
  process.exit(1)
} else if (flag === '--open-pr') {
  if (!target || !repos.includes(target)) throw new Error(`the App cannot see ${target}; select it at ${configure}`)
  const main = fs.readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8')
  const pin = /'([\w.-]+\/[\w.-]+\/actions\/receipt@[0-9a-f]{40})'/.exec(main)
  if (!pin) throw new Error('receipt action pin not found in app/src/main.ts')
  const started = Date.now()
  const r = await openSetupPr(octokit, target, { host: 'nativelink-shared-cache-dpb.fly.dev', ciPort: 443, agentPort: 8443 }, pin[1])
  console.log(`${r.url} ${r.created ? 'opened' : 'already open'} in ${((Date.now() - started) / 1000).toFixed(1)} s`)
} else {
  console.log(`${inst.account?.login ?? '?'}: ${inst.repository_selection}, ${repos.length} repositories: ${repos.join(', ')}`)
  console.log(`Configure: ${configure}`)
}
