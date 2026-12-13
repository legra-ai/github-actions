"""Exercise the actual crate archive outside its source checkout."""
import hashlib
import json
import os
import platform
from pathlib import Path
import subprocess
import re
import sys
import tarfile
import tempfile
import tomllib
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cargo_workspace import PublishableWorkspace

# bounded: one downloaded crate archive.
ARCHIVE_LIMIT = 64 * 1024 * 1024


def validate_files(files):
    if not any(name.startswith('tests/') and name.endswith('.rs') for name in files):
        raise ValueError('Crate archive must ship integration tests')
    if not {'LICENSE-MIT', 'LICENSE-APACHE'} <= files:
        raise ValueError('Crate archive must ship both declared license files')


def package_environment(root):
    """An extracted archive must not select the runner's unrelated default Rust."""
    toolchain = tomllib.loads((root / 'rust-toolchain.toml').read_text())['toolchain']['channel']
    if not re.fullmatch(r'(?:[0-9]+\.[0-9]+\.[0-9]+|nightly-[0-9]{4}-[0-9]{2}-[0-9]{2})', toolchain):
        raise ValueError('Package tests require an exact compiler pin')
    return {**os.environ, 'RUSTUP_TOOLCHAIN': toolchain}


def optional_feature_args(package, system=None):
    """Exercise every feature on its explicitly supported CI platforms."""
    features = package['features']
    if len(features) > 4096:
        raise ValueError('Feature policy exceeds the 4096-feature manifest limit')
    metadata = package.get('metadata')
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict) or not isinstance(metadata.get('legra-ci', {}), dict):
        raise ValueError('Feature policy metadata must be a table')
    excluded = metadata.get('legra-ci', {}).get('unsupported-features', {})
    systems = {'Linux': 'linux', 'Darwin': 'macos', 'Windows': 'windows'}
    if not isinstance(excluded, dict) or set(excluded) - set(systems.values()):
        raise ValueError('Unsupported-features must map known CI platforms to feature lists')
    names = set(features) - {'default'}
    for items in excluded.values():
        if (not isinstance(items, list) or any(not isinstance(item, str) for item in items)
                or len(set(items)) != len(items) or set(items) - names):
            raise ValueError('Unsupported-features contains invalid or duplicate feature names')
    for name in names:
        if all(name in excluded.get(target, []) for target in systems.values()):
            raise ValueError(f'Feature {name} is excluded from every platform')
    if not excluded:
        return ['--all-features']
    target = systems.get(system or platform.system())
    if target is None:
        raise ValueError('Feature support is not declared for this CI platform')
    unsupported = set(excluded.get(target, []))

    def closure(start):
        # bounded: feature declarations are capped above; visited breaks cycles.
        pending, seen = list(start), set()
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            seen.add(name)
            pending.extend(item for item in features.get(name, []) if item in features)
        return seen

    if closure(['default']) & unsupported:
        raise ValueError('The default feature set requests an unsupported feature')
    supported = names - unsupported
    if closure(supported) & unsupported:
        raise ValueError('A supported feature requests an unsupported feature')
    if not unsupported:
        return ['--all-features']
    args = ['--no-default-features']
    if supported:
        args += ['--features', ','.join(sorted(supported))]
    return args


def publishable_crates(root, env):
    """Every crates.io-publishable member, dependencies first; private members are skipped."""
    return PublishableWorkspace.load(root, env).select('')


def feature_commands(package, system=None):
    flags = optional_feature_args(package, system)
    commands = [['cargo', 'test', '--locked', '--all-targets', *flags]]
    if any('lib' in target['kind'] for target in package['targets']):
        commands.append(['cargo', 'test', '--locked', '--doc', *flags])
    commands += [['cargo', 'clippy', '--locked', '--all-targets', *flags, '--', '-D', 'warnings'],
                 ['cargo', 'doc', '--locked', '--no-deps', *flags]]
    return [command[:2] + ['--package', package['name']] + command[2:] for command in commands]


def checkout():
    env = package_environment(Path.cwd())
    for crate in publishable_crates(Path.cwd(), env):
        for command in feature_commands(crate.package):
            subprocess.run(command, env=env, check=True)


