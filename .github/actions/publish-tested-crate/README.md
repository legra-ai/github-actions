# Publish tested crate

Call after all checks pass, from the exact validated revision with the generated
Cargo.lock present. Supply `CARGO_REGISTRY_TOKEN` through the calling step's env.

Without `crate`, the action publishes every workspace member that publishes to
crates.io (`cargo metadata`: members with `publish = false`, or whose `publish`
list omits `crates-io`, are skipped). Members are ordered by their intra-workspace
dependencies; a path-only dev-dependency imposes no order, because Cargo strips
it from the package. A publishable member that requires a private member, or a
dependency cycle, fails before anything is uploaded. Every published member must
carry the release `version` (normally `workspace.package.version`). With
`crate`, only that member is published, which is the same set for a single-crate
repository.

For each crate in order, the action checks the public archive's VCS revision
against the validated SHA. If absent, it publishes via Cargo. Either way it then
waits up to 300 seconds until that archive identity is public and the version is
listed in the crates.io sparse index, before the next crate resolves against it.
A successful upload is not proof that the crate is publicly installable. An
unrelated existing version, a different source revision, or a registry error
fails immediately and publishes nothing further; only missing publication is
polled. A rerun therefore skips the crates already public from this revision and
finishes a partially published release. After the last crate, every crate is
verified again.

When crates.io refuses an upload because the account publishes too fast, the
action waits until the time that crates.io names and tries again, at most 45
minutes for all crates together; [upload-crate](../upload-crate/README.md) has
the details. Before each new attempt it looks whether the validated revision is
public already. If the job has a `timeout-minutes`, make it at least 90. Tokens of a GitHub App
are valid for one hour: create a new one for the steps after this action.

Each crate must retain `.cargo_vcs_info.json` in its package. Release completion
belongs after all registry publications; leave the GitHub release draft until then.
