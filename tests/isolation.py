"""Keep the tests away from every registry and every login. Importing this module does it.

A replaced `subprocess.run` is no protection: code that starts Cargo in another way reaches the real one. So the
whole test process, and every program that it starts, gets
- a home directory of its own without logins, and no token or key from the environment;
- the programs of `COMMANDS` in front in PATH, which refuse all that is not in their list;
- a Cargo that reaches every registry through a proxy that does not exist;
- a Git that knows local repositories only.

Windows does not find the programs, as they are scripts; the other three hold there too.
"""
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

# What the tests need of each program. No list lets anything reach a registry or GitHub to write.
COMMANDS = {
    'cargo': ['build', 'check', 'clippy', 'doc', 'generate-lockfile', 'metadata', 'package', 'test', 'update', 'version-info',
              '--version', '-V'],
    'uv': ['lock', 'run', 'version', '--version'],
    'gh': [], 'npm': [], 'npx': [], 'pnpm': [], 'yarn': [], 'twine': [], 'docker': [],
}
SECRET = re.compile(r'TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|_KEY$|^SSH_AUTH_SOCK$|^XDG_CONFIG_HOME$')
NO_PROXY = 'http://proxy.invalid:9'
REFUSED = 97
PROGRAM = '''#!{python}
import os, sys
arguments = [value for value in sys.argv[1:] if not value.startswith('+')]
if not arguments or arguments[0] not in {allowed!r}:
    print('The tests may not run: {name} ' + ' '.join(sys.argv[1:]), file=sys.stderr)
    sys.exit({refused})
if not {real!r}:
    sys.exit('{name} is not installed')
os.execv({real!r}, [{real!r}, *sys.argv[1:]])
'''


class Isolation:
    """The environment of the tests, in a directory that disappears with the process."""

    def __init__(self):
        self.directory = tempfile.TemporaryDirectory(prefix='isolated-tests-', ignore_cleanup_errors=True)
        self.home = Path(self.directory.name)
        self.cargo_home = self.home / 'cargo'
        # Rustup puts the `bin` of CARGO_HOME in front of PATH for all that Cargo starts.
        self.programs = self.cargo_home / 'bin'

    def apply(self):
        original = Path.home()
        for name in [name for name in os.environ if SECRET.search(name.upper())]:
            del os.environ[name]
        # Toolchains and downloaded Python packages are no logins, and expensive to fetch again.
        os.environ.setdefault('RUSTUP_HOME', str(original / '.rustup'))
        if os.name != 'nt':
            os.environ.setdefault('UV_CACHE_DIR', str(original / '.cache/uv'))
        self.programs.mkdir(parents=True)
        self.write_programs()
        (self.cargo_home / 'config.toml').write_text(
            f'[http]\nproxy = "{NO_PROXY}"\n[net]\nretry = 0\n')
        os.environ.update(
            HOME=str(self.home), USERPROFILE=str(self.home), CARGO_HOME=str(self.cargo_home),
            GH_CONFIG_DIR=str(self.home / 'gh'), GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file',
            GIT_TERMINAL_PROMPT='0', PATH=str(self.programs) + os.pathsep + os.environ['PATH'])

    def write_programs(self):
        for name, allowed in COMMANDS.items():
            program = self.programs / name
            program.write_text(PROGRAM.format(python=sys.executable, name=name, allowed=allowed, refused=REFUSED,
                                              real=shutil.which(name)))
            program.chmod(0o755)


ISOLATION = Isolation()
ISOLATION.apply()
