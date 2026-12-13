"""A multi-crate workspace publishes every crates.io member, dependencies first, resumably."""
import contextlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.github/actions'))
sys.path.insert(0, str(ROOT / '.github/actions/monitor-release'))
from cargo_workspace import PublishableWorkspace
from release_sources import NotPublished

SPEC = importlib.util.spec_from_file_location('workspace_publish', ROOT / '.github/actions/publish-tested-crate/publish.py')
publish = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publish)

REAL_RUN = subprocess.run
VERSION = '0.3.1'
REVISION = 'a' * 40


def write_crate(root, name, dependencies='', publish_line='', dev_dependencies=''):
    crate = root / 'crates' / name
    (crate / 'src').mkdir(parents=True)
    (crate / 'tests').mkdir()
    (crate / 'Cargo.toml').write_text(
        f'[package]\nname = "{name}"\nversion.workspace = true\nedition.workspace = true\n'
        f'license.workspace = true\ndescription = "{name}"\n{publish_line}\n'
        f'[dependencies]\n{dependencies}\n[dev-dependencies]\n{dev_dependencies}\n')
    (crate / 'src/lib.rs').write_text(f'//! {name}\n/// One.\npub fn one() -> u32 {{\n    1\n}}\n')
    (crate / 'tests/one.rs').write_text('#[test]\nfn one() {}\n')
    for license in ('LICENSE-MIT', 'LICENSE-APACHE'):
        (crate / license).write_text(f'{license}\n')


def three_crate_workspace(root, extra_members=()):
    """`mc-model` <- `mc-binding` <- `mc-service`, plus a private `mc-tool` and a foreign-registry crate.

    Members are listed in reverse dependency order so discovery cannot rely on listing order.
    """
    members = ['crates/mc-service', 'crates/mc-binding', 'crates/mc-model', 'crates/mc-tool',
               'crates/mc-internal', *extra_members]
    (root / 'Cargo.toml').write_text(
        '[workspace]\nresolver = "3"\nmembers = [' + ', '.join(f'"{member}"' for member in members) + ']\n\n'
        f'[workspace.package]\nversion = "{VERSION}"\nedition = "2021"\nlicense = "MIT OR Apache-2.0"\n\n'
        '[workspace.dependencies]\n'
        f'mc-model = {{ path = "crates/mc-model", version = "{VERSION}" }}\n'
        f'mc-binding = {{ path = "crates/mc-binding", version = "{VERSION}" }}\n'
        'mc-tool = { path = "crates/mc-tool" }\n')
    (root / 'rust-toolchain.toml').write_text('[toolchain]\nchannel = "1.99.1"\n')
    write_crate(root, 'mc-model', dev_dependencies='mc-tool.workspace = true\n')
    write_crate(root, 'mc-binding', 'mc-model.workspace = true\n')
    write_crate(root, 'mc-service', 'mc-binding.workspace = true\nmc-model.workspace = true\n')
    write_crate(root, 'mc-tool', 'mc-model.workspace = true\n', 'publish = false\n')
    write_crate(root, 'mc-internal', 'mc-model.workspace = true\n', 'publish = ["internal"]\n')


def commit(root):
    subprocess.run(['cargo', 'generate-lockfile', '--offline'], cwd=root, check=True, capture_output=True)
    subprocess.run(['git', 'init', '--quiet'], cwd=root, check=True)
    subprocess.run(['git', 'add', '.'], cwd=root, check=True)
    subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid',
                    '-c', 'commit.gpgSign=false', 'commit', '--quiet', '-m', 'init'], cwd=root, check=True)


@contextlib.contextmanager
def workspace(extra=None):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        three_crate_workspace(root)
        if extra:
            extra(root)
        commit(root)
        yield root


class Registry:
    """crates.io as the publication sees it: archives with a source revision, then index entries."""

    def __init__(self, public=None):
        self.public = dict(public or {})
        self.indexed = set(self.public)
        self.uploads = []

    def verifier(self, api, registry, package, version, revision, manifest):
        registry_state = self

        class Check:
            def check(self):
                if package not in registry_state.public:
                    raise NotPublished(f'{package} {version} is missing')
                if registry_state.public[package] != revision:
                    raise ValueError('Published crate source differs from the release tag')
        return Check()

    def index(self, name, version):
        registry_state = self

        class Index:
            def check(self):
                if name not in registry_state.indexed:
                    # The index lags the upload by one poll.
                    registry_state.indexed.add(name)
                    raise NotPublished(f'{name} {version} is absent from the crates.io index')
        return Index()

    def run(self, command, **kwargs):
        if command[:2] != ['cargo', 'publish']:
            # subprocess.check_output delegates to run; only uploads are simulated.
            return REAL_RUN(command, **kwargs)
        name = command[command.index('--package') + 1]
        for dependency in DEPENDENCIES[name]:
            if dependency not in self.indexed:
                raise AssertionError(f'{name} published before {dependency} was in the index')
        self.uploads.append(name)
        self.public[name] = REVISION


