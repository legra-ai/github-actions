"""No test can publish, whichever way it starts a program."""
import isolation
import ast
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

TESTS = Path(__file__).parent


class IsolationTests(unittest.TestCase):
    def setUp(self):
        # There is no crate and no repository here, so that a broken protection still publishes nothing.
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name

    def refused(self, command, **kwargs):
        """The exit code and error text of one command, started in every way."""
        kwargs = dict(cwd=self.directory, text=True, stderr=subprocess.PIPE, **kwargs)
        done = subprocess.run(command, **kwargs)
        yield done.returncode, done.stderr
        with subprocess.Popen(command, **kwargs) as process:
            text = process.stderr.read()
        yield process.returncode, text
        for call in [subprocess.check_output, subprocess.check_call]:
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                call(command, **kwargs)
            yield failure.exception.returncode, None

    def test_no_way_of_starting_it_reaches_the_real_cargo_publish(self):
        publish = 'cargo publish --allow-dirty'
        for command, kwargs in [(publish.split(), {}), (publish, {'shell': True}),
                                ('cargo +stable publish'.split(), {}), (['bash', '-c', publish], {}),
                                (publish.split(), {'env': dict(os.environ)})]:
            for code, text in self.refused(command, **kwargs):
                with self.subTest(command=command):
                    self.assertEqual(code, isolation.REFUSED)
                    if text is not None:
                        self.assertIn('The tests may not run: cargo', text)

    def test_nothing_else_that_writes_to_a_registry_or_to_github_runs(self):
        for command in ['cargo yank example', 'cargo owner --add someone', 'cargo login', 'cargo install example',
                        'gh release create v1', 'gh api graphql', 'npm publish', 'pnpm publish', 'uv publish',
                        'twine upload example', 'docker push example']:
            with self.subTest(command):
                self.assertEqual({code for code, _ in self.refused(command.split())}, {isolation.REFUSED})

    def test_git_pushes_to_local_repositories_only(self):
        subprocess.run(['git', 'init', '--quiet'], cwd=self.directory, check=True)
        for remote in ['https://example.invalid/a.git', 'ssh://git@example.invalid/a.git', 'git@example.invalid:a.git']:
            with self.subTest(remote):
                done = subprocess.run(['git', 'ls-remote', remote], cwd=self.directory, text=True, capture_output=True)
                self.assertNotEqual(done.returncode, 0)
                self.assertRegex(done.stderr, "transport '(https|ssh)' not allowed")

    def test_there_is_no_login(self):
        self.assertEqual(list(isolation.ISOLATION.cargo_home.glob('credentials*')), [])
        self.assertEqual([name for name in os.environ if isolation.SECRET.search(name.upper())], [])
        self.assertEqual(Path.home(), isolation.ISOLATION.home)

    def test_the_real_cargo_reaches_no_registry(self):
        # `search` only reads, so it is safe to ask even if the address were right.
        real = subprocess.check_output(['rustup', 'which', 'cargo'], text=True).strip()
        done = subprocess.run([real, 'search', 'serde'], cwd=self.directory, text=True, capture_output=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('proxy.invalid', done.stderr)

    def test_every_test_file_is_isolated_before_anything_else(self):
        for path in sorted(TESTS.glob('test_*.py')):
            with self.subTest(path.name):
                body = ast.parse(path.read_text()).body
                first = next(node for node in body if not isinstance(node, ast.Expr))
                self.assertIsInstance(first, ast.Import)
                self.assertEqual([name.name for name in first.names], ['isolation'])


if __name__ == '__main__':
    unittest.main()
