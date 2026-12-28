"""An already published version is not sufficient evidence for a successful retry."""
import isolation
import importlib.util
import os
import pathlib
import sys
import unittest
import unittest.mock
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / '.github/actions/monitor-release'))
from release_sources import NotPublished

source = pathlib.Path(__file__).parents[1] / '.github/actions/publish-tested-crate/publish.py'
spec = importlib.util.spec_from_file_location('publish', source)
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)
from upload import UploadFailed


class RootPackage:
    """A root package whose packaged paths are checkout paths."""

    def source(self, name):
        return name


class Crate:
    name = 'example'
    version = '1.2.3'


class PublishedRevisionTests(unittest.TestCase):
    def publication(self):
        publication = publish.CratePublication(Crate(), '1.2.3', 'a' * 40, publish.Patience())
        publication.index = unittest.mock.MagicMock()
        return publication

    def test_successful_cargo_upload_still_requires_public_archive_verification(self):
        with patch.object(publish.CargoUpload, 'attempt') as cargo, \
                patch.object(publish, 'Verifier') as verifier, \
                patch.object(publish, 'assert_clean_package') as clean, \
                patch.object(publish, 'await_publication') as verify:
            verifier.return_value.check.side_effect = [NotPublished('missing'), None]
            publication = self.publication()
            self.assertTrue(publication.publish())
        cargo.assert_called_once()
        clean.assert_called_once_with('example')
        verify.assert_called_once_with(publication.visible, 300)

    def test_a_refused_upload_looks_for_the_validated_revision_before_it_tries_again(self):
        refusal = UploadFailed(
            101, ['cargo', 'publish'], 'You have published too many new crates in a short period of time. Please try '
            'again after Mon, 28 Dec 2026 12:00:00 GMT and see https://crates.io/docs/rate-limits for more details.')
        with patch.object(publish.CargoUpload, 'attempt', side_effect=refusal) as cargo, \
                patch.object(publish, 'Verifier') as verifier, \
                patch.object(publish, 'assert_clean_package'), patch.object(publish, 'await_publication'):
            verifier.return_value.check.side_effect = [NotPublished('missing'), None]
            publication = self.publication()
            publication.upload.patience.sleep = unittest.mock.Mock()
            self.assertFalse(publication.publish())
        cargo.assert_called_once_with()
        publication.upload.patience.sleep.assert_called_once()

    def test_existing_mismatched_archive_is_never_republished(self):
        with patch.object(publish.CargoUpload, 'attempt') as cargo, \
                patch.object(publish, 'Verifier') as verifier:
            verifier.return_value.check.side_effect = ValueError('source differs')
            with self.assertRaisesRegex(ValueError, 'source differs'):
                self.publication().publish()
        cargo.assert_not_called()

    def test_existing_verified_archive_requires_no_upload(self):
        with patch.object(publish.CargoUpload, 'attempt') as cargo, \
                patch.object(publish, 'Verifier') as verifier:
            publication = self.publication()
            self.assertFalse(publication.publish())
        self.assertEqual(verifier.return_value.check.call_count, 2)
        publication.index.check.assert_called_once()
        cargo.assert_not_called()

    def test_checkout_differing_from_the_validated_revision_publishes_nothing(self):
        with patch.dict(os.environ, RELEASE_VERSION='1.2.3', RELEASE_REVISION='a' * 40), \
                patch.object(publish.subprocess, 'check_output', return_value='b' * 40), \
                patch.object(publish, 'publish_workspace') as publication:
            with self.assertRaisesRegex(ValueError, 'differs from validated revision'):
                publish.main()
        publication.assert_not_called()

class PackageInputTests(unittest.TestCase):
    def test_same_head_with_modified_tracked_source_cannot_publish(self):
        import contextlib
        import subprocess
        import tempfile
        root = source.parents[3]
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(['git', 'clone', '--quiet', '--local', str(root), directory], check=True)
            (pathlib.Path(directory) / 'README.md').write_text('modified after validation\n')
            with contextlib.chdir(directory), self.assertRaises(subprocess.CalledProcessError):
                publish.assert_clean_package('example')

    def test_untracked_packaged_source_cannot_hide_behind_allow_dirty(self):
        import contextlib
        import subprocess
        import tempfile
        root = source.parents[3]
        import io
        from unittest.mock import MagicMock
        real_popen = subprocess.Popen
        listing = MagicMock()
        listing.__enter__.return_value = listing
        listing.stdout = io.StringIO('Cargo.toml.orig\n.cargo_vcs_info.json\nREADME.md\nuntracked.rs\n')
        listing.poll.return_value = None
        listing.wait.return_value = 0
        def spawn(args, **kwargs):
            return listing if args[0] == 'cargo' else real_popen(args, **kwargs)
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(['git', 'clone', '--quiet', '--local', str(root), directory], check=True)
            (pathlib.Path(directory) / 'untracked.rs').write_text('fn main() {}\n')
            with contextlib.chdir(directory), patch.object(publish.subprocess, 'Popen', side_effect=spawn), \
                    patch.object(publish, 'PackageSources', return_value=RootPackage()):
                with self.assertRaisesRegex(ValueError, 'untracked.rs'):
                    publish.assert_clean_package('example')

    def workspace_member(self, directory):
        """A virtual workspace whose only publishable crate lives in a subdirectory with a build script."""
        import subprocess
        root = pathlib.Path(directory)
        (root / 'Cargo.toml').write_text('[workspace]\nresolver = "3"\nmembers = ["crates/member"]\n\n'
                                         '[workspace.package]\nversion = "0.1.0"\n')
        crate = root / 'crates/member'
        (crate / 'src').mkdir(parents=True)
        (crate / 'Cargo.toml').write_text('[package]\nname = "member"\nversion.workspace = true\n'
                                          'edition = "2021"\nlicense = "MIT"\ndescription = "member"\n'
                                          'build = "build.rs"\n')
        (crate / 'build.rs').write_text('fn main() {}\n')
        (crate / 'src/lib.rs').write_text('//! member\n')
        subprocess.run(['cargo', 'generate-lockfile', '--offline'], cwd=root, check=True)
        subprocess.run(['git', 'init', '--quiet'], cwd=root, check=True)
        subprocess.run(['git', 'add', '.'], cwd=root, check=True)
        subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid',
                        'commit', '--quiet', '-m', 'init'], cwd=root, check=True)
        return crate

    def test_workspace_member_in_subdirectory_resolves_packaged_paths_from_its_manifest(self):
        import contextlib
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            self.workspace_member(directory)
            with contextlib.chdir(directory):
                publish.assert_clean_package('member')

    def test_workspace_member_untracked_packaged_source_cannot_publish(self):
        import contextlib
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            crate = self.workspace_member(directory)
            (crate / 'src/extra.rs').write_text('// untracked\n')
            with contextlib.chdir(directory), self.assertRaisesRegex(ValueError, 'src/extra.rs'):
                publish.assert_clean_package('member')

    def test_package_file_limit_stops_the_producer(self):
        from unittest.mock import MagicMock
        listing = MagicMock()
        listing.__enter__.return_value = listing
        listing.stdout = ('.cargo_vcs_info.json\n' for _ in range(10000))
        listing.poll.return_value = None
        listing.wait.return_value = 0
        with patch.object(publish.subprocess, 'run'), patch.object(publish.subprocess, 'Popen', return_value=listing), \
                patch.object(publish, 'PackageSources', return_value=RootPackage()):
            with self.assertRaisesRegex(ValueError, '5,000-file'):
                publish.assert_clean_package('example')
        listing.kill.assert_called_once()
