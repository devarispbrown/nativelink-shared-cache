# patches

Diffs that the demo must apply before upstream merges them. Nothing else goes here.

Rules:

- The source of truth for each change is a branch on a fork of the upstream repository, opened as a PR against TraceMachina. A file here is a copy of that branch's diff.
- Name each file `<upstream-repo>-<short-topic>.patch`. Start it with the fork branch, the upstream PR link, and the upstream commit it applies to.
- Delete the file when upstream merges the PR and the demo pins a release that includes it.
- **License:** each patch keeps its upstream license, not this repo's license.
  - `nativelink-*.patch`: FSL-1.1-Apache-2.0 (TraceMachina/nativelink `LICENSE` at `e0b99223`).
  - `nativelink-action-*.patch`: BSL 1.1, the TraceMachina/nativelink-action `LICENSE` at `e51b024`. That repo's `package.json` says `FSL-1.1-Apache-2.0`; the `LICENSE` file governs.
- Upstream requires signed commits (TraceMachina/nativelink `CONTRIBUTING.md`, lines 105-121).
