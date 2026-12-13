"""The crates.io-publishable members of a Cargo workspace, in intra-workspace dependency order."""

import json
from pathlib import Path
import subprocess

CRATES_IO = 'crates-io'
# bounded: a release covers at most this many crates; larger workspaces are refused.
MAX_PUBLISHABLE_CRATES = 64


class WorkspaceCrate:
    """One workspace member as `cargo metadata --no-deps` describes it."""

    def __init__(self, package):
        self.package = package
        self.name = package['name']
        self.version = package['version']
        self.manifest_path = Path(package['manifest_path']).resolve()
        self.directory = self.manifest_path.parent

    def publishes_to_crates_io(self):
        """`publish` is null (any registry), [] (`publish = false`) or the allowed registry names."""
        registries = self.package.get('publish')
        return registries is None or CRATES_IO in registries

    def published_dependencies(self, members):
        """Names of members the packaged manifest still requires, so they must be published first.

        Cargo strips a path-only dev-dependency (no version requirement) when packaging, so
        such a dev-dependency imposes no order; every other path dependency does.
        """
        required = set()
        for dependency in self.package['dependencies']:
            name = dependency['name']
            if dependency.get('path') is None or name not in members or name == self.name:
                continue
            if dependency.get('kind') == 'dev' and dependency.get('req') == '*':
                continue
            required.add(name)
        return required

    def __repr__(self):
        return f'WorkspaceCrate({self.name} {self.version})'


class PublishableWorkspace:
    """Decide which members publish to crates.io and the only order in which they can."""

    def __init__(self, metadata):
        self.root = Path(metadata['workspace_root']).resolve()
        members = {package['name']: WorkspaceCrate(package) for package in metadata['packages']}
        self.members = members
        publishable = {name: crate for name, crate in members.items() if crate.publishes_to_crates_io()}
        if len(publishable) > MAX_PUBLISHABLE_CRATES:
            raise ValueError(f'Workspace exceeds the {MAX_PUBLISHABLE_CRATES}-crate release limit')
        self.crates = self.order(publishable)

    @classmethod
    def load(cls, cwd=None, env=None):
        metadata = json.loads(subprocess.check_output(
            ['cargo', 'metadata', '--locked', '--no-deps', '--format-version', '1'],
            cwd=cwd, env=env, text=True))
        return cls(metadata)

    def order(self, publishable):
        """Topologically sort by required dependency; ties break by name for a stable order."""
        requires = {}
        for name, crate in publishable.items():
            dependencies = crate.published_dependencies(self.members)
            private = sorted(dependencies - set(publishable))
            if private:
                raise ValueError(f'{name} requires workspace members that do not publish to '
                                 f'crates.io: {", ".join(private)}')
            requires[name] = dependencies
        ordered = []
        remaining = dict(requires)
        while remaining:
            ready = sorted(name for name, dependencies in remaining.items()
                           if not dependencies - {crate.name for crate in ordered})
            if not ready:
                raise ValueError('Publishable workspace members form a dependency cycle: '
                                 f'{", ".join(sorted(remaining))}')
            for name in ready:
                ordered.append(publishable[name])
                del remaining[name]
        return ordered

    def select(self, name):
        """The crates one release publishes: every publishable member, or the one named."""
        if not name:
            if not self.crates:
                raise ValueError('Workspace has no member that publishes to crates.io')
            return list(self.crates)
        matches = [crate for crate in self.crates if crate.name == name]
        if len(matches) != 1:
            raise ValueError(f'Workspace must contain exactly one crates.io-publishable package named {name}')
        return matches

    def require_version(self, crates, version):
        """Every published crate carries the one shared release version."""
        differing = [f'{crate.name} {crate.version}' for crate in crates if crate.version != version]
        if differing:
            raise ValueError(f'Publishable crates differ from release version {version}: {", ".join(differing)}')
