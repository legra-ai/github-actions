"""Guard credential-free validation and immutable Cargo release ordering."""
import isolation
from pathlib import Path
import json
import re
import unittest

ROOT = Path(__file__).parents[1]


class MaintenanceTests(unittest.TestCase):
    def test_explicit_patch_policy_is_passed_to_both_preparation_paths(self):
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        for step in ['plan', 'prepare']:
            section = workflow.split(f'      - id: {step}\n', 1)[1].split('      - ', 1)[0]
            self.assertIn('RELEASE_BUMP: ${{ inputs.release-bump }}', section)
        self.assertIn('      release-bump:\n', workflow)
        release_bump = workflow.split('      release-bump:\n', 1)[1].split('      breaking-change-bump:', 1)[0]
        self.assertIn('default: patch', release_bump)
        action = (ROOT / '.github/actions/prepare-cargo-release/action.yml').read_text()
        self.assertIn('RELEASE_BUMP: ${{ inputs.release-bump }}', action)

    def test_repository_tests_with_hyphenated_names_are_executed(self):
        import subprocess
        import sys
        import tempfile
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        self.assertIn('run: python3 "$POLICY_ROOT/.github/scripts/run_repository_tests.py"', workflow)
        runner = ROOT / '.github/scripts/run_repository_tests.py'

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'scripts').mkdir()
            (root / 'scripts/test-commit-policy.py').write_text(
                "import pathlib, unittest\n"
                "class Contract(unittest.TestCase):\n"
                "    def test_runs(self):\n"
                "        pathlib.Path('executed').write_text('yes')\n")
            result = subprocess.run([sys.executable, str(runner)], cwd=root,
                                    capture_output=True, text=True)
            self.assertTrue((root / 'executed').exists(), result.stdout + result.stderr)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_release_preparation_uses_the_current_contract_tested_public_tool(self):
        expected = 'tool: cargo-version-info@1.0.69'
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        self.assertIn(expected, workflow)
        validation = (ROOT / '.github/workflows/release-action-tests.yml').read_text()
        platforms = validation.split('  package-isolation:\n', 1)[1]
        # Built with Cargo there: install-action needs unzip, absent on Windows images.
        self.assertIn('install cargo-version-info@1.0.69 --locked', platforms)
        self.assertIn("RELEASE_TOOL_CONTRACT: '1'", platforms)
        self.assertIn('test_release_write.py', platforms)
        action = (ROOT / '.github/actions/prepare-cargo-release/action.yml').read_text()
        self.assertIn(expected, action)
        # The uv backend plans with the same tool, so its installation has no condition.
        self.assertRegex(action, r"- uses: taiki-e/install-action@\S+ # \S+\n      with:\n        tool: cargo-version-info@")
        for path in ['.github/actions/monitor-release/action.yml', '.github/workflows/release-health.yml',
                     '.github/workflows/release-action-tests.yml']:
            self.assertIn(expected, (ROOT / path).read_text(), path)
        self.assertNotIn('@main', action)

    def test_minor_and_major_writes_and_publication_wait_for_owner_approval(self):
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        approval = workflow.split('\n  approval:\n', 1)[1].split('\n  test:\n', 1)[0]
        self.assertIn("'release-approval' || '' }}", approval)
        self.assertIn("needs.prepare.outputs.approval-required == 'true' &&", approval)
        self.assertNotIn('\n    if:', approval, 'a skipped approval job would skip every descendant')
        verify = approval.split('- name: Verify the exact owner approval\n', 1)[1]
        self.assertIn("if: needs.prepare.outputs.approval-required == 'true'", verify)
        self.assertIn('release.py" verify-approval', verify)
        self.assertIn('actions: read', approval)
        gate = "needs.approval.result == 'success'"
        for job, following in [('version', 'publish'), ('publish', 'installed-binary')]:
            section = workflow.split(f'\n  {job}:\n', 1)[1].split(f'\n  {following}:\n', 1)[0]
            with self.subTest(job=job):
                self.assertIn('needs: [prepare, approval, test, binary]', section)
                self.assertIn(gate, section)
        version = workflow.split('\n  version:\n', 1)[1].split('\n  publish:\n', 1)[0]
        self.assertIn('RELEASE_APPROVAL_TOKEN: ${{ github.token }}', version)
        self.assertNotIn('major-release', workflow)

    def test_pr_validation_does_not_require_publication_secrets(self):
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        self.assertNotIn('required: true\n', workflow.split('    secrets:')[1])
        version = workflow.split('\n  version:\n', 1)[1].split('\n  publish:\n', 1)[0]
        self.assertIn("github.ref == 'refs/heads/main'", version)
        self.assertIn('secrets.RELEASE_WRITER_APP_KEY', version)
        prepare = workflow.split('\n  prepare:\n', 1)[1].split('\n  test:\n', 1)[0]
        self.assertNotIn('RELEASE_WRITER_APP', prepare)
        self.assertRegex(workflow, r'actions/create-github-app-token@[0-9a-f]{40} # v3')
        self.assertIn('cancel-in-progress: false', workflow)

    def test_publication_waits_for_tests_and_all_binary_builds(self):
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        self.assertIn('needs: [prepare, approval, test, binary]', workflow)
        self.assertIn("needs.binary.result == 'skipped'", workflow)
        self.assertIn('draft: true', workflow)
        self.assertIn('ref: ${{ needs.prepare.outputs.revision }}', workflow)
        self.assertIn('publish-tested-crate', workflow)
        self.assertIn('test-cargo-package', workflow)
        self.assertIn("PACKAGE_PUBLISHED: 'true'", workflow)
        self.assertNotIn('secrets: inherit', workflow)

    def test_archive_validation_rejects_missing_tests_and_licenses(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('package_test', ROOT / '.github/actions/test-cargo-package/package_test.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for files in [{'src/lib.rs', 'LICENSE-MIT', 'LICENSE-APACHE'},
                      {'src/lib.rs', 'tests/public_api.rs', 'LICENSE-MIT'}]:
            with self.subTest(files=files), self.assertRaises(ValueError):
                module.validate_files(files)
        module.validate_files({'src/lib.rs', 'tests/public_api.rs', 'LICENSE-MIT', 'LICENSE-APACHE'})


if __name__ == '__main__':
    unittest.main()

class InstalledBinaryTests(unittest.TestCase):
    def test_public_download_is_exercised_after_release(self):
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        self.assertIn('  installed-binary:\n', workflow)
        self.assertIn('binary.py" public', workflow)

    def test_archive_requires_tested_source_and_untampered_binary(self):
        import importlib.util
        import json
        import tempfile
        import zipfile
        spec = importlib.util.spec_from_file_location('binary_test', ROOT / '.github/actions/build-tested-binary/binary.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        info = {'crate': 'cargo-example', 'version': '1.2.3', 'revision': 'a' * 40,
                'target': 'x86_64-unknown-linux-gnu'}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'binary.zip'
            for metadata in [{**info, 'revision': 'b' * 40, 'sha256': '0' * 64},
                             {**info, 'sha256': '0' * 64}]:
                with zipfile.ZipFile(path, 'w') as archive:
                    archive.writestr('release.json', json.dumps(metadata))
                    archive.writestr('cargo-example', b'changed executable')
                with self.assertRaises(ValueError):
                    module.validate(path, info, smoke=False)

class PolicyReferenceTests(unittest.TestCase):
    def test_reusable_workflow_ref_is_the_only_policy_pin(self):
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        self.assertNotIn('policy-revision:', workflow)
        self.assertEqual(workflow.count('ref: ${{ job.workflow_sha }}'), 7)
        self.assertNotIn('inputs.policy-revision', workflow)
        self.assertIn('timeout-minutes:', workflow)


class PolicyIsolationTests(unittest.TestCase):
    def test_policy_checkout_moves_outside_all_cargo_source_patterns(self):
        import os
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / 'source'
            policy = workspace / '.release-policy'
            policy.mkdir(parents=True)
            (policy / 'README.md').write_text('policy, never crate source')
            (workspace / 'Cargo.toml').write_text(
                '[package]\nname="policy-isolation-fixture"\nversion="0.1.0"\n'
                'edition="2021"\ninclude=["src/**", "README.md", "Cargo.toml"]\n')
            (workspace / 'src').mkdir()
            (workspace / 'src/lib.rs').write_text('// fixture\n')
            command = ['cargo', 'package', '--offline', '--allow-dirty', '--list']
            before = subprocess.check_output(command, cwd=workspace, text=True, stderr=subprocess.DEVNULL)
            self.assertIn('.release-policy/README.md', before.replace(chr(92), '/'))
            runner = root / 'runner'
            runner.mkdir()
            output = root / 'environment'
            env = {**os.environ, 'GITHUB_WORKSPACE': str(workspace),
                   'RUNNER_TEMP': str(runner), 'GITHUB_ENV': str(output)}
            subprocess.run(['python3', str(ROOT / '.github/scripts/isolate_policy.py')],
                           env=env, check=True, capture_output=True)
            self.assertFalse(policy.exists())
            after = subprocess.check_output(command, cwd=workspace, text=True, stderr=subprocess.DEVNULL)
            self.assertNotIn('.release-policy', after)
            destination = runner / 'release-policy'
            self.assertEqual((destination / 'README.md').read_text(), 'policy, never crate source')
            self.assertIn(f'POLICY_ROOT={destination.resolve().as_posix()}', output.read_text())

    def test_every_policy_checkout_is_isolated_before_use(self):
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        self.assertEqual(workflow.count('run: python3 .release-policy/.github/scripts/isolate_policy.py'), 7)
        self.assertIn('defaults:\n  run:\n    shell: bash', workflow)
        self.assertNotIn('uses: ./.release-policy/', workflow)
        self.assertNotIn('run: python3 .release-policy/.github/actions/', workflow)


class PackageToolchainTests(unittest.TestCase):
    def test_extracted_archive_keeps_the_declared_compiler_outside_checkout(self):
        import importlib.util
        import os
        import tempfile
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location('package_toolchain',
            ROOT / '.github/actions/test-cargo-package/package_test.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'rust-toolchain.toml'
            manifest.write_text('[toolchain]\nchannel="1.94.1"\n')
            with patch.dict(os.environ, {'RUSTUP_TOOLCHAIN': 'nightly'}):
                self.assertEqual(module.package_environment(root)['RUSTUP_TOOLCHAIN'], '1.94.1')
            manifest.write_text('[toolchain]\nchannel="nightly"\n')
            with self.assertRaises(ValueError):
                module.package_environment(root)

class LatestMacOSTests(unittest.TestCase):
    def test_general_tests_track_latest_macos_arm64(self):
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        test_job = workflow.split('  test:\n', 1)[1].split('  binary:\n', 1)[0]
        self.assertIn('os: [ubuntu-24.04, macos-latest, windows-latest]', test_job)

    def test_arm64_binary_build_and_install_validation_use_latest_macos(self):
        workflow = (ROOT / '.github/workflows/cargo-maintenance.yml').read_text()
        self.assertEqual(workflow.count('- os: macos-latest\n            target: aarch64-apple-darwin'), 2)
        self.assertNotIn('x86_64-apple-darwin', workflow)
        self.assertNotIn('macos-15-intel', workflow)

    def test_shared_policy_is_itself_validated_on_latest_macos(self):
        workflow = (ROOT / '.github/workflows/release-action-tests.yml').read_text()
        self.assertIn('os: [ubuntu-24.04, macos-latest, windows-latest]', workflow)

    def test_required_check_template_matches_the_live_platform_matrix(self):
        workflow = (ROOT / '.github/workflows/release-action-tests.yml').read_text()
        job = workflow.split('  package-isolation:\n', 1)[1]
        matrix = re.search(r'os: \[(.*?)\]', job).group(1).split(', ')
        template = json.loads((ROOT / '.github/apps/dependency-merger-pilot.json').read_text())
        rules = template['shared_policy_rules']['checks']['rules']
        rule = next(rule for rule in rules if rule['type'] == 'required_status_checks')
        checks = rule['parameters']['required_status_checks']
        self.assertCountEqual([check['context'] for check in checks],
            ['test', 'workflow-identity', 'Conventional Commit',
             *(f'package-isolation ({system})' for system in matrix)])
        self.assertTrue(all(check['integration_id'] == 15368 for check in checks))
