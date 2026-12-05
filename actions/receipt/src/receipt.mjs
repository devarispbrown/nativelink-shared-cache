// Build receipt: parse a Bazel Build Event Protocol JSON file and summarize
// cache use. The source of truth is BuildMetrics.actionSummary (docs/RECON.md
// Q8): runnerCount separates "remote cache hit" from "disk cache hit" and from
// actions that ran; timingMetrics.wallTimeInMs is the build's wall time.
//
// No dependencies: the BEP file written by --build_event_json_file is one JSON
// object per line (Bazel 9.3.3 help: "a JSON serialisation of the build event
// protocol").

export const MARKER = '<!-- nativelink-receipt -->'

/** Runner names that are not cacheable actions. */
const NOT_CACHEABLE = new Set(['total', 'internal'])

/**
 * Parses a protobuf JSON Duration ("2.349s") into milliseconds.
 * Returns 0 for null or missing values.
 */
export function durationMs(value) {
  if (value === null || value === undefined) return 0
  const match = /^(-?\d+(?:\.\d+)?)s$/.exec(String(value))
  if (!match) throw new Error(`not a protobuf Duration: ${value}`)
  return Math.round(Number(match[1]) * 1000)
}

/** Reads the BuildMetrics event out of BEP JSON text. */
export function findBuildMetrics(bepText) {
  let metrics = null
  const lines = bepText.split('\n')
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim()
    if (line === '') continue
    let event
    try {
      event = JSON.parse(line)
    } catch (err) {
      throw new Error(`BEP line ${i + 1} is not JSON: ${err.message}`)
    }
    if (event.buildMetrics) metrics = event.buildMetrics
  }
  if (!metrics) throw new Error('no BuildMetrics event in the BEP file (did the build finish?)')
  return metrics
}

/** Cache numbers for one build. */
export function summarize(buildMetrics) {
  const summary = buildMetrics.actionSummary ?? {}
  const runners = new Map()
  for (const r of summary.runnerCount ?? []) {
    runners.set(r.name, (runners.get(r.name) ?? 0) + Number(r.count ?? 0))
  }
  let cacheable = 0
  for (const [name, count] of runners) {
    if (!NOT_CACHEABLE.has(name)) cacheable += count
  }
  const remoteHits = runners.get('remote cache hit') ?? 0
  const diskHits = runners.get('disk cache hit') ?? 0
  const executed = cacheable - remoteHits - diskHits

  let executedCpuMs = 0
  for (const a of summary.actionData ?? []) {
    executedCpuMs += durationMs(a.userTime) + durationMs(a.systemTime)
  }

  const timing = buildMetrics.timingMetrics ?? {}
  return {
    cacheable,
    remoteHits,
    diskHits,
    executed,
    // Both cache tiers count: the generated workflow runs setup-bazel's disk
    // cache next to the shared cache (docs/DECISIONS.md, 2026-12-02).
    hitRate: cacheable > 0 ? (remoteHits + diskHits) / cacheable : 0,
    wallMs: Number(timing.wallTimeInMs ?? 0),
    executedCpuMs,
  }
}

/**
 * A cold baseline comes from a build with no cache hits, remote or disk. It records
 * that build's measured wall time, so a later receipt can report a measured
 * wall-time difference, never an estimate.
 * Returns null when this build cannot serve as a baseline.
 */
export function baselineFrom(stats, recordedAt, commit) {
  if (stats.remoteHits !== 0 || stats.diskHits !== 0 || stats.executed <= 0 || !(stats.wallMs > 0)) return null
  return {
    version: 2,
    coldWallMs: stats.wallMs,
    actions: stats.executed,
    commit: String(commit ?? 'unknown'),
    recordedAt,
  }
}

/** True for a baseline this version can use. Version 1 held a CPU estimate and is ignored. */
export function isUsableBaseline(baseline) {
  return Boolean(baseline && baseline.version === 2 && baseline.coldWallMs > 0)
}

