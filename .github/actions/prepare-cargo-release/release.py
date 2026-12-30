"""Prepare one signed release revision for all downstream validation jobs."""

import base64
import dataclasses
import json
import os
import pathlib
import re
import runpy
import subprocess
import sys

ACTIONS = pathlib.Path(__file__).resolve().parents[1]
ReleaseManifest = runpy.run_path(str(ACTIONS / 'release_manifest.py'))['ReleaseManifest']
ReleasePlan = runpy.run_path(str(ACTIONS / 'release_plan.py'))['ReleasePlan']
LOCKFILE_CHANGES = runpy.run_path(str(ACTIONS / 'lockfile_changes.py'))
CommitRange, SourceTree = LOCKFILE_CHANGES['CommitRange'], LOCKFILE_CHANGES['SourceTree']


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def output(**values):
    with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
        for key, value in values.items():
            stream.write(f'{key}={value}\n')


def release_pending(tag):
    result = subprocess.run(['gh', 'api', f'repos/{os.environ["GITHUB_REPOSITORY"]}/releases/tags/{tag}'],
                            capture_output=True, text=True)
    if result.returncode == 0:
        return json.loads(result.stdout)['draft']
    if 'HTTP 404' in result.stderr:
        return True
    raise RuntimeError(result.stderr)


APPROVAL_ENVIRONMENT = 'release-approval'
APPROVAL_LEVELS = ('minor', 'major')


def require_release_approval(level, version):
    """Accept only the owner's approval of this run's release-approval environment."""
    if level not in APPROVAL_LEVELS:
        raise ValueError(f'No approval exists for bump level {level!r}')
    repository = os.environ['GITHUB_REPOSITORY']
    run_id = os.environ['GITHUB_RUN_ID']
    source = os.environ['GITHUB_SHA']
    if not re.fullmatch(r'[0-9a-f]{40}', source) or not run_id.isdecimal():
        raise ValueError('Invalid workflow approval identity')
    review_environment = dict(os.environ, GH_TOKEN=os.environ['RELEASE_APPROVAL_TOKEN'])
    reviews = json.loads(gh_api(f'repos/{repository}/actions/runs/{run_id}/approvals',
                               env=review_environment))
    if any(review['state'] == 'rejected'
           and any(environment['name'] == APPROVAL_ENVIRONMENT
                   for environment in review['environments'])
           for review in reviews):
        raise ValueError(f'{level.capitalize()} release requires explicit approval; '
                         f'this run has a rejected review')
    for review in reviews:
        if (review['state'] == 'approved'
                and review['user']['login'] == 'jgeluk'
                and review['user']['type'] == 'User'
                and any(environment['name'] == APPROVAL_ENVIRONMENT
                        for environment in review['environments'])):
            return
    raise ValueError(f'{level.capitalize()} release {version} requires explicit approval by jgeluk '
                     f'in the {APPROVAL_ENVIRONMENT} environment')


def complete_plan(plan, current, manifest_kind='cargo'):
    """Expose a read-only decision or enforce approval before any release mutation."""
    manifest = ReleaseManifest(manifest_kind)
    version = manifest.manifest_version(plan.version)
    if os.environ.get('RELEASE_PLAN_ONLY', 'false') == 'true':
        output(revision=plan.revision, release=str(plan.release).lower(), version=version,
               bump_level=plan.bump_level, approval_required=str(plan.approval_required).lower())
        return
    if plan.approval_required:
        require_release_approval(plan.bump_level, version)
    revision = plan.revision
    if plan.release and plan.version != current:
        revision = write_release_commit(revision, version, manifest_kind=manifest_kind)
    output(revision=revision, release=str(plan.release).lower(), version=version)


def plan_release(manifest, current, *arguments):
    """Ask the shared planner about the checked-out revision."""
    return ReleasePlan.read('--manifest-path', manifest.path, '--current', current,
                            '--tag-format', os.environ.get('RELEASE_TAG_FORMAT', 'semver'),
                            *arguments)


def only_updates_lockfile(plan, tagged, current):
    """Whether the planned new version of a library would differ only in its lockfile."""
    if not plan.release or not tagged.tag or tagged.version != current or plan.version == current:
        # A first release, or a version that is already prepared: always finish it.
        return False
    if SourceTree(plan.revision).ships_lockfile():
        return False
    messages = CommitRange(tagged.revision, plan.revision).messages_beyond_lockfiles()
    return not ReleasePlan.releasable(current, messages)


