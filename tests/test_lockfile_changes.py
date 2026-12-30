"""A library is not released when only its lockfile changed; whatever ships the lockfile is."""

import isolation
import importlib.util
import os
import pathlib
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ACTIONS = pathlib.Path(__file__).parents[1] / '.github/actions'
MODULE = ACTIONS / 'lockfile_changes.py'
only_lockfiles = runpy.run_path(str(MODULE))['only_lockfiles']
spec = importlib.util.spec_from_file_location('release_lockfile', ACTIONS / 'prepare-cargo-release/release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

LIBRARY = '[package]\nname="example"\nversion="1.2.3"\n'
BINDINGS = '[package]\nname="bindings"\nversion="0.0.0"\npublish=false\n[lib]\ncrate-type=["cdylib"]\n'


class LockfileChangeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        previous = pathlib.Path.cwd()
        os.chdir(self.directory.name)
        self.addCleanup(os.chdir, previous)
        self.git('init', '-b', 'main')
        self.git('config', 'user.name', 'Release test')
        self.git('config', 'user.email', 'release@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'core.hooksPath', '/dev/null')
        self.git('remote', 'add', 'origin', self.directory.name)
        env = patch.dict(os.environ, GITHUB_REF='refs/heads/main', GITHUB_REPOSITORY='owner/example',
                         RELEASE_PLAN_ONLY='true')
        env.start()
        self.addCleanup(env.stop)

    def git(self, *args):
        return subprocess.check_output(['git', *args], text=True, stderr=subprocess.DEVNULL).strip()

    def write(self, message, files):
        for name, contents in files.items():
            path = pathlib.Path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
        self.git('add', '.')
        self.git('commit', '--allow-empty', '-m', message)

    def released(self, files=None):
        self.write('chore(release): prepare 1.2.3',
                   {'Cargo.toml': LIBRARY, 'Cargo.lock': 'old', 'src/lib.rs': '', **(files or {})})
        self.git('-c', 'tag.gpgsign=false', 'tag', 'v1.2.3')

    def plan(self):
        with patch.object(release, 'release_pending', return_value=False), \
                patch.object(release, 'output') as output:
            release.prepare()
        return output.call_args.kwargs

    def assert_release(self, expected):
        plan = self.plan()
        self.assertEqual((plan['release'], plan['version'], plan['bump_level'], plan['approval_required']),
                         ('true', '1.2.4', 'patch', 'false') if expected
                         else ('false', '1.2.3', 'none', 'false'))

    def test_a_library_is_not_released_for_its_lockfile(self):
        self.released()
        self.write('build(deps): bump one', {'Cargo.lock': 'new'})
        self.write('ci(deps): bump an action', {'.github/workflows/ci.yml': 'new'})
        self.write('build(deps): bump two', {'Cargo.lock': 'newer'})
        self.assert_release(False)

    def test_a_later_change_releases_the_library_with_its_lockfile(self):
        self.released()
        self.write('build(deps): bump one', {'Cargo.lock': 'new'})
        self.write('fix(core): repair', {'src/lib.rs': '// repaired'})
        self.assert_release(True)

    def test_a_changed_requirement_releases_the_library(self):
        self.released()
        self.write('build(deps): require a newer tokio',
                   {'Cargo.toml': LIBRARY + '[dependencies]\ntokio="2"\n', 'Cargo.lock': 'new'})
        self.assert_release(True)

    def test_an_empty_change_keeps_its_meaning(self):
        self.released()
        self.git('commit', '--allow-empty', '-m', 'fix(release): publish again')
        self.assert_release(True)

    def test_what_contains_the_locked_dependencies_is_released(self):
        shipped = {
            'default executable': {'src/main.rs': ''},
            'extra executable': {'src/bin/tool.rs': ''},
            'declared executable': {'Cargo.toml': LIBRARY + '[[bin]]\nname="tool"\npath="tool.rs"\n'},
            'executable of a member': {'cli/Cargo.toml': LIBRARY, 'cli/src/main.rs': ''},
            'unpublished native bindings': {'node/Cargo.toml': BINDINGS},
        }
        for name, files in shipped.items():
            with self.subTest(name):
                self.git('checkout', '--orphan', name.replace(' ', '-'))
                self.git('tag', '-d', 'v1.2.3') if self.git('tag') else None
                self.released(files)
                self.write('build(deps): bump one', {'Cargo.lock': 'new'})
                self.git('branch', '-f', 'main')
                self.assert_release(True)
                self.git('rm', '-rfq', '.')

    def test_unpublished_tools_and_samples_do_not_make_a_library_an_executable(self):
        self.released({'xtask/Cargo.toml': LIBRARY + 'publish=false\n', 'xtask/src/main.rs': '',
                       'examples/demo/Cargo.toml': LIBRARY, 'examples/demo/src/main.rs': ''})
        self.write('build(deps): bump one', {'Cargo.lock': 'new'})
        self.assert_release(False)

    def test_a_prepared_version_is_finished(self):
        self.released()
        self.write('build(deps): bump one', {'Cargo.lock': 'new'})
        self.write('chore(release): prepare 1.2.4', {'Cargo.toml': LIBRARY.replace('1.2.3', '1.2.4')})
        self.assert_release(True)

    def test_a_merge_does_not_hide_its_changes(self):
        self.released()
        self.git('checkout', '-b', 'topic')
        self.write('fix(core): repair', {'src/lib.rs': '// repaired'})
        self.git('checkout', 'main')
        self.git('merge', '--no-ff', '-m', 'build(deps): merge the topic', 'topic')
        self.assert_release(True)

    def test_a_python_library_is_not_released_for_its_lockfile(self):
        self.write('chore(release): prepare 1.2.3', {
            'pyproject.toml': '[project]\nname="example"\nversion="1.2.3"\n', 'uv.lock': 'old'})
        self.git('-c', 'tag.gpgsign=false', 'tag', 'v1.2.3')
        self.write('build(deps): bump one', {'uv.lock': 'new'})
        with patch.dict(os.environ, RELEASE_MANIFEST_KIND='uv'):
            self.assert_release(False)

    def test_the_auto_bump_workflow_reads_the_same_rule(self):
        self.released()
        for contents, expected in [({'Cargo.lock': 'new'}, 'true'), ({'src/lib.rs': '// new'}, 'false')]:
            self.write('build(deps): bump one', contents)
            result = subprocess.check_output([sys.executable, str(MODULE), 'HEAD^', 'HEAD'], text=True)
            self.assertEqual(result.strip(), f'only-lockfiles={expected}')
        workflow = (ACTIONS.parent / 'workflows/cargo-auto-version-bump.yml').read_text(encoding='utf-8')
        self.assertIn("steps.lockfile.outputs.only-lockfiles == 'false'", workflow)
        self.assertIn('lockfile_changes.py HEAD^ HEAD', workflow)

    def test_only_lockfiles_count_as_a_lockfile_change(self):
        self.assertTrue(only_lockfiles(['Cargo.lock', 'bindings/uv.lock']))
        self.assertFalse(only_lockfiles(['Cargo.lock', 'Cargo.toml']))
        self.assertFalse(only_lockfiles([]))


if __name__ == '__main__':
    unittest.main()