export const BASELINE_ARTIFACT = 'nativelink-baseline'

/**
 * Picks the baseline artifact to trust: the newest unexpired
 * `nativelink-baseline` artifact produced by a run whose head repository is
 * this repository. Artifacts from fork runs are ignored, so a fork cannot plant
 * a baseline. `artifacts` is the `artifacts` array of
 * GET /repos/{owner}/{repo}/actions/artifacts.
 */
export function pickBaselineArtifact(artifacts, repositoryId) {
  return (
    (artifacts ?? [])
      .filter(
        (a) =>
          a.name === BASELINE_ARTIFACT &&
          !a.expired &&
          a.workflow_run &&
          a.workflow_run.repository_id === repositoryId &&
          a.workflow_run.head_repository_id === repositoryId,
      )
      .sort((x, y) => String(y.created_at).localeCompare(String(x.created_at)))[0] ?? null
  )
}

/** Comment only when the cache was used and the PR comes from this repository. */
export function shouldComment({ cacheEnabled, pullRequest, repository }) {
  return Boolean(cacheEnabled && pullRequest && pullRequest.head?.repo?.full_name === repository)
}

/** Measured wall-time difference in ms (cold baseline minus this build), or null without a baseline. */
export function wallTimeDifferenceMs(stats, baseline) {
  if (!isUsableBaseline(baseline) || !(stats.wallMs > 0)) return null
  return baseline.coldWallMs - stats.wallMs
}

export function formatDuration(ms) {
  const totalSeconds = Math.round(ms / 1000)
  const m = Math.floor(totalSeconds / 60)
  const s = totalSeconds % 60
  return m > 0 ? `${m} min ${s} s` : `${s} s`
}

/**
 * Adds src=receipt to the upgrade link, so a trial request can be attributed
 * to the receipt without telemetry: the parameter is only seen if a person
 * clicks the link.
 */
export function withSource(url) {
  try {
    const u = new URL(url)
    u.searchParams.set('src', 'receipt')
    return u.toString()
  } catch {
    return url
  }
}

/** The PR comment body. Small on purpose: hit rate, counts, time, and one upgrade line when the shared cache served actions. */
export function renderComment({ stats, baseline, commit, upgradeUrl }) {
  const pct = (stats.hitRate * 100).toFixed(1)
  const diff = wallTimeDifferenceMs(stats, baseline)
  let diffCell
  if (diff === null) {
    diffCell = 'n/a: no cold build recorded yet (recorded from the first build with no cache hits)'
  } else {
    const cold = `cold build of \`${baseline.commit.slice(0, 7)}\` took ${formatDuration(baseline.coldWallMs)} on ${String(baseline.recordedAt).slice(0, 10)}`
    diffCell =
      diff >= 0
        ? `${formatDuration(diff)} faster (measured; ${cold}, a different commit)`
        : `${formatDuration(-diff)} slower (measured; ${cold}, a different commit)`
  }
  const lines = [
    MARKER,
    `**NativeLink cache receipt** for \`${String(commit).slice(0, 7)}\``,
    '',
    '| | |',
    '|---|---|',
    `| Cache hit rate | ${pct}% (${stats.remoteHits + stats.diskHits} of ${stats.cacheable} cacheable actions) |`,
    `| Actions executed / shared cache / disk cache | ${stats.executed} / ${stats.remoteHits} / ${stats.diskHits} |`,
    `| Wall time | ${formatDuration(stats.wallMs)} |`,
    `| Wall time vs. cold build | ${diffCell} |`,
    '',
    // The upgrade link appears only when the shared cache served at least one
    // action on this build, so the receipt never sells an upgrade on a build
    // the disk cache handled alone.
    stats.remoteHits > 0
      ? `Hit-rate history across pull requests is part of the paid self-serve plan: [plans](${withSource(upgradeUrl)}).`
      : 'The shared cache served no actions on this build; every hit came from the disk cache.',
  ]
  return lines.join('\n')
}