def prepare():
    manifest_kind = os.environ.get('RELEASE_MANIFEST_KIND', 'cargo')
    manifest = ReleaseManifest(manifest_kind)
    source = run('git', 'rev-parse', 'HEAD')
    if os.environ['GITHUB_REF'] != 'refs/heads/main':
        output(revision=source, release='false', version='')
        return
    remote = run('git', 'ls-remote', 'origin', 'refs/heads/main').split()[0]
    if source != remote:
        subprocess.run(['git', 'fetch', 'origin', remote], check=True)
        parent = run('git', 'rev-parse', f'{remote}^')
        message = run('git', 'log', '-1', '--format=%B', remote)
        if parent == source and message.startswith('chore(release): prepare ') and f'Release source: {source}' in message:
            # Resume the exact version commit an earlier attempt already wrote.
            subprocess.run(['git', 'checkout', '--detach', remote], check=True)
            source = remote
        else:
            # A newer main run includes these changes; never publish a stale base.
            output(revision=source, release='false', version='')
            return
    current = manifest.policy_version(manifest.version())
    tagged = plan_release(manifest, current, '--tagged')
    if tagged.tag and release_pending(tagged.tag):
        # Finish a partial multi-registry release at its immutable source before
        # advancing the version, even if newer main commits have arrived.
        complete_plan(tagged, tagged.version, manifest_kind=manifest_kind)
        return
    plan = plan_release(manifest, current,
                        '--release-bump', os.environ.get('RELEASE_BUMP', 'patch'),
                        '--breaking-change-bump',
                        os.environ.get('RELEASE_BREAKING_CHANGE_BUMP', 'major'))
    if only_updates_lockfile(plan, tagged, current):
        print(f'No release: since {tagged.tag} only lockfiles changed, which users of a library never receive')
        plan = dataclasses.replace(plan, release=False, version=current, bump_level='none',
                                   approval_required=False)
    complete_plan(plan, current, manifest_kind=manifest_kind)


def gh_api(*args, **kwargs):
    result = subprocess.run(['gh', 'api', *args], capture_output=True, text=True, **kwargs)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout


def write_release_commit(source, version, manifest_kind='cargo'):
    """Record the version commit on main with an expected-head guard.

    `GH_TOKEN` must be the authorized release writer (the organisation's
    release-writer GitHub App, minted per run and scoped to this repository):
    it bypasses the review gate that exists for outside contributors, and its
    push starts the ordinary main pipeline, which then finds the prepared
    version and resumes at this exact commit.
    """
    manifest = ReleaseManifest(manifest_kind)
    manifest.bump(version)
    # Release lockfiles bind validation and publication to one dependency graph,
    # including libraries that previously ignored Cargo.lock in development.
    paths = manifest.release_paths(run('git', 'diff', '--name-only').splitlines())
    additions = [{'path': path, 'contents': base64.b64encode(pathlib.Path(path).read_bytes()).decode()}
                 for path in paths]
    payload = {
        'query': 'mutation($input: CreateCommitOnBranchInput!) { createCommitOnBranch(input: $input) { commit { oid } } }',
        'variables': {'input': {
            'branch': {'repositoryNameWithOwner': os.environ['GITHUB_REPOSITORY'], 'branchName': 'main'},
            'expectedHeadOid': source,
            'message': {'headline': f'chore(release): prepare {version}', 'body': f'Release source: {source}'},
            'fileChanges': {'additions': additions},
        }},
    }
    response = json.loads(gh_api('graphql', '--input', '-', input=json.dumps(payload)))
    if response.get('errors'):
        raise RuntimeError(response['errors'])
    return response['data']['createCommitOnBranch']['commit']['oid']

def write_summary():
    """Show the read-only proposal and, for minor or major, that approval is required."""
    version = os.environ['PROPOSED_VERSION']
    level = os.environ['BUMP_LEVEL']
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
        summary.write(f'Proposed version: {version} ({level})\n\n')
        if os.environ['APPROVAL_REQUIRED'] == 'true':
            summary.write(f'This {level} release requires your explicit approval in the '
                          f'{APPROVAL_ENVIRONMENT} environment.\n')


def verify_approval():
    """Check the owner's review from inside the approval-environment job itself."""
    require_release_approval(os.environ['RELEASE_BUMP_LEVEL'], os.environ['RELEASE_VERSION'])


COMMANDS = {'prepare': prepare, 'summary': write_summary, 'verify-approval': verify_approval}

if __name__ == '__main__':
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and sys.argv[1] not in COMMANDS):
        raise SystemExit(f'usage: release.py [{"|".join(COMMANDS)}]')
    COMMANDS[sys.argv[1] if len(sys.argv) == 2 else 'prepare']()
