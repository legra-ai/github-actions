"""Draft lookup must preserve identity and distinguish absence from API failure."""
import isolation
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('binary_release_lookup', ROOT / '.github/actions/build-tested-binary/binary.py')
binary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(binary)


class BinaryReleaseLookupTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, GITHUB_REPOSITORY='owner/example')
        env.start()
        self.addCleanup(env.stop)
        self.info = {'version': '1.2.3'}

    def lookup(self, value):
        return subprocess.CompletedProcess([], 0, json.dumps({'data': {'repository': {'release': value}}}), '')

    def test_existing_draft_is_retrieved_by_id_with_asset_digests(self):
        draft = {'id': 123, 'tag_name': 'v1.2.3', 'draft': True,
                 'assets': [{'name': 'binary.zip', 'digest': 'sha256:verified'}]}
        def api(args, **kwargs):
            if args[1:3] == ['api', 'graphql']:
                return self.lookup({'databaseId': 123})
            return subprocess.CompletedProcess(args, 1, '', 'gh: Not Found (HTTP 404)')
        with patch.object(binary.subprocess, 'run', side_effect=api), patch.object(binary, 'gh', return_value=json.dumps(draft).encode()) as fetch:
            self.assertEqual(binary.release(self.info), draft)
        fetch.assert_called_once_with('api', 'repos/owner/example/releases/123')

    def test_graphql_null_is_an_absent_release(self):
        with patch.object(binary.subprocess, 'run', return_value=self.lookup(None)):
            self.assertIsNone(binary.release(self.info))

    def test_api_failure_is_never_treated_as_an_absent_draft(self):
        for error in ['gh: Forbidden (HTTP 403)', 'gh: Not Found (HTTP 404)']:
            with self.subTest(error=error), patch.object(binary.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', error)):
                with self.assertRaises(RuntimeError):
                    binary.release(self.info)

    def test_resolved_release_cannot_change_the_requested_tag(self):
        other = {'id': 123, 'tag_name': 'v9.9.9', 'draft': True, 'assets': []}
        with patch.object(binary.subprocess, 'run', return_value=self.lookup({'databaseId': 123})), patch.object(binary, 'gh', return_value=json.dumps(other).encode()):
            with self.assertRaises(ValueError):
                binary.release(self.info)


if __name__ == '__main__':
    unittest.main()


class BinaryArchiveTargetSetTests(unittest.TestCase):
    """Regression: the upload count drifted from the build matrix (6 vs 5)."""

    def matrix_targets(self):
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        job = workflow.split('\n  binary:\n', 1)[1].split('\n  version:\n', 1)[0]
        return tuple(sorted(re.findall(r'target: ([a-z0-9_-]+)', job)))

    def test_expected_targets_match_the_binary_build_matrix(self):
        self.assertEqual(tuple(sorted(binary.BINARY_TARGETS)), self.matrix_targets())

    def archives(self, directory, targets):
        info = {'crate': 'cargo-example', 'version': '1.0.0', 'revision': 'a' * 40}
        output = Path(directory) / 'binary-artifacts'
        output.mkdir()
        for target in targets:
            binary_name = 'cargo-example' + ('.exe' if 'windows' in target else '')
            with zipfile.ZipFile(output / f'cargo-example-{target}.zip', 'w') as archive:
                archive.writestr(binary_name, b'bin')
                archive.writestr('release.json', json.dumps({**info, 'target': target, 'sha256': hashlib.sha256(b'bin').hexdigest()}))
        return {**info, 'target': 'x86_64-unknown-linux-gnu'}

    def upload(self, targets):
        with tempfile.TemporaryDirectory() as directory:
            info = self.archives(directory, targets)
            cwd = os.getcwd()
            os.chdir(directory)
            try:
                with patch.object(binary, 'release', return_value={'draft': True, 'assets': []}), \
                        patch.object(binary.subprocess, 'run') as run:
                    binary.upload(info)
                return run.call_count
            finally:
                os.chdir(cwd)

    def test_upload_accepts_exactly_the_build_matrix_archives(self):
        self.assertEqual(self.upload(self.matrix_targets()), len(self.matrix_targets()))

    def test_upload_rejects_a_missing_or_foreign_target(self):
        targets = self.matrix_targets()
        for wrong in (targets[1:], (*targets[1:], 'x86_64-apple-darwin')):
            with self.subTest(targets=wrong), self.assertRaises(ValueError):
                self.upload(wrong)
