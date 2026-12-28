"""Package validation covers every crates.io-publishable member and skips private ones."""
import isolation
import contextlib
import importlib.util
import json
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('workspace_package_policy',
    ROOT / '.github/actions/test-cargo-package/package_test.py')
POLICY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(POLICY)
POLICY_WORKSPACE = sys.modules['cargo_workspace']


class PackageWorkspaceTests(unittest.TestCase):
    def package(self, root, path, name, publish=None, dependencies=()):
        return {'name': name, 'version': '0.1.0', 'manifest_path': str(root / path), 'publish': publish,
                'features': {}, 'targets': [{'kind': ['lib']}],
                'dependencies': [{'name': dependency, 'path': str(root / dependency), 'kind': None,
                                  'req': '^0.1.0'} for dependency in dependencies]}

    def crates(self, root, packages):
        metadata = {'workspace_root': str(root), 'packages': packages}
        with patch.object(POLICY_WORKSPACE.subprocess, 'check_output', return_value=json.dumps(metadata)):
            return [crate.name for crate in POLICY.publishable_crates(root, {})]

    def test_private_members_are_skipped_independently_of_member_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            public = self.package(root, 'Cargo.toml', 'kernel')
            private = self.package(root, 'python/Cargo.toml', 'native', [], ['kernel'])
            self.assertEqual(self.crates(root, [private, public]), ['kernel'])
            self.assertEqual(self.crates(root, [public, private]), ['kernel'])

    def test_every_publishable_member_is_validated_dependencies_first(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(self.crates(root, [self.package(root, 'other/Cargo.toml', 'other', None, ['kernel']),
                                                self.package(root, 'Cargo.toml', 'kernel')]), ['kernel', 'other'])

    def test_workspace_without_publishable_member_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for packages in ([], [self.package(root, 'Cargo.toml', 'kernel', [])]):
                with self.subTest(packages=packages), self.assertRaises(ValueError):
                    self.crates(root, packages)

    def test_archive_path_uses_resolved_workspace_version(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'rust-toolchain.toml').write_text('[toolchain]\nchannel="1.99.1"\n')
            package = self.package(root, 'Cargo.toml', 'kernel')
            package['version'] = '0.1.0-alpha.1'
            crate = POLICY_WORKSPACE.WorkspaceCrate(package)
            class StopBeforeExtraction(Exception):
                pass
            with contextlib.chdir(root), patch.object(POLICY, 'publishable_crates', return_value=[crate]), \
                    patch.object(POLICY.subprocess, 'run'), \
                    patch.object(POLICY.tarfile, 'open', side_effect=StopBeforeExtraction) as archive:
                with self.assertRaises(StopBeforeExtraction):
                    POLICY.main()
            self.assertEqual(Path(archive.call_args.args[0]).name, 'kernel-0.1.0-alpha.1.crate')

    def test_every_checkout_command_names_the_selected_package(self):
        with tempfile.TemporaryDirectory() as directory:
            package = self.package(Path(directory), 'Cargo.toml', 'kernel')
            for command in POLICY.feature_commands(package):
                self.assertEqual(command[command.index('--package') + 1], 'kernel')

if __name__ == '__main__':
    unittest.main()
