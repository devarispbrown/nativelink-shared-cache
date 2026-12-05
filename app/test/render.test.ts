import { describe, expect, test } from 'vitest'
import YAML from 'yaml'
import { BAZELRC_MARKER, COPILOT_PATH, WORKFLOW_PATH, renderSetupPr, validateEndpoint, type RepoState } from '../src/render.js'
import { splitBundle } from '../src/connection-test.js'

const endpoint = { host: 'cache.example.com', ciPort: 443, agentPort: 8443 }
const receiptAction = 'devarispbrown/nativelink-shared-cache/actions/receipt@139edefe244cbe852b3e4b78a7987b3d558a7db3'

function render(repo: Partial<RepoState> = {}) {
  return renderSetupPr({
    endpoint,
    receiptAction,
    repo: { fullName: 'acme/robot', defaultBranch: 'main', bazelrc: null, hasCopilotSetup: false, ...repo },
  })
}

describe('fresh repository (no .bazelrc, no Copilot setup)', () => {
  const pr = render()

  test('generated files match snapshots', async () => {
    expect(Object.keys(pr.files).sort()).toEqual(['.bazelrc', COPILOT_PATH, WORKFLOW_PATH].sort())
    for (const [path, content] of Object.entries(pr.files)) {
      await expect(content).toMatchFileSnapshot(`__snapshots__/fresh/${path.replaceAll('/', '__')}`)
    }
    await expect(pr.body).toMatchFileSnapshot('__snapshots__/fresh/PR_BODY.md')
  })

  test('no placeholder is left and the YAML parses', () => {
    for (const content of Object.values(pr.files)) expect(content).not.toMatch(/__[A-Z_]+__/)
    expect(pr.body).not.toMatch(/__[A-Z_]+__/)
    for (const path of [WORKFLOW_PATH, COPILOT_PATH]) expect(() => YAML.parse(pr.files[path]!)).not.toThrow()
  })

  test('workflow: existing nativelink-action pinned by SHA, never pull_request_target', () => {
    const wf = pr.files[WORKFLOW_PATH]!
    expect(wf).toContain('uses: TraceMachina/nativelink-action@e51b024c3ee565b35ec5d70e311186cf44b072f1')
    expect(wf).not.toMatch(/^\s*pull_request_target\s*:/m)
    const doc = YAML.parse(wf)
    expect(Object.keys(doc.on)).toEqual(['push', 'pull_request'])
    // Every `uses:` is pinned to a full commit SHA.
    for (const step of doc.jobs.build.steps) {
      if (step.uses && !step.uses.startsWith(receiptAction)) expect(step.uses).toMatch(/@[0-9a-f]{40}$/)
    }
    expect(wf).toContain('grpcs://${{ env.NATIVELINK_HOST }}:${{ env.NATIVELINK_PORT }}')
    expect(doc.jobs.build.env.NATIVELINK_HOST).toBe('cache.example.com')
    expect(doc.jobs.build.env.NATIVELINK_PORT).toBe(443)
  })

  test('cache steps are skipped when the secret is missing (fork PRs)', () => {
    const doc = YAML.parse(pr.files[WORKFLOW_PATH]!)
    const steps = doc.jobs.build.steps as { name?: string; uses?: string; if?: string }[]
    const action = steps.find((s) => s.uses?.startsWith('TraceMachina/nativelink-action'))!
    expect(action.if).toBe("env.HAS_CACHE_CREDENTIAL == 'true'")
    expect(steps.find((s) => s.name === 'Write mTLS client files')!.if).toBe("env.HAS_CACHE_CREDENTIAL == 'true'")
    expect(steps.find((s) => s.name === 'Build')!.if).toBeUndefined()
  })

  test('Copilot setup uses the agent port and the fixed job name', () => {
    const doc = YAML.parse(pr.files[COPILOT_PATH]!)
    expect(Object.keys(doc.jobs)).toEqual(['copilot-setup-steps'])
    expect(pr.files[COPILOT_PATH]).toContain('NATIVELINK_PORT: 8443')
  })

  test('Copilot uses a separate read-only bundle, probed before Bazel is configured', () => {
    const wf = pr.files[COPILOT_PATH]!
    expect(wf).toContain('secrets.NATIVELINK_READER_BUNDLE')
    expect(wf).not.toContain('secrets.NATIVELINK_CLIENT_BUNDLE')
    expect(wf.indexOf('openssl s_client')).toBeLessThan(wf.indexOf('--remote_cache='))
    expect(pr.body).toContain('NATIVELINK_READER_BUNDLE')
    expect(pr.body).toContain('make -C deploy reader CLIENT=copilot')
  })

  test('no secret material in any file or the PR body', () => {
    for (const text of [...Object.values(pr.files), pr.body]) {
      expect(text).not.toMatch(/-----BEGIN [A-Z ]*PRIVATE KEY-----/)
    }
    expect(pr.body).toContain('https://github.com/acme/robot/settings/secrets/actions')
    expect(pr.body).toContain('NATIVELINK_CLIENT_BUNDLE')
    expect(pr.body).toMatch(/## How to roll back/)
  })
})

describe('existing repository files', () => {
  test('appends to an existing .bazelrc and leaves an existing Copilot setup alone', async () => {
    const pr = render({ bazelrc: 'build --jobs=8\n', hasCopilotSetup: true })
    expect(pr.files[COPILOT_PATH]).toBeUndefined()
    expect(pr.files['.bazelrc']!.startsWith('build --jobs=8\n')).toBe(true)
    expect(pr.notes).toContain(`${COPILOT_PATH} already exists and was not changed.`)
    await expect(pr.files['.bazelrc']).toMatchFileSnapshot('__snapshots__/existing/.bazelrc')
    await expect(pr.body).toMatchFileSnapshot('__snapshots__/existing/PR_BODY.md')
  })

  test('does not add the .bazelrc section twice', () => {
    const pr = render({ bazelrc: `build --jobs=8\n${BAZELRC_MARKER} (added earlier) ---\n` })
    expect(pr.files['.bazelrc']).toBeUndefined()
  })

  test('every .bazelrc line added is a comment, a flag, or try-import', () => {
    const added = render().files['.bazelrc']!.split('\n').filter((l) => l.trim() !== '')
    for (const line of added) expect(line).toMatch(/^(#|build:nativelink --|try-import )/)
  })
})

describe('input validation', () => {
  test('rejects hostnames that could inject YAML', () => {
    expect(() => validateEndpoint({ ...endpoint, host: 'x.com\n  evil: 1' })).toThrow(/hostname/)
    expect(() => validateEndpoint({ ...endpoint, ciPort: 0 })).toThrow(/CI port/)
  })

  test('splitBundle needs two certificates and a key', () => {
    const cert = '-----BEGIN CERTIFICATE-----\nAAA\n-----END CERTIFICATE-----'
    const key = '-----BEGIN PRIVATE KEY-----\nBBB\n-----END PRIVATE KEY-----'
    const parts = splitBundle(`${cert}\n${cert.replace('AAA', 'CCC')}\n${key}\n`)
    expect(parts.caPem).toContain('AAA')
    expect(parts.certPem).toContain('CCC')
    expect(parts.keyPem).toContain('BBB')
    expect(() => splitBundle(cert)).toThrow(/two certificates/)
  })
})

describe('SSRF guard for Test connection', () => {
  test('private, loopback, link-local and CGNAT addresses are refused', async () => {
    const { isPrivateAddress } = await import('../src/connection-test.js')
    for (const a of ['10.0.0.1', '127.0.0.1', '169.254.169.254', '172.16.5.4', '192.168.1.1', '100.64.0.1', '0.0.0.0', '::1', 'fd00::1', 'fe80::1', '::ffff:10.1.2.3']) {
      expect(isPrivateAddress(a), a).toBe(true)
    }
    for (const a of ['168.220.86.66', '8.8.8.8', '2606:4700::1111']) expect(isPrivateAddress(a), a).toBe(false)
  })
})