class LockOverlay:
    """Resolve an extracted archive's unpublished sibling crates from their own extracted archives.

    Before publication the packaged Cargo.lock pins siblings to crates.io, where they do not
    exist yet. Patching them to their extracted archives may change only those entries.
    """

    def __init__(self, unpacked, siblings):
        self.unpacked = unpacked
        lock = self.read()
        locked = {package['name'] for package in lock.get('package', [])}
        self.patched = {name: path for name, path in siblings.items() if name in locked}

    def read(self):
        path = self.unpacked / 'Cargo.lock'
        return tomllib.loads(path.read_text()) if path.exists() else {}

    def config(self):
        return [argument for name, path in sorted(self.patched.items())
                for argument in ('--config', f'patch.crates-io.{name}.path={json.dumps(path.as_posix())}')]

    def normalized(self, lock):
        packages = []
        for package in lock.get('package', []):
            package = dict(package)
            if package['name'] in self.patched:
                package.pop('source', None)
                package.pop('checksum', None)
            packages.append(json.dumps(package, sort_keys=True))
        return sorted(packages)

    def apply(self, env):
        """Re-pin only the patched siblings, then require every other lock entry unchanged."""
        if not self.patched:
            return
        before = self.read()
        subprocess.run(['cargo', 'metadata', '--format-version', '1', *self.config()],
                       cwd=self.unpacked, env=env, check=True, stdout=subprocess.DEVNULL)
        if self.normalized(before) != self.normalized(self.read()):
            raise ValueError(f'Patching unpublished siblings changed other locked dependencies of {self.unpacked.name}')


def download_archive(name, stem, root):
    url = f'https://static.crates.io/crates/{name}/{stem}.crate'
    with urlopen(Request(url, headers={'User-Agent': 'legra-package-validation'}), timeout=60) as response:
        data = response.read(ARCHIVE_LIMIT + 1)
    if len(data) > ARCHIVE_LIMIT:
        raise ValueError('Published crate exceeds 64 MiB validation limit')
    path = root / 'download' / f'{stem}.crate'
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return path


def extract_archive(crate, archive_path, root, published):
    stem = f'{crate.name}-{crate.version}'
    with tarfile.open(archive_path) as archive:
        files = {member.name.removeprefix(stem + '/') for member in archive.getmembers()}
        validate_files(files)
        tracked = subprocess.check_output(['git', 'ls-files', 'tests/'], cwd=crate.directory, text=True).splitlines()
        missing = set(tracked) - files
        if missing:
            raise ValueError(f'{crate.name} archive omits tracked tests: {sorted(missing)}')
        if published:
            identity = json.load(archive.extractfile(f'{stem}/.cargo_vcs_info.json'))
            if identity['git']['sha1'] != os.environ['RELEASE_REVISION']:
                raise ValueError(f'Published crate {crate.name} differs from tested source revision')
        archive.extractall(root / 'unpacked', filter='data')
    return root / 'unpacked' / stem


def test_unpacked(unpacked, overlay, env):
    overlay.apply(env)
    config = overlay.config()
    metadata = json.loads(subprocess.check_output(
        ['cargo', 'metadata', '--locked', '--no-deps', '--format-version', '1', *config], cwd=unpacked, env=env))
    packages = [package for package in metadata['packages'] if package['id'] in metadata['workspace_members']]
    if len(packages) != 1:
        raise ValueError(f'Extracted archive {unpacked.name} must contain exactly one package')
    package = packages[0]
    feature_args = optional_feature_args(package)
    for selection in [['--all-targets'], ['--all-targets', *feature_args],
                      ['--doc'], ['--doc', *feature_args]]:
        # A binary-only package has no doctest target.
        if '--doc' in selection and not any('lib' in target['kind'] for target in package['targets']):
            continue
        subprocess.run(['cargo', 'test', '--locked', *config, *selection, '--', '--test-threads=1'],
                       cwd=unpacked, env=env, check=True)


def main():
    package_env = package_environment(Path.cwd())
    crates = publishable_crates(Path.cwd(), package_env)
    published = os.environ.get('PACKAGE_PUBLISHED') == 'true'
    with tempfile.TemporaryDirectory(prefix='cargo-package-test-') as directory:
        root = Path(directory)
        if published:
            archives = {crate.name: download_archive(crate.name, f'{crate.name}-{crate.version}', root)
                        for crate in crates}
        else:
            # One invocation, so Cargo resolves each archive's unpublished siblings locally.
            selection = [argument for crate in crates for argument in ('--package', crate.name)]
            subprocess.run(['cargo', 'package', *selection, '--locked', '--allow-dirty', '--no-verify',
                            '--target-dir', str(root)], env=package_env, check=True)
            archives = {crate.name: root / 'package' / f'{crate.name}-{crate.version}.crate' for crate in crates}
        unpacked = {crate.name: extract_archive(crate, archives[crate.name], root, published) for crate in crates}
        env = {**package_env, 'CARGO_TARGET_DIR': str(root / 'test-build')}
        for crate in crates:
            siblings = {} if published else {name: path for name, path in unpacked.items() if name != crate.name}
            test_unpacked(unpacked[crate.name], LockOverlay(unpacked[crate.name], siblings), env)
            with archives[crate.name].open('rb') as archive:
                digest = hashlib.file_digest(archive, 'sha256').hexdigest()
            print(f'Validated {crate.name}-{crate.version} archive sha256:{digest}')


if __name__ == '__main__':
    if sys.argv[1:] == ['checkout']:
        checkout()
    elif sys.argv[1:]:
        raise ValueError('Unknown package validation command')
    else:
        main()
