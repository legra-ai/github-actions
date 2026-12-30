"""Which changes only update a lockfile, and whether the users of a release receive that lockfile.

Cargo and Python installers ignore the lockfile inside a library: the consuming project resolves
the dependencies itself. A release that changes nothing else delivers nothing. An executable, a
native binding or a compiled wheel does contain the locked dependencies, so those still release.
"""

import subprocess
import sys
import tomllib
from pathlib import PurePosixPath

LOCKFILES = frozenset({'Cargo.lock', 'uv.lock'})
COMPILED_LIBRARIES = frozenset({'cdylib', 'staticlib'})
# Manifests below these directories belong to tests and samples, never to a published artifact.
UNPUBLISHED_DIRECTORIES = frozenset({'tests', 'examples', 'benches', 'fuzz', 'fixtures'})


def only_lockfiles(paths):
    """Whether a change touches lockfiles and nothing else; an empty change does not."""
    paths = list(paths)
    return bool(paths) and all(PurePosixPath(path).name in LOCKFILES for path in paths)


class SourceTree:
    """The tracked files of one revision in the current repository."""

    def __init__(self, revision):
        self.revision = revision
        self.paths = self.git('ls-tree', '-r', '-z', '--name-only', revision).split('\0')

    @staticmethod
    def git(*arguments):
        return subprocess.check_output(['git', *arguments], text=True, encoding='utf-8')

    def packages(self):
        """The directory and manifest of every Cargo package outside tests and samples."""
        for path in map(PurePosixPath, self.paths):
            if path.name == 'Cargo.toml' and not UNPUBLISHED_DIRECTORIES.intersection(path.parts):
                manifest = tomllib.loads(self.git('show', f'{self.revision}:{path}'))
                if 'package' in manifest:
                    yield path.parent, manifest

    def has_executable(self, directory, manifest):
        if manifest.get('bin'):
            return True
        if manifest['package'].get('autobins') is False:
            return False
        main, others = directory / 'src/main.rs', directory / 'src/bin'
        return any(path == main or others in path.parents for path in map(PurePosixPath, self.paths))

    def ships_lockfile(self):
        """Whether anything that users install was built from the lockfile."""
        for directory, manifest in self.packages():
            library = manifest.get('lib', {})
            kinds = library.get('crate-type', library.get('crate_type', []))
            # Native bindings reach their users through npm or PyPI, often with `publish = false`.
            if COMPILED_LIBRARIES.intersection(kinds):
                return True
            if manifest['package'].get('publish') not in (False, []) and self.has_executable(directory, manifest):
                return True
        return False


class CommitRange:
    """The commits after a released revision, up to and including another one."""

    def __init__(self, released, revision):
        self.commits = SourceTree.git('rev-list', f'{released}..{revision}').split()

    def messages_beyond_lockfiles(self):
        """Messages of the commits that change more than lockfiles."""
        messages = []  # bounded: the unreleased commits of one repository
        for commit in self.commits:
            # -m compares a merge with each parent, so a merge never hides a change.
            paths = SourceTree.git('diff-tree', '--root', '--no-commit-id', '--name-only',
                                   '-r', '-m', '-z', commit).split('\0')
            if not only_lockfiles(path for path in paths if path):
                messages.append(SourceTree.git('show', '-s', '--format=%B', commit).strip())
        return messages


def main(released, revision):
    """Print, as a GitHub Actions output, whether a library changed only its lockfile."""
    skipped = (not SourceTree(revision).ships_lockfile()
               and not CommitRange(released, revision).messages_beyond_lockfiles())
    print(f'only-lockfiles={str(skipped).lower()}')


if __name__ == '__main__':
    main(*sys.argv[1:])
