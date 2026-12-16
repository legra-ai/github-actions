# Merge tested Dependabot update

Use in a trusted `workflow_run` handler for complete CI. Never check out PR
code. The dedicated merge App needs contents/write, pull_requests/write, workflows/write and
administration/read. The workflow permission permits CI dependency updates. It must have no other write permissions. Pass its numeric
`app-id` as well as its installation `token`.

The merger skips draft pull requests before attempting a merge or branch
refresh. A missing draft status fails the run. For a ready pull request,
the merger revalidates its title and exact tested head. It verifies that
the current default branch is an ancestor and rechecks it before merging.
If the base advances, the merger requests a refresh pinned to the tested
head and waits for a new successful CI run. API failures are hard errors.

A client ancestry check alone cannot prevent main advancing before GitHub
processes the merge. The App must obey an active strict status-check ruleset
on main. The action verifies its token identity and that a strict checks rule
has no applicable bypass for it. GitHub then enforces base freshness atomically
with the merge, while the request's head SHA guards the tested head.

Use a separate release App for signed version preparation. The merge App may
bypass the review rule only; it must never bypass CI. The release writer's
identity is rejected if it is exempt from all strict checks rules.

The App-token merge starts main CI through the normal push event. No explicit
workflow dispatch is needed. Main still validates the prepared source before
publishing through the sole release pipeline.

Provisioning and rollout: [dedicated merge App](../../apps/dependency-merger.md).

Outdated tested heads are refreshed through GitHub’s update-branch API with an expected-head guard. The App update starts a new PR validation run; the earlier green result never authorizes the refreshed head. Conflicts and unproven ancestry remain explicit failures. A main-advance race at merge time also refreshes only after GitHub refuses the stale merge and the new base is verified.

The repository default branch comes from authenticated GitHub repository metadata. PR selection, ancestry checks and strict server-policy verification all use that same branch, including repositories whose default is master or a branch containing a slash. Missing metadata fails closed.