DEPENDENCIES = {'mc-model': [], 'mc-binding': ['mc-model'], 'mc-service': ['mc-binding', 'mc-model']}


class WorkspaceDiscoveryTests(unittest.TestCase):
    def test_publishable_members_are_ordered_by_dependency_and_private_members_skipped(self):
        with workspace() as root:
            crates = PublishableWorkspace.load(root).select('')
        self.assertEqual([crate.name for crate in crates], ['mc-model', 'mc-binding', 'mc-service'])
        self.assertEqual({crate.version for crate in crates}, {VERSION})

    def test_named_crate_selects_only_that_member(self):
        with workspace() as root:
            crates = PublishableWorkspace.load(root).select('mc-binding')
        self.assertEqual([crate.name for crate in crates], ['mc-binding'])

    def test_private_or_foreign_registry_member_cannot_be_selected(self):
        with workspace() as root:
            loaded = PublishableWorkspace.load(root)
        for name in ('mc-tool', 'mc-internal', 'absent'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'exactly one'):
                loaded.select(name)

    def test_versioned_dev_dependency_orders_publication(self):
        def versioned_dev(root):
            write_crate(root, 'mc-check', dev_dependencies='mc-service = { path = "../mc-service", version = "0.3.1" }\n')
            manifest = root / 'Cargo.toml'
            manifest.write_text(manifest.read_text().replace('"crates/mc-internal"', '"crates/mc-internal", "crates/mc-check"'))
        with workspace(versioned_dev) as root:
            crates = PublishableWorkspace.load(root).select('')
        names = [crate.name for crate in crates]
        self.assertLess(names.index('mc-service'), names.index('mc-check'))

    def test_publishable_member_requiring_a_private_member_fails_before_publication(self):
        def private_dependency(root):
            manifest = root / 'crates/mc-binding/Cargo.toml'
            manifest.write_text(manifest.read_text().replace(
                '[dependencies]\n', '[dependencies]\nmc-tool = { path = "../mc-tool", version = "0.3.1" }\n'))
        with workspace(private_dependency) as root, self.assertRaisesRegex(ValueError, 'mc-binding requires.*mc-tool'):
            PublishableWorkspace.load(root)

    def test_version_mismatch_fails_clearly(self):
        with workspace() as root:
            loaded = PublishableWorkspace.load(root)
        with self.assertRaisesRegex(ValueError, 'differ from release version 0.3.2: mc-model 0.3.1'):
            loaded.require_version(loaded.crates, '0.3.2')

    def test_dependency_cycle_is_refused(self):
        metadata = {'workspace_root': '/w', 'packages': [
            {'name': 'x', 'version': '1.0.0', 'manifest_path': '/w/x/Cargo.toml', 'publish': None,
             'dependencies': [{'name': 'y', 'path': '/w/y', 'kind': None, 'req': '^1.0.0'}]},
            {'name': 'y', 'version': '1.0.0', 'manifest_path': '/w/y/Cargo.toml', 'publish': None,
             'dependencies': [{'name': 'x', 'path': '/w/x', 'kind': 'build', 'req': '^1.0.0'}]}]}
        with self.assertRaisesRegex(ValueError, 'cycle: x, y'):
            PublishableWorkspace(metadata)

    def test_workspace_without_publishable_member_is_refused(self):
        metadata = {'workspace_root': '/w', 'packages': [
            {'name': 'x', 'version': '1.0.0', 'manifest_path': '/w/x/Cargo.toml', 'publish': [], 'dependencies': []}]}
        with self.assertRaisesRegex(ValueError, 'no member'):
            PublishableWorkspace(metadata).select('')


