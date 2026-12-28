"""The planner is `cargo version-info plan`; its decisions are tested in that repository."""

import isolation
import json
import os
from pathlib import Path
import re
import runpy
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).parents[1]
ACTIONS = ROOT / '.github/actions'
ReleasePlan = runpy.run_path(str(ACTIONS / 'release_plan.py'))['ReleasePlan']


class ReleasePlanTests(unittest.TestCase):
    def test_patch_only_is_the_default_policy(self):
        action = (ACTIONS / 'prepare-cargo-release/action.yml').read_text(encoding='utf-8')
        release_bump = action.split('  release-bump:\n', 1)[1].split('\n  breaking-change-bump:', 1)[0]
        self.assertIn('default: patch', release_bump)
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text(encoding='utf-8')
        release_bump = workflow.split('      release-bump:\n', 1)[1].split('      breaking-change-bump:', 1)[0]
        self.assertIn('default: patch', release_bump)
        source = (ACTIONS / 'prepare-cargo-release/release.py').read_text(encoding='utf-8')
        self.assertIn("os.environ.get('RELEASE_BUMP', 'patch')", source)

    def test_planner_and_title_check_share_one_header_rule(self):
        pattern = json.loads((ACTIONS / 'conventional-commit/policy.json').read_text())['header_pattern']
        types = ['feat', 'fix', 'build', 'chore', 'docs', 'style', 'ci', 'refactor', 'perf', 'test', 'revert']
        headers = [f'{kind}(core): change' for kind in [*types, 'oops', 'Fix', 'wip']]
        headers += ['fix(a/b.c-d2)!: x', 'fix: no scope', 'fix(): empty', 'fix(Core): capital', 'fix(-a): dash',
                    'fix(core):no space', 'fix(core):  two spaces', 'fix(core)!!: marks', 'fix(core): ', 'Update']
        for header in headers:
            with self.subTest(header=header), tempfile.TemporaryDirectory() as directory:
                messages = Path(directory, 'messages.json')
                messages.write_text(json.dumps([header]))
                try:
                    ReleasePlan.read('--current', '1.0.0', '--latest', '1.0.0', '--messages', str(messages))
                    accepted = True
                except ValueError as error:
                    self.assertIn('Conventional Commit required', str(error))
                    accepted = False
                self.assertEqual(accepted, re.fullmatch(pattern, header) is not None)

    def test_a_missing_planner_is_an_error_and_never_an_absent_release(self):
        with patch.dict(os.environ, PATH=''), self.assertRaises(FileNotFoundError):
            ReleasePlan.read()


if __name__ == '__main__':
    unittest.main()
