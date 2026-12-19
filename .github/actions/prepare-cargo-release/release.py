"""Prepare one signed release revision for all downstream validation jobs."""

import base64
import json
import os
import pathlib
import re
import runpy
import subprocess
import sys

ReleaseManifest = runpy.run_path(str(pathlib.Path(__file__).resolve().parents[1] / 'release_manifest.py'))['ReleaseManifest']


def version_tuple(value):
    match = re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(alpha|beta|rc)\.(0|[1-9]\d*))?', value)
    if not match:
        raise ValueError(f'Expected semantic version with optional alpha/beta/rc candidate, got {value!r}')
    major, minor, patch, channel, candidate = match.groups()
    return (int(major), int(minor), int(patch),
            {'alpha': 0, 'beta': 1, 'rc': 2, None: 3}[channel], int(candidate or 0))


def tag_version(tag, tag_format):
    if tag_format not in ('semver', 'pep440'):
        raise ValueError(f'Unsupported release tag format: {tag_format!r}')
    pattern = (r'v(\d+\.\d+\.\d+)(?:(a|b|rc)(\d+))?' if tag_format == 'pep440'
               else r'v(\d+\.\d+\.\d+)(?:-(alpha|beta|rc)\.(\d+))?')
    match = re.fullmatch(pattern, tag)
    if not match:
        return None
    base, channel, candidate = match.groups()
    if channel:
        channel = {'a': 'alpha', 'b': 'beta'}.get(channel, channel)
        base += f'-{channel}.{candidate}'
    version_tuple(base)
    return base


def next_version(current, latest, messages, breaking_change_bump='major', release_bump='conventional'):
    if release_bump not in ('conventional', 'patch'):
        raise ValueError(f'Invalid release bump policy: {release_bump!r}')
    if breaking_change_bump not in ('major', 'minor'):
        raise ValueError(f'Invalid breaking-change bump policy: {breaking_change_bump!r}')
    policy = json.loads((pathlib.Path(__file__).parent.parent / 'conventional-commit/policy.json').read_text())
    for message in messages:
        header = message.splitlines()[0] if message else ''
        if not re.fullmatch(policy['header_pattern'], header):
            raise ValueError(f'Conventional Commit required: {header!r}')
    current_tuple = version_tuple(current)
    if latest is None:
        return current
    if current_tuple > version_tuple(latest):
        if '-' in current:
            return current
        # A higher stable manifest is either a deliberate bump or an unpublished
        # pending version. Either way it must cover every commit since the last
        # published tag; never reuse it for commits it did not plan.
        planned = next_version(latest, latest, messages, breaking_change_bump, release_bump)
        if planned is not None and version_tuple(planned) > current_tuple:
            return planned
        return current
    if current_tuple < version_tuple(latest):
        raise ValueError('Manifest version is behind the latest release tag')
    level = 0
    for message in messages:
        header = message.splitlines()[0]
        if re.match(r'\w+(?:\([^\n]+\))?!:', header) or re.search(r'^BREAKING[ -]CHANGE:', message, re.M):
            level = max(level, 2 if breaking_change_bump == 'minor' else 3)
        elif re.match(r'feat(?:\([^\n]+\))?:', header):
            level = max(level, 2)
        elif not re.match(r'(?:docs|style|ci)\([^\n]+\):|chore\(release\):', header):
            level = max(level, 1)
    if release_bump == 'patch' and level:
        level = 1
    if '-' in current:
        if level == 0:
            return None
        base, candidate = current.rsplit('.', 1)
        return f'{base}.{int(candidate) + 1}'
    major, minor, patch = current_tuple[:3]
    return {0: None, 1: f'{major}.{minor}.{patch + 1}',
            2: f'{major}.{minor + 1}.0', 3: f'{major + 1}.0.0'}[level]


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


def bump_level(version, latest):
    """Classify a planned release against its published baseline: none, patch, minor or major."""
    if version is None:
        return 'none'
    candidate = version_tuple(version)
    baseline = version_tuple(latest) if latest is not None else (0, 0, 0, 3, 0)
    # Promoting a prerelease baseline to its stable X.0.0 / X.Y.0 is itself that release.
    promotion = candidate[3] == 3 and baseline[3] < 3
    if candidate[0] > baseline[0] or (promotion and candidate[0] > 0 and candidate[1:3] == (0, 0)):
        return 'major'
    if candidate[:2] > baseline[:2] or (promotion and candidate[1] > 0 and candidate[2] == 0):
        return 'minor'
    return 'patch'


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


def complete_plan(source, current, version, latest, manifest_kind='cargo'):
    """Expose a read-only decision or enforce approval before any release mutation."""
    manifest = ReleaseManifest(manifest_kind)
    target = manifest.manifest_version(version) if version is not None else None
    current_manifest = manifest.manifest_version(current)
    level = bump_level(version, latest)
    approval = level in APPROVAL_LEVELS
    if os.environ.get('RELEASE_PLAN_ONLY', 'false') == 'true':
        output(revision=source, release=str(version is not None).lower(),
               version=target or current_manifest, bump_level=level,
               approval_required=str(approval).lower())
        return
    if approval:
        require_release_approval(level, target)
    if version is None:
        output(revision=source, release='false', version=current_manifest)
    elif version == current:
        output(revision=source, release='true', version=target)
    else:
        if manifest_kind == 'cargo':
            revision = write_release_commit(source, target)
        else:
            revision = write_release_commit(source, target, manifest_kind=manifest_kind)
        output(revision=revision, release='true', version=target)


def release_messages(tag, manifest_path):
    if tag:
        revisions = [f'{tag}..HEAD']
    else:
        # An untagged repository can have setup history before it became a package.
        additions = run('git', 'log', '--first-parent', '--reverse', '--diff-filter=A',
                        '--format=%H', 'HEAD', '--', manifest_path).splitlines()
        if not additions:
            raise ValueError(f'Cannot find the first addition of release manifest {manifest_path}')
        _, *parents = run('git', 'rev-list', '--parents', '-n', '1', additions[0]).split()
        # It may also have merged pull requests before it allowed only squash
        # merges. The commits that a merge brings in are still checked.
        revisions = ['--no-merges', f'{parents[0]}..HEAD' if parents else 'HEAD']
    return [
        message.strip()
        for message in run('git', 'log', '--format=%B%x00', *revisions).split('\0')
        if message.strip()
    ]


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
    tag_format = os.environ.get('RELEASE_TAG_FORMAT', 'semver')
    tags = {tag: tag_version(tag, tag_format)
            for tag in run('git', 'tag', '--merged', 'HEAD', '--list', 'v*').splitlines()}
    tags = {tag: version for tag, version in tags.items() if version is not None}
    tag = max(tags, key=lambda item: version_tuple(tags[item])) if tags else None
    if tag and release_pending(tag):
        # Finish a partial multi-registry release at its immutable source before
        # advancing the version, even if newer main commits have arrived.
        previous = [version for name, version in tags.items() if name != tag]
        baseline = max(previous, key=version_tuple) if previous else None
        complete_plan(run('git', 'rev-parse', f'{tag}^{{commit}}'),
                      tags[tag], tags[tag], baseline, manifest_kind=manifest_kind)
        return
    messages = release_messages(tag, manifest.path)
    version = next_version(current, tags[tag] if tag else None, messages,
                           os.environ.get('RELEASE_BREAKING_CHANGE_BUMP', 'major'),
                           os.environ.get('RELEASE_BUMP', 'patch'))
    complete_plan(source, current, version, tags[tag] if tag else None,
                  manifest_kind=manifest_kind)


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
