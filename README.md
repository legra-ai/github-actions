# legra-ai/github-actions

[![License: CC BY-SA 4.0](https://img.shields.io/badge/license-CC%20BY--SA%204.0-lightgrey.svg)](LICENSE)

Reusable GitHub Actions for Rust CI/CD workflows.

## Overview

This repository contains reusable composite actions for common CI/CD tasks
in Rust projects. All actions provide caching and consistent behavior
across workflows.

## Available Actions

See [`.github/actions/README.md`](.github/actions/README.md) for complete
documentation of all available actions.

### Quick Links

- **[Setup Actions](.github/actions/README.md#setup-actions)** - Install
  development tools (cargo-binstall, cargo-edit, cocogitto, etc.)
- **[Version Management](.github/actions/README.md#version-management-actions)** -
  Get and calculate versions
- **[Changelog & Release](.github/actions/README.md#changelog--release-actions)** -
  Generate changelogs, PR logs, release pages, and badges
- **[Release Management](.github/actions/README.md#release-management-actions)** -
  Create releases, attach artifacts, update badges

## Usage

Reference actions using the path syntax:

```yaml
- name: Setup Cocogitto
  uses: legra-ai/github-actions/.github/actions/setup-cocogitto@main
  with:
    version: 6.5.0 # Optional, defaults to env var or 6.5.0

- name: Generate changelog
  uses: legra-ai/github-actions/.github/actions/generate-changelog@main
  with:
    revision: ${{ github.sha }}
```

## Versioning

- **Initial release**: `v0.0.1`
- Use `@main` until all bugs are ironed out
- After stabilization, bump to `v1.0.0` and use `@v1` going forward

## License

Creative Commons Attribution-ShareAlike 4.0 International

See [LICENSE](LICENSE) for details.

### Tested Cargo maintenance

Use `.github/workflows/cargo-maintenance.yml` for a Cargo repository whose root
package is `crate-name`. Every workspace member that publishes to crates.io is
packaged, tested from its archive, and published at the one shared version, in
intra-workspace dependency order (see `publish-tested-crate`); members with
`publish = false` are skipped.
Pin the reusable workflow reference to a reviewed 40-character shared-actions
commit. The workflow checks out its own policy at `job.workflow_sha`, so a
Dependabot workflow update cannot leave a second policy pin behind. Set `crate-name` and `kind`
(`library` or `binary`), and inherit the organization release secrets. PR jobs
require no secrets. Only main mints the repository-scoped release writer.

Callers provide `rust-toolchain.toml`, `rustfmt-toolchain`, `scripts/fmt.sh`, a
tracked lockfile, and integration tests included in every published crate alongside
both license files. Daily scheduled recovery and the shared trusted title / tested
Dependabot merge workflows belong in the caller. Remove old version/tag/manual
publishers when adopting this workflow.

Release mutation is split by revision. Planning is read-only. When a version
commit is needed, the run of the source revision writes it only after its own
tests and binary builds pass, and never publishes. The version commit's push starts
the release revision's own run, and only that run publishes, once its tests pass.
A caller's extra build jobs, such as native bindings, check out the run's own
revision. Make the reusable workflow call `needs:` all of them, and every artifact
is then gated on the exact revision those jobs validated. A tagged but unfinished
release is still completed by a later run, because only a publishing run creates
the tag.

A caller that also publishes language packages (npm, PyPI) builds and tests them
in jobs the reusable call `needs:`, then bundles them as one artifact holding
`release-packages.zip` (a `manifest.json` with `version`, `revision` and a
filename-to-SHA-256 `files` object, plus the packages). Pass its artifact name as
`release-packages` and `complete-release: false`. The publish job attaches the
bundle to the draft release before crates.io, only when its manifest names the
release revision; a resumed release keeps the original asset and verifies it, so
recovery never publishes packages tested at another revision. The workflow outputs
`publish`, `version` and `revision`; the caller's own publishing job runs when
`publish` is `true`, publishes the missing packages from the preserved asset,
verifies every registry, and only then publishes the draft. Until then a later run
resumes the release at its tag.

Minor and major releases wait for the owner's review in the caller's
`release-approval` environment (required reviewer `jgeluk`, no administrator
bypass) before both the version commit and publication; patch releases are fully
automatic. Callers must grant `permissions: actions: read` so the shared workflow
can verify the exact review. See the prepare action's release approval section.

All jobs check out the prepared source revision. Binary packages build six
platform archives before tagging/publishing, preserve original draft assets on
recovery, and execute public downloads on Linux, macOS and Windows. Package tests
run from extracted archives on all three systems, then from the public registry
before the GitHub draft is made public. Required-check policy and independent
release-health monitoring must also be configured; this workflow alone does not
certify a repository's maintenance policy.

Cargo maintenance stages the immutable policy checkout in `RUNNER_TEMP` before
any source validation or packaging. Cargo include rules can select ignored and
nested README files, so policy and build source must occupy separate trees.
The publisher independently rejects every uncommitted package input.

For features that are unsupported on a CI operating system, declare the exact
feature names in the package manifest:

```toml
[package.metadata.legra-ci.unsupported-features]
windows = ["jemalloc", "heap-profiling"]
```

Checkout and extracted-archive validation use the same declaration. Default
behavior is tested on every platform, and optional tests, doctests, Clippy and
documentation enable all supported features. Without a declaration, all features
remain enabled. Unknown platforms/features, inconsistent feature dependencies,
unsupported defaults and features excluded from all three CI platforms fail.

The `require-ci-success` action provides a stable required check for an existing
validation graph. Its job must use `if: always()`, depend on every existing
validation job, and pass `results: ${{ toJSON(needs) }}`. It accepts successful
jobs and intentionally skipped jobs only, requires at least one success, and
fails on cancelled, failed, unknown or malformed results. It does not replace
the underlying tests, linting or other validation jobs. It requires no token.

## Repository settings

[Repository settings policy](.github/repository-settings.json) declares managed
merge options and named rulesets. Tokenizer-core is the pilot. Its review rule
allows the repository admin and the dependency-merger App to bypass review
through a PR. Its separate checks rule has no bypass actors. The existing
tested-Dependabot workflow continues to use the dependency-merger App.

Install a dedicated GitHub App with repository Administration write on each
enrolled repository. In this repository, restrict the `repository-settings`
environment to the default branch. Set its `REPOSITORY_SETTINGS_APP_ID`
variable and `REPOSITORY_SETTINGS_APP_KEY` secret. Set the repository variable
`REPOSITORY_SETTINGS_ENABLED=true` to enable daily scans and manual runs.
Verify the plan, then set the environment variable
`REPOSITORY_SETTINGS_APPLY=true` to enable writes.

The job scopes each installation token to one repository. It compares and
updates the declared merge options and named rulesets, then reads them back.
Before adding a repository, review its effective organization rules and classic
branch protection. Retire superseded protections only after verifying that
their replacements are active. Existing workflows still define which checks
run and which Dependabot updates are eligible.
