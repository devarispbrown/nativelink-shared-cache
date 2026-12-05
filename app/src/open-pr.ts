// Opens the setup pull request in one repository: one commit on a new branch
// with every rendered file, through the Git Data API. Writes no secrets.
import type { ProbotOctokit } from 'probot'
import { BRANCH, COPILOT_PATH, renderSetupPr, type CacheEndpoint, type RepoState } from './render.js'

type Octokit = InstanceType<typeof ProbotOctokit>

/** Appears in every commit this app makes; identifies its own branch tips. */
export const COMMIT_MARKER = 'Added by NativeLink Self-Hosted Setup.'

export interface OpenPrResult {
  repo: string
  url: string
  created: boolean
  notes: string[]
}

async function readFile(octokit: Octokit, owner: string, repo: string, path: string, ref: string): Promise<string | null> {
  try {
    const res = await octokit.rest.repos.getContent({ owner, repo, path, ref })
    const data = res.data as { type?: string; content?: string; encoding?: string }
    if (data.type !== 'file' || data.content === undefined) return null
    return Buffer.from(data.content, (data.encoding as BufferEncoding) ?? 'base64').toString('utf8')
  } catch (err) {
    if ((err as { status?: number }).status === 404) return null
    throw err
  }
}

export async function openSetupPr(
  octokit: Octokit,
  fullName: string,
  endpoint: CacheEndpoint,
  receiptAction: string,
): Promise<OpenPrResult> {
  const [owner, repo] = fullName.split('/') as [string, string]

  const existing = await octokit.rest.pulls.list({ owner, repo, state: 'open', head: `${owner}:${BRANCH}` })
  if (existing.data.length > 0) {
    return { repo: fullName, url: existing.data[0]!.html_url, created: false, notes: ['A setup pull request is already open.'] }
  }

  const { data: repoData } = await octokit.rest.repos.get({ owner, repo })
  const base = repoData.default_branch
  const state: RepoState = {
    fullName,
    defaultBranch: base,
    bazelrc: await readFile(octokit, owner, repo, '.bazelrc', base),
    hasCopilotSetup: (await readFile(octokit, owner, repo, COPILOT_PATH, base)) !== null,
  }
  const pr = renderSetupPr({ endpoint, repo: state, receiptAction })

  const { data: ref } = await octokit.rest.git.getRef({ owner, repo, ref: `heads/${base}` })
  const { data: baseCommit } = await octokit.rest.git.getCommit({ owner, repo, commit_sha: ref.object.sha })

  const tree = await Promise.all(
    Object.entries(pr.files).map(async ([path, content]) => {
      const { data: blob } = await octokit.rest.git.createBlob({ owner, repo, content, encoding: 'utf-8' })
      return { path, mode: '100644' as const, type: 'blob' as const, sha: blob.sha }
    }),
  )
  const { data: newTree } = await octokit.rest.git.createTree({ owner, repo, base_tree: baseCommit.tree.sha, tree })
  const { data: commit } = await octokit.rest.git.createCommit({
    owner,
    repo,
    message: `${pr.title}\n\n${COMMIT_MARKER} No secrets are included.`,
    tree: newTree.sha,
    parents: [baseCommit.sha],
  })

  try {
    await octokit.rest.git.createRef({ owner, repo, ref: `refs/heads/${BRANCH}`, sha: commit.sha })
  } catch (err) {
    if ((err as { status?: number }).status !== 422) throw err
    // The branch exists. Move it only if its tip is a commit this app made
    // (left over from a closed PR); never overwrite someone else's branch.
    const { data: tipRef } = await octokit.rest.git.getRef({ owner, repo, ref: `heads/${BRANCH}` })
    const { data: tip } = await octokit.rest.git.getCommit({ owner, repo, commit_sha: tipRef.object.sha })
    if (!tip.message.includes(COMMIT_MARKER)) {
      throw new Error(`branch ${BRANCH} already exists and was not created by this app; delete or rename it, then try again`)
    }
    await octokit.rest.git.updateRef({ owner, repo, ref: `heads/${BRANCH}`, sha: commit.sha, force: true })
  }

  const { data: created } = await octokit.rest.pulls.create({
    owner,
    repo,
    head: BRANCH,
    base,
    title: pr.title,
    body: pr.body,
  })
  return { repo: fullName, url: created.html_url, created: true, notes: pr.notes }
}