class WorkspacePublicationTests(unittest.TestCase):
    def publish(self, root, registry, crate=''):
        environment = {'RELEASE_VERSION': VERSION, 'RELEASE_REVISION': REVISION, 'RELEASE_CRATE': crate}
        real_check_output = subprocess.check_output

        def check_output(command, **kwargs):
            if command[:2] == ['git', 'rev-parse']:
                return REVISION + '\n'
            return real_check_output(command, **kwargs)
        with contextlib.chdir(root), patch.dict(os.environ, environment), \
                patch.object(publish.subprocess, 'check_output', side_effect=check_output), \
                patch.object(publish.subprocess, 'run', side_effect=registry.run), \
                patch.object(publish, 'Verifier', side_effect=registry.verifier), \
                patch.object(publish, 'IndexVisibility', side_effect=registry.index), \
                patch.object(publish, 'assert_clean_package') as clean, \
                patch('verification.time.sleep'):
            publish.main()
        return clean

    def test_every_publishable_crate_is_published_in_dependency_order(self):
        registry = Registry()
        with workspace() as root:
            clean = self.publish(root, registry)
        self.assertEqual(registry.uploads, ['mc-model', 'mc-binding', 'mc-service'])
        self.assertEqual([call.args[0] for call in clean.call_args_list], registry.uploads)

    def test_rerun_of_a_complete_release_uploads_nothing(self):
        registry = Registry({name: REVISION for name in DEPENDENCIES})
        with workspace() as root:
            self.publish(root, registry)
        self.assertEqual(registry.uploads, [])

    def test_partially_published_release_resumes_with_the_missing_crates(self):
        registry = Registry({'mc-model': REVISION})
        with workspace() as root:
            self.publish(root, registry)
        self.assertEqual(registry.uploads, ['mc-binding', 'mc-service'])

    def test_crate_public_from_another_revision_fails_and_stops_publication(self):
        registry = Registry({'mc-model': REVISION, 'mc-binding': 'b' * 40})
        with workspace() as root, self.assertRaisesRegex(ValueError, 'source differs'):
            self.publish(root, registry)
        self.assertEqual(registry.uploads, [])

    def test_named_crate_publishes_only_that_crate(self):
        registry = Registry()
        with workspace() as root:
            self.publish(root, registry, 'mc-model')
        self.assertEqual(registry.uploads, ['mc-model'])

    def test_version_mismatch_publishes_nothing(self):
        registry = Registry()
        with workspace() as root, patch.dict(os.environ, RELEASE_VERSION='0.3.2'):
            environment = {'RELEASE_VERSION': '0.3.2', 'RELEASE_REVISION': REVISION}
            with contextlib.chdir(root), patch.dict(os.environ, environment), \
                    patch.object(publish.subprocess, 'run', side_effect=registry.run), \
                    patch.object(publish, 'Verifier', side_effect=registry.verifier):
                real = subprocess.check_output
                with patch.object(publish.subprocess, 'check_output',
                                  side_effect=lambda c, **k: REVISION if c[:2] == ['git', 'rev-parse'] else real(c, **k)):
                    with self.assertRaisesRegex(ValueError, 'differ from release version'):
                        publish.main()
        self.assertEqual(registry.uploads, [])

    def test_sparse_index_paths_follow_the_crates_io_layout(self):
        for name, url in [('a', '1/a'), ('ab', '2/ab'), ('abc', '3/a/abc'), ('Store-Facade', 'st/or/store-facade')]:
            with self.subTest(name=name):
                self.assertEqual(publish.IndexVisibility(name, VERSION).url(), f'https://index.crates.io/{url}')


class WorkspacePackageArchiveTests(unittest.TestCase):
    """Every publishable member's archive is packaged and tested before any is published."""

    def test_every_publishable_archive_is_tested_with_unpublished_siblings(self):
        spec = importlib.util.spec_from_file_location('workspace_package_test', ROOT / '.github/actions/test-cargo-package/package_test.py')
        package_test = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(package_test)
        with workspace() as root:
            real_run = subprocess.run
            tested = []

            def run(command, **kwargs):
                if command[:2] == ['cargo', 'test']:
                    tested.append(Path(kwargs['cwd']).name)
                return real_run(command, **kwargs)
            with contextlib.chdir(root), patch.dict(os.environ, {'PACKAGE_PUBLISHED': 'false'}), \
                    patch.object(package_test.subprocess, 'run', side_effect=run):
                package_test.main()
        self.assertEqual(list(dict.fromkeys(tested)),
                         [f'mc-model-{VERSION}', f'mc-binding-{VERSION}', f'mc-service-{VERSION}'])

    def test_overlay_refuses_a_lock_change_beyond_the_patched_siblings(self):
        spec = importlib.util.spec_from_file_location('workspace_package_overlay', ROOT / '.github/actions/test-cargo-package/package_test.py')
        package_test = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(package_test)
        with tempfile.TemporaryDirectory() as directory:
            unpacked = Path(directory)
            lock = unpacked / 'Cargo.lock'
            lock.write_text('version = 4\n[[package]]\nname = "mc-model"\nversion = "0.3.1"\n'
                            'source = "registry+https://github.com/rust-lang/crates.io-index"\nchecksum = "00"\n'
                            '[[package]]\nname = "other"\nversion = "1.0.0"\n')
            overlay = package_test.LockOverlay(unpacked, {'mc-model': unpacked / 'm', 'absent': unpacked / 'x'})
            self.assertEqual(list(overlay.patched), ['mc-model'])

            def relock(command, **kwargs):
                lock.write_text('version = 4\n[[package]]\nname = "mc-model"\nversion = "0.3.1"\n'
                                '[[package]]\nname = "other"\nversion = "1.0.1"\n')
            with patch.object(package_test.subprocess, 'run', side_effect=relock), \
                    self.assertRaisesRegex(ValueError, 'changed other locked dependencies'):
                overlay.apply({})


if __name__ == '__main__':
    unittest.main()
