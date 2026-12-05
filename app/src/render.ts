// Renders the files of the setup pull request from templates/ (repository
// root). Pure function: no network, no secrets. Snapshot-tested.
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

export const BRANCH = 'nativelink/enable-shared-cache'
export const PR_TITLE = 'Enable shared NativeLink cache'
export const BAZELRC_MARKER = '# --- Shared NativeLink cache'
export const WORKFLOW_PATH = '.github/workflows/nativelink-build.yml'
export const COPILOT_PATH = '.github/workflows/copilot-setup-steps.yml'
export const AGENTS_DOC_URL =
  'https://github.com/devarispbrown/nativelink-shared-cache/blob/main/docs/AGENTS.md'

const here = path.dirname(fileURLToPath(import.meta.url))
export const TEMPLATES_DIR = process.env.TEMPLATES_DIR ?? path.resolve(here, '../../templates')

export interface CacheEndpoint {
  host: string
  /** Port for CI runners and laptops (443 on the reference deployment). */
  ciPort: number
  /** Port for Copilot cloud agent sessions (8443 on the reference deployment). */
  agentPort: number
}

export interface RepoState {
  fullName: string
  defaultBranch: string
  /** Current .bazelrc contents, or null when the file does not exist. */
  bazelrc: string | null
  hasCopilotSetup: boolean
}

export interface RenderOptions {
  endpoint: CacheEndpoint
  repo: RepoState
  /** owner/repo/actions/receipt@<sha> */
  receiptAction: string
  bazelCommand?: string
  templatesDir?: string
}

export interface RenderedPr {
  branch: string
  title: string
  body: string
  files: Record<string, string>
  notes: string[]
}

const HOST_RE = /^[A-Za-z0-9.-]+$/

export function validateEndpoint(e: CacheEndpoint): void {
  if (!HOST_RE.test(e.host)) throw new Error(`cache host must be a hostname, got ${JSON.stringify(e.host)}`)
  for (const [name, port] of [['CI port', e.ciPort], ['agent port', e.agentPort]] as const) {
    if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error(`${name} must be 1-65535`)
  }
}

function fill(template: string, values: Record<string, string>): string {
  // Drop the block that documents placeholders for people using templates by hand.
  let out = template.replace(/^# TEMPLATE-NOTES-BEGIN[\s\S]*?^# TEMPLATE-NOTES-END\n/m, '')
  for (const [key, value] of Object.entries(values)) out = out.split(`__${key}__`).join(value)
  const left = out.match(/__[A-Z_]+__/)
  if (left) throw new Error(`unfilled template placeholder ${left[0]}`)
  return out
}

export function renderSetupPr(opts: RenderOptions): RenderedPr {
  validateEndpoint(opts.endpoint)
  const dir = opts.templatesDir ?? TEMPLATES_DIR
  const read = (name: string) => readFileSync(path.join(dir, name), 'utf8')
  const { endpoint, repo } = opts
  const values = {
    NATIVELINK_HOST: endpoint.host,
    NATIVELINK_PORT: String(endpoint.ciPort),
    NATIVELINK_AGENT_PORT: String(endpoint.agentPort),
    BAZEL_COMMAND: opts.bazelCommand ?? 'test //...',
    DEFAULT_BRANCH: repo.defaultBranch,
    RECEIPT_ACTION: opts.receiptAction,
  }

  const files: Record<string, string> = {}
  const notes: string[] = []
  const fileList: string[] = []

  files[WORKFLOW_PATH] = fill(read('nativelink-build.yml'), values)
  fileList.push(`- \`${WORKFLOW_PATH}\`: builds with \`bazel ${values.BAZEL_COMMAND}\` against the cache and posts the build receipt.`)

  if (repo.hasCopilotSetup) {
    notes.push(`${COPILOT_PATH} already exists and was not changed.`)
  } else {
    files[COPILOT_PATH] = fill(read('copilot-setup-steps.yml'), values)
    fileList.push(`- \`${COPILOT_PATH}\`: points Copilot cloud agent sessions at the same cache (port ${endpoint.agentPort}).`)
  }

  if (repo.bazelrc?.includes(BAZELRC_MARKER)) {
    notes.push('.bazelrc already has the shared-cache section and was not changed.')
  } else {
    const additions = fill(read('bazelrc-additions'), values)
    const base = repo.bazelrc ?? ''
    files['.bazelrc'] = base === '' ? additions.replace(/^\n/, '') : base.replace(/\n*$/, '\n') + additions
    fileList.push('- `.bazelrc`: adds `--config=nativelink` for developer machines and local agent sessions. Every line is commented.')
  }

  const copilotSection = repo.hasCopilotSetup
    ? `## Copilot cloud agent\n\n\`${COPILOT_PATH}\` already exists, so it was left alone. To use the cache from Copilot sessions, add the step from the [template](https://github.com/devarispbrown/nativelink-shared-cache/blob/main/templates/copilot-setup-steps.yml).`
    : `## Copilot cloud agent (optional)\n\nCopilot reads secrets from a separate place. To give its sessions the cache:\n\n1. Issue a read-only bundle from the cache's readers CA (\`make -C deploy reader CLIENT=copilot\`). Not the CI bundle: the agent port refuses CI certificates, so agent sessions can read CI's results but never write them.\n2. Add it as \`NATIVELINK_READER_BUNDLE\` under [Settings → Secrets and variables → Agents](https://github.com/${repo.fullName}/settings/secrets/agents).\n3. Add \`${endpoint.host}\` to the Copilot firewall allowlist.\n\nCopilot uses port ${endpoint.agentPort}: its firewall intercepts TLS on 443.`

  const body = fill(read('pr-body.md'), {
    REPO: repo.fullName,
    NATIVELINK_HOST: endpoint.host,
    SECRETS_URL: `https://github.com/${repo.fullName}/settings/secrets/actions`,
    COPILOT_SECTION: copilotSection,
    FILE_LIST: [...fileList, ...notes.map((n) => `- ${n}`)].join('\n'),
    DEFAULT_BRANCH: repo.defaultBranch,
    AGENTS_DOC_URL,
  })

  return { branch: BRANCH, title: PR_TITLE, body, files, notes }
}
