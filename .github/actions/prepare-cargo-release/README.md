# Prepare tested release

Run after a full-history checkout of the workflow revision. Pass its `revision`
output to **every** validation, build and publication checkout. Only release when
`release` is `true` and all repository checks succeed. Main release workflows must
use one concurrency group with `cancel-in-progress: false`.

[`cargo version-info plan`](https://github.com/legra-ai/cargo-version-info#cargo-version-info-plan)
makes the release decision described here, for every manifest kind. This action
adds what needs GitHub: recovery of unfinished releases, the owner's approval, the
check for a stale main and the verified version commit.

The planner compares all commits since the latest reachable version tag. Under the
`conventional` policy, fixes and dependency changes produce a patch; `feat` a minor;
`!` or `BREAKING CHANGE` a major; the default `patch` policy caps all of them at a
patch. Documentation, style and CI-only changes do not
release, and neither do [lockfile-only changes of a library](#lockfile-only-changes). A higher stable manifest version is respected only while it covers every
commit since the latest published tag: the plan is always recomputed from that tag,
and when those commits need more than the manifest (for example an unpublished
`chore(release): prepare X.Y.Z` followed by a feature or breaking change), the
higher recomputed version wins. A pending version is never reused for commits it
did not plan. No tag baseline uses the manifest.
Every considered commit must match the scoped Conventional Commit policy shared
with PR-title and merge-time validation. Invalid headers fail, including during
manual bumps and initial releases; no unknown-message patch fallback exists.

With the default `manifest-kind: cargo`, `cargo version-info` prepares the version and its configured companion
files and GitHub's GraphQL API records a verified commit on main with an
expected-head guard. The `token` input must be the organisation's release-writer GitHub
App token, minted per run and scoped to the repository: the App is a bypass
actor on the main rulesets (the review gate exists for outside contributors),
and its push starts the ordinary main pipeline, which resumes at that exact
prepared commit instead of preparing again. A main checkout that is no longer
the remote head never prepares anything. PR runs return their checked-out
revision without mutation.

Requires a full git checkout, Python 3.11+ and GitHub CLI. The Cargo backend also
requires Rust. The explicit `manifest-kind: uv` backend installs pinned uv and
does not invoke Cargo; the planner is a prebuilt binary that runs without it.
No publishing token is used here. Registry publication belongs exclusively to the
calling pipeline after its validation gate.

Prerelease manifests support numeric `alpha`, `beta`, and `rc` candidates.
A releasable change advances the candidate number within its intended version;
even a breaking change does not silently promote an alpha to a stable release.
Changing the intended version, channel, or promoting to stable is an explicit
manifest change. Stable manifests retain the usual major/minor/patch policy.

`tag-format: pep440` recognizes existing Python tags such as `v0.2.0a1`
as Cargo version `0.2.0-alpha.1`; the default `semver` recognizes
`v0.2.0-alpha.1`. These are alternative repository policies, not aliases:
the planner uses only the selected spelling and never retags historical releases.
With the Cargo backend, outputs carry the Cargo semantic version; companion hooks
synchronize Python's PEP 440 spelling before the verified version commit.

## Lockfile-only changes

Users of a library never receive its lockfile: Cargo and Python installers resolve
the dependencies in the consuming project. A new version of a library is therefore
not prepared when every releasable commit since the latest tag changes only
`Cargo.lock` or `uv.lock`. The updates are still merged and tested, and are part of
the next release. A changed version requirement in a manifest does release.

The source decides what is a library. A repository keeps releasing for its lockfile
when it has a publishable package with an executable, or any `cdylib` or `staticlib`,
such as native bindings: users install those with the locked dependencies inside.
Packages below `tests`, `examples`, `benches`, `fuzz` and `fixtures` do not count.
A version that is already prepared or tagged is always finished.

## Static Python projects

Set `manifest-kind: uv` in both preparation and `tag-tested-release`. This reads
the static `[project].version` in `pyproject.toml` and updates it through native
`uv version VERSION --no-sync`, retaining the updated `uv.lock` in the same
verified version commit. No virtual environment or project build is needed.
`uv.lock` must already exist. The output `version` is the actual Python manifest
spelling, such as `0.2.0a2`; stable versions keep their usual `0.2.0` spelling.

The same release policy and recovery guards apply. Numeric `a`, `b` and `rc`
candidates map explicitly to its existing alpha/beta/rc policy; breaking changes
advance a candidate rather than promoting it. Select the repository's existing
tag spelling with `tag-format: pep440` or `semver`; neither is inferred. Epochs,
post/dev/local versions, dynamic or malformed versions and unknown manifest kinds
are rejected. There is no manifest fallback, dummy Cargo file or second publisher.

## Release approval

Patch releases are fully automatic. Every **minor** and **major** release never
writes a version commit or authorizes publication without an explicit review by
`jgeluk`. The bump level is classified against the latest published tag (the
`bump-level` output: `none`, `patch`, `minor` or `major`). This includes manually
raised manifests, initial releases (`0.1.0` is a minor, `1.0.0` a major), the first
prerelease of a new minor or major series, promotion of a prerelease to its stable
`X.Y.0` / `X.0.0`, and retries of unfinished releases. Candidate increments within
one series (`1.3.0-rc.1` to `1.3.0-rc.2`) are patch-level. General implementation,
merge, or release approval does not suffice.

Call this action first with `plan-only: 'true'` using a read-only token. The
`approval-required` output identifies plans needing review, and `bump-level`
names the level. This mode returns the proposed version and source but performs
no version write.

For those plans, run a job in a protected GitHub environment named
`release-approval` (select it conditionally, for example
`environment: ${{ needs.plan.outputs.approval-required == 'true' && 'release-approval' || '' }}`,
so the job always runs and no descendant inherits a skipped ancestor), configured with `jgeluk` as required reviewer and administrator
bypass disabled. Name the job with the level and proposed version and show the
workflow source SHA. For a uv project, VERSION uses the Python manifest spelling
shown by the plan. Approving that environment is the whole approval; no review
comment is required.

Run normal preparation only after that job succeeds (or is skipped because the
plan needs no approval). The action reads GitHub's review history for the current
run and checks the human identity and environment of the approval; any
rejected review in the run blocks it. It does not accept a
Boolean approval input. The calling workflow needs `actions: read` for this
lookup. Do not approve the environment through an agent using the owner's
credentials without the user's explicit approval of that specific release and
source.

The shared `cargo-maintenance.yml` workflow applies the same gate itself: its
`approval` job runs in the caller's `release-approval` environment and verifies
the review before both the version commit and publication. Callers must grant
`actions: read`. Because maintenance writes the version commit in one run and
publishes from that commit's own run, each of those runs asks for its own
review naming its own source SHA.

Keep the existing non-cancelling main concurrency group. If main advances
before preparation, the existing expected-head checks prevent stale publication.
Plan-only results must never be wired directly into publication.

## Zero-user pre-production models

Repositories whose owner has explicitly chosen minor releases for breaking
changes set `breaking-change-bump: minor` on **both** read-only planning and normal
preparation. Breaking markers remain accurate: they select a minor under this
policy instead of silently increasing the major number. Fixes remain patches,
features remain minors, and prereleases stay within their candidate series.
Only `major` and `minor` are valid settings; invalid policies fail.

The default remains `major` for repositories without that explicit policy.
Breaking changes planned as minors under this policy still require the explicit
minor release approval, as does any actual major-number increase, including
manual manifests and initial releases. This option does not
authorize renumbering published versions or lowering the manifest behind a tag.

## Patch-only releases (default)

The legra-ai repositories are pre-production with no outside users, so
`release-bump` defaults to `patch` in both this action and the shared
`cargo-maintenance.yml` workflow. A repository that has outside users selects
`release-bump: conventional` explicitly, in both the read-only plan and release
preparation (or once in `cargo-maintenance.yml`). Patch-only selection validates every Conventional Commit first,
then caps each automatic releasable increment at a patch, including features and
breaking changes. Retain accurate breaking-change markers. Documentation, style
and CI changes alone still do not trigger publication.

This policy does not override a deliberately higher manifest version, accept a
manifest behind its latest tag, promote a prerelease candidate, or bypass minor or
major release approval. It changes version selection only, never the tested-revision,
publication, recovery or signing gates.
