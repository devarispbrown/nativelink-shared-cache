// Run: node --test actions/receipt/test
// Fixtures are real BEP files from building nativelink-demo-rust against the
// local cache (deploy/compose.yaml), trimmed to five events and scrubbed of
// local paths:
//   all-miss: empty cache, every cacheable action ran
//   all-hit:  same build after `bazel clean`, every action a remote hit
//   mixed:    after scripts/agent_edit.sh planner, `bazel clean`, rebuild
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  MARKER,
  baselineFrom,
  durationMs,
  wallTimeDifferenceMs,
  findBuildMetrics,
  renderComment,
  summarize,
} from '../src/receipt.mjs'

const fixture = (name) =>
  summarize(findBuildMetrics(readFileSync(new URL(`./fixtures/${name}.json`, import.meta.url), 'utf8')))

test('all-miss: nothing cached, everything executed', () => {
  const s = fixture('all-miss')
  assert.equal(s.cacheable, 789)
  assert.equal(s.remoteHits, 0)
  assert.equal(s.executed, 789)
  assert.equal(s.hitRate, 0)
  assert.ok(s.executedCpuMs > 0)
})

test('all-hit: every cacheable action is a remote hit', () => {
  const s = fixture('all-hit')
  assert.equal(s.cacheable, 789)
  assert.equal(s.remoteHits, 789)
  assert.equal(s.executed, 0)
  assert.equal(s.hitRate, 1)
})

test('mixed: edited crates execute, the rest hit', () => {
  const s = fixture('mixed')
  assert.equal(s.cacheable, 789)
  assert.equal(s.remoteHits, 782)
  assert.equal(s.executed, 7)
  assert.ok(s.hitRate > 0.99 && s.hitRate < 1)
})

test('baseline only from a build with no remote hits', () => {
  const miss = fixture('all-miss')
  const b = baselineFrom(miss, '2026-12-02T00:00:00Z', 'abcdef1234')
  assert.ok(b)
  assert.equal(b.version, 2)
  assert.equal(b.actions, 789)
  assert.equal(b.coldWallMs, miss.wallMs)
  assert.equal(b.commit, 'abcdef1234')
  assert.equal(baselineFrom(fixture('mixed'), 'x'), null)
  assert.equal(baselineFrom(fixture('all-hit'), 'x'), null)
})

test('time row is a measured wall-time difference against the cold build, never an estimate', () => {
  const hit = fixture('all-hit')
  const baseline = { version: 2, coldWallMs: hit.wallMs + 90000, actions: 789, commit: '1234567890', recordedAt: '2026-12-01T10:00:00Z' }
  assert.equal(wallTimeDifferenceMs(hit, baseline), 90000)
  assert.equal(wallTimeDifferenceMs(hit, null), null)
  assert.equal(wallTimeDifferenceMs(hit, { version: 1, cpuMsPerAction: 3000 }), null)
  const body = renderComment({ stats: hit, baseline, commit: 'abcdef1234', upgradeUrl: 'https://example.com/plans' })
  assert.ok(body.startsWith(MARKER))
  assert.match(body, /100\.0% \(789 of 789 cacheable actions\)/)
  assert.match(body, /1 min 30 s faster \(measured; cold build of `1234567` took .* on 2026-12-01, a different commit\)/)
  assert.doesNotMatch(body, /estimate|CPU/)
  assert.match(body, /`abcdef1`/)
  assert.equal(body.match(/https:\/\/example\.com\/plans/g).length, 1)
})

test('comment without a baseline says so instead of guessing', () => {
  const body = renderComment({ stats: fixture('mixed'), baseline: null, commit: 'x', upgradeUrl: 'u' })
  assert.match(body, /n\/a: no cold build recorded yet/)
})

test('baseline artifact: newest unexpired one from this repository, never from a fork', async () => {
  const { pickBaselineArtifact } = await import('../src/receipt.mjs')
  const art = (id, created, head, extra = {}) => ({
    id,
    name: 'nativelink-baseline',
    expired: false,
    created_at: created,
    workflow_run: { id, repository_id: 42, head_repository_id: head },
    ...extra,
  })
  const artifacts = [
    art(1, '2026-12-01T00:00:00Z', 42),
    art(2, '2026-12-03T00:00:00Z', 99), // from a fork: ignored
    art(3, '2026-12-02T00:00:00Z', 42),
    art(4, '2026-12-04T00:00:00Z', 42, { expired: true }),
    art(5, '2026-12-05T00:00:00Z', 42, { name: 'other' }),
  ]
  assert.equal(pickBaselineArtifact(artifacts, 42).id, 3)
  assert.equal(pickBaselineArtifact([art(2, 'x', 99)], 42), null)
  assert.equal(pickBaselineArtifact(undefined, 42), null)
})

test('comment only with the cache, only on same-repository pull requests', async () => {
  const { shouldComment } = await import('../src/receipt.mjs')
  const pr = (full) => ({ head: { repo: { full_name: full } } })
  assert.equal(shouldComment({ cacheEnabled: true, pullRequest: pr('a/b'), repository: 'a/b' }), true)
  assert.equal(shouldComment({ cacheEnabled: false, pullRequest: pr('a/b'), repository: 'a/b' }), false)
  assert.equal(shouldComment({ cacheEnabled: true, pullRequest: pr('fork/b'), repository: 'a/b' }), false)
  assert.equal(shouldComment({ cacheEnabled: true, pullRequest: undefined, repository: 'a/b' }), false)
})

test('disk cache hits count toward the hit rate and disqualify a cold baseline', () => {
  const miss = fixture('all-miss')
  // Same build served from setup-bazel's disk cache instead of the shared cache.
  const disk = { ...miss, diskHits: 789, executed: 0, hitRate: 1 }
  assert.equal(baselineFrom(disk, 't'), null)
  const partial = { ...miss, diskHits: 700, executed: 89 }
  assert.equal(baselineFrom(partial, 't'), null)
  const body = renderComment({ stats: { ...miss, remoteHits: 89, diskHits: 700, executed: 0, hitRate: 789 / 789 }, baseline: null, commit: 'x', upgradeUrl: 'u' })
  assert.match(body, /\| Actions executed \/ shared cache \/ disk cache \| 0 \/ 89 \/ 700 \|/)
})

test('upgrade link only when the shared cache served actions', () => {
  const miss = fixture('all-miss')
  const diskOnly = renderComment({ stats: { ...miss, remoteHits: 0, diskHits: 789, executed: 0, hitRate: 1 }, baseline: null, commit: 'x', upgradeUrl: 'https://example.com/plans' })
  assert.doesNotMatch(diskOnly, /example\.com\/plans/)
  assert.match(diskOnly, /shared cache served no actions/)
  const shared = renderComment({ stats: { ...miss, remoteHits: 38, diskHits: 741, executed: 10, hitRate: 779 / 789 }, baseline: null, commit: 'x', upgradeUrl: 'https://example.com/plans' })
  assert.match(shared, /example\.com\/plans\?src=receipt/)
})

test('a build without the cache qualifies as a cold baseline', () => {
  // all-miss had no remote cache configured hits; same shape as a no-secret run.
  assert.ok(baselineFrom(fixture('all-miss'), 't'))
})

test('durations and malformed input', () => {
  assert.equal(durationMs('2.349s'), 2349)
  assert.equal(durationMs(null), 0)
  assert.throws(() => durationMs('2 seconds'))
  assert.throws(() => findBuildMetrics('{"id":{}}\n'), /no BuildMetrics/)
  assert.throws(() => findBuildMetrics('not json\n'), /line 1 is not JSON/)
})
