"""Publish the tested checkout's crates in dependency order and require public source identity on every run."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / 'verify-registry-publication'))
sys.path.insert(0, str(Path(__file__).parent.parent / 'upload-crate'))
from cargo_workspace import PublishableWorkspace
from upload import CargoUpload, Patience
from verification import API, NotPublished, Verifier, await_publication

VISIBILITY_TIMEOUT = 300
# bounded: one crate's sparse-index file, one JSON line per published version.
INDEX_LIMIT = 16 * 1024 * 1024


class PackageSources:
    """Map `cargo package --list` entries, relative to the package root, to their checkout sources."""

    def __init__(self, crate):
        metadata = json.loads(subprocess.check_output(
            ['cargo', 'metadata', '--locked', '--no-deps', '--format-version', '1'], text=True))
        packages = [package for package in metadata['packages'] if package['name'] == crate]
        if len(packages) != 1:
            raise ValueError(f'Workspace must contain exactly one package named {crate}')
        package = packages[0]
        self.directory = Path(package['manifest_path']).resolve().parent
        # Cargo stages the workspace lockfile and out-of-package readme/license
        # files at the package root under their own file names.
        self.relocated = {'Cargo.lock': Path(metadata['workspace_root']).resolve() / 'Cargo.lock'}
        for field in ('readme', 'license_file'):
            if package.get(field):
                source = (self.directory / package[field]).resolve()
                if source.parent != self.directory:
                    self.relocated.setdefault(source.name, source)

    def source(self, name):
        """Return the checkout path, relative to the current directory, that Cargo packages as `name`."""
        path = self.directory / name
        if name in self.relocated and not path.exists():
            path = self.relocated[name]
        return os.path.relpath(path)


def assert_clean_package(crate):
    """Generated staging files may exist, but every package input must be committed."""
    subprocess.run(['git', 'diff', '--quiet', 'HEAD', '--'], check=True)
    sources = PackageSources(crate)
    # Cargo generates these from its metadata and the committed manifest.
    generated = {'.cargo_vcs_info.json', 'Cargo.toml.orig'}
    command = ['cargo', 'package', '--locked', '--allow-dirty', '--list', '--package', crate]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as listing:
        try:
            # bounded: stream one package, at most 5,000 source paths.
            for count, line in enumerate(listing.stdout, 1):
                if count > 5000:
                    raise ValueError('Package source exceeds the 5,000-file validation limit')
                name = line.rstrip('\n')
                if name in generated:
                    continue
                result = subprocess.run(
                    ['git', '--literal-pathspecs', 'ls-files', '--error-unmatch', '--', sources.source(name)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                if result.returncode != 0:
                    raise ValueError(f'Package contains an uncommitted source input: {name}: {result.stderr}')
            result = listing.wait()
            if result != 0:
                raise subprocess.CalledProcessError(result, command)
        except BaseException:
            if listing.poll() is None:
                listing.kill()
            listing.wait()
            raise


class IndexVisibility:
    """The crates.io sparse index, which Cargo resolves the next crate's dependencies against."""

    def __init__(self, name, version):
        self.name = name
        self.version = version

    def url(self):
        name = self.name.lower()
        if len(name) <= 2:
            prefix = str(len(name))
        elif len(name) == 3:
            prefix = f'3/{name[0]}'
        else:
            prefix = f'{name[:2]}/{name[2:4]}'
        return f'https://index.crates.io/{prefix}/{quote(name)}'

    def check(self):
        request = Request(self.url(), headers={'User-Agent': 'legra-release-publication'})
        try:
            response = urlopen(request, timeout=30)
        except HTTPError as error:
            error.close()
            if error.code == 404:
                raise NotPublished(f'{self.name} is absent from the crates.io index') from None
            raise RuntimeError(f'HTTP {error.code}: {request.full_url}') from None
        size = 0
        with response:
            for line in response:
                size += len(line)
                if size > INDEX_LIMIT:
                    raise ValueError(f'{self.name} index exceeds {INDEX_LIMIT} bytes')
                if line.strip() and json.loads(line)['vers'] == self.version:
                    return
        raise NotPublished(f'{self.name} {self.version} is absent from the crates.io index')


class CratePublication:
    """Publish one crate unless its validated revision is already public, then await visibility."""

    def __init__(self, crate, version, revision, patience):
        self.crate = crate
        self.verifier = Verifier(API(''), 'crates', crate.name, version, revision, None)
        self.index = IndexVisibility(crate.name, version)
        command = ['cargo', 'publish', '--locked', '--allow-dirty', '--package', crate.name]
        self.upload = CargoUpload(crate.name, command, patience)

    def visible(self):
        """The public archive carries the validated revision and the index lists the version."""
        self.verifier.check()
        self.index.check()

    def already_public(self):
        """Whether the validated revision is public; a foreign existing archive fails here."""
        try:
            self.verifier.check()
        except NotPublished:
            return False
        print(f'{self.crate.name} {self.crate.version} is already public from the validated revision')
        return True

    def publish(self):
        """Return whether this run uploaded the crate."""
        uploaded = False
        if not self.already_public():
            assert_clean_package(self.crate.name)
            uploaded = self.upload.run(self.already_public)
        await_publication(self.visible, VISIBILITY_TIMEOUT)
        return uploaded


def publish_workspace(crates, version, revision):
    """Publish in order; each crate is visible before the next resolves against the index."""
    patience = Patience()
    publications = [CratePublication(crate, version, revision, patience) for crate in crates]
    for publication in publications:
        publication.publish()
    for publication in publications:
        publication.visible()
        print(f'{publication.crate.name} {version} publicly verified from validated revision {revision}')


def main():
    version, revision = (os.environ[key] for key in ['RELEASE_VERSION', 'RELEASE_REVISION'])
    crate = os.environ.get('RELEASE_CRATE', '')
    if crate and not re.fullmatch(r'[A-Za-z0-9_-]+', crate):
        raise ValueError('Invalid crate name')
    if subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() != revision:
        raise ValueError('Publication checkout differs from validated revision')
    workspace = PublishableWorkspace.load()
    crates = workspace.select(crate)
    workspace.require_version(crates, version)
    publish_workspace(crates, version, revision)


if __name__ == '__main__':
    main()
