// Entry point for the receipt composite action. Reads inputs from the
// environment (set in action.yml), writes the job summary, records a cold
// baseline when this build qualifies, and posts or updates one PR comment.
//
// The cold baseline lives in a workflow artifact named `nativelink-baseline`,
// not in actions/cache: a cache entry saved from a pull request is visible only
// to that pull request, while artifacts can be read by any later run in the
// repository through the REST API.
import { existsSync, readFileSync, writeFileSync, appendFileSync, mkdtempSync } from 'node:fs'
import { execFileSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import path from 'node:path'
import {
  MARKER,
  baselineFrom,
  findBuildMetrics,
  isUsableBaseline,
  pickBaselineArtifact,
  renderComment,
  shouldComment,
  summarize,
  BASELINE_ARTIFACT,
} from './receipt.mjs'

const env = process.env
const bepFile = env.INPUT_BEP_FILE
const baselineFile = env.INPUT_BASELINE_FILE
const token = env.INPUT_GITHUB_TOKEN
const upgradeUrl = env.INPUT_UPGRADE_URL
const cacheEnabled = env.INPUT_CACHE_ENABLED === 'true'
const api = env.GITHUB_API_URL ?? 'https://api.github.com'

function setOutput(name, value) {
  if (env.GITHUB_OUTPUT) appendFileSync(env.GITHUB_OUTPUT, `${name}=${value}\n`)
}

const headers = {
  authorization: `Bearer ${token}`,
  accept: 'application/vnd.github+json',
  'x-github-api-version': '2022-11-28',
}

async function github(method, p, body) {
  const res = await fetch(`${api}${p}`, {
    method,
    headers: { ...headers, 'content-type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) throw new Error(`${method} ${p}: HTTP ${res.status} ${await res.text()}`)
  return res.status === 204 ? null : res.json()
}

/** Downloads the trusted baseline artifact, or returns null. */
async function fetchBaseline(repo, repositoryId) {
  const list = await github('GET', `/repos/${repo}/actions/artifacts?name=${BASELINE_ARTIFACT}&per_page=50`)
  const artifact = pickBaselineArtifact(list.artifacts, repositoryId)
  if (!artifact) return null
  // The download URL redirects to signed blob storage; fetch drops the
  // Authorization header on the cross-origin redirect.
  const res = await fetch(artifact.archive_download_url, { headers })
  if (!res.ok) throw new Error(`artifact download: HTTP ${res.status}`)
  const dir = mkdtempSync(path.join(tmpdir(), 'nl-baseline-'))
  const zip = path.join(dir, 'baseline.zip')
  writeFileSync(zip, Buffer.from(await res.arrayBuffer()))
  const text = execFileSync('unzip', ['-p', zip], { encoding: 'utf8' })
  const baseline = JSON.parse(text)
  if (!isUsableBaseline(baseline)) throw new Error('baseline artifact is not a version 2 wall-time baseline')
  console.log(`Using cold baseline from run ${artifact.workflow_run.id} (${artifact.created_at}).`)
  return baseline
}

async function main() {
  if (!bepFile || !existsSync(bepFile)) {
    console.log(`No BEP file at ${bepFile}; the build did not get far enough to produce a receipt.`)
    return
  }
  const stats = summarize(findBuildMetrics(readFileSync(bepFile, 'utf8')))
  const event =
    env.GITHUB_EVENT_PATH && existsSync(env.GITHUB_EVENT_PATH)
      ? JSON.parse(readFileSync(env.GITHUB_EVENT_PATH, 'utf8'))
      : {}
  const repo = env.GITHUB_REPOSITORY
  const repositoryId = event.repository?.id
  const pr = event.pull_request

  let baseline = null
  if (baselineFile && existsSync(baselineFile)) {
    baseline = JSON.parse(readFileSync(baselineFile, 'utf8'))
    if (!isUsableBaseline(baseline)) baseline = null
  } else {
    try {
      baseline = repo && repositoryId ? await fetchBaseline(repo, repositoryId) : null
    } catch (err) {
      console.log(`Could not read the baseline artifact: ${err.message}`)
    }
  }
  const commit = pr?.head?.sha ?? env.GITHUB_SHA ?? 'unknown'
  if (!baseline) {
    // No baseline yet: a build with no remote hits (cold cache, or built
    // without the cache) records its measured wall time.
    baseline = baselineFrom(stats, new Date().toISOString(), commit)
    if (baseline && baselineFile) {
      writeFileSync(baselineFile, JSON.stringify(baseline, null, 2) + '\n')
      setOutput('baseline-created', 'true')
      console.log(`Recorded cold baseline: ${baseline.coldWallMs} ms wall time over ${baseline.actions} executed actions.`)
    }
  }

  const body = renderComment({ stats, baseline, commit, upgradeUrl })
  setOutput('hit-rate', stats.hitRate.toFixed(4))
  setOutput('remote-hits', String(stats.remoteHits))
  setOutput('cacheable', String(stats.cacheable))

  if (!cacheEnabled) {
    if (env.GITHUB_STEP_SUMMARY) {
      appendFileSync(env.GITHUB_STEP_SUMMARY, `Built without the shared cache: ${stats.executed} actions ran, ${Math.round(stats.wallMs / 1000)} s.\n`)
    }
    console.log('Cache not used in this run: no comment.')
    return
  }
  if (env.GITHUB_STEP_SUMMARY) appendFileSync(env.GITHUB_STEP_SUMMARY, body.replace(MARKER, '') + '\n')
  if (!shouldComment({ cacheEnabled, pullRequest: pr, repository: repo })) {
    console.log(pr ? 'Pull request from a fork: no comment.' : 'Not a pull request: receipt written to the job summary only.')
    return
  }
  for (let page = 1; page <= 10; page++) {
    const comments = await github('GET', `/repos/${repo}/issues/${pr.number}/comments?per_page=100&page=${page}`)
    const mine = comments.find((c) => typeof c.body === 'string' && c.body.startsWith(MARKER))
    if (mine) {
      await github('PATCH', `/repos/${repo}/issues/comments/${mine.id}`, { body })
      console.log(`Receipt comment updated on #${pr.number}.`)
      return
    }
    if (comments.length < 100) break
  }
  await github('POST', `/repos/${repo}/issues/${pr.number}/comments`, { body })
  console.log(`Receipt comment created on #${pr.number}.`)
}

main().catch((err) => {
  // A receipt failure must not fail the build.
  console.log(`::warning title=NativeLink receipt::${err.message}`)
})
