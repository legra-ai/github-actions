"""Which cargo-version-info binary the setup action leaves behind."""

from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest

ACTION = Path(__file__).resolve().parents[1] / ".github/actions/setup-cargo-version-info/action.yml"
CURRENT = "1.0.75"
# How GitHub runs a step with `shell: bash`.
SHELL = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c"]


def install_script():
    """The shell text of the installation step, before or after its rename."""
    source = ACTION.read_text(encoding="utf-8")
    for name in ("Install the requested cargo-version-info version", "Install cargo-version-info if not cached"):
        marker = f"    - name: {name}\n"
        if marker in source:
            step = source.split(marker, 1)[1].split("\n    - name:", 1)[0]
            script = "\n".join(line[8:] for line in step.split("      run: |\n", 1)[1].splitlines())
            script = re.sub(r"\$\{\{ steps.version.outputs.version \}\}", CURRENT, script)
            return re.sub(r"\$\{\{ runner.os[^}]+\}\}", "", script)
    raise AssertionError("installation step missing")


def program(path, source):
    path.write_text("#!/usr/bin/env bash\n" + source + "\n", encoding="utf-8")
    path.chmod(0o755)


class SetupCargoVersionInfoTest(unittest.TestCase):
    def run_install(self, existing=None, expected=CURRENT, installed=CURRENT, fail=False):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / ".cargo/bin").mkdir(parents=True)
            binary = home / ".cargo/bin/cargo-version-info"
            calls = home / "calls"
            if existing:
                program(binary, existing)
            program(home / "cargo", """
printf '%s\\n' "$*" >> "$TEST_CALLS"
if [ "$TEST_FAIL" = yes ]; then exit 19; fi
printf '#!/usr/bin/env bash\\necho "cargo-version-info %s"\\n' "$TEST_INSTALLED" > "$HOME/.cargo/bin/cargo-version-info"
""")
            env = os.environ | {
                "HOME": folder, "PATH": f"{folder}:{os.environ['PATH']}",
                "EXPECTED_VERSION": expected, "EXTENSION": "", "TEST_CALLS": str(calls),
                "TEST_INSTALLED": installed, "TEST_FAIL": "yes" if fail else "no",
            }
            run = subprocess.run([*SHELL, install_script()], env=env, text=True, capture_output=True)
            actual = None
            if binary.exists():
                actual = subprocess.run([binary, "--tool-version"], text=True, capture_output=True).stdout.strip()
            return run, actual, calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

    def test_an_older_binary_from_another_cache_is_replaced(self):
        for existing in ['echo "cargo-version-info 1.0.72"', "echo unknown option >&2; exit 2"]:
            run, actual, calls = self.run_install(existing=existing)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(actual, f"cargo-version-info {CURRENT}")
            self.assertEqual(calls, [
                f"binstall --locked --no-confirm --force --version ={CURRENT} cargo-version-info"
            ])

    def test_the_requested_binary_is_reused(self):
        run, _, calls = self.run_install(existing=f'echo "cargo-version-info {CURRENT}"')
        self.assertEqual((run.returncode, calls), (0, []))

    def test_a_missing_binary_is_installed(self):
        run, actual, calls = self.run_install()
        self.assertEqual((run.returncode, actual, len(calls)), (0, f"cargo-version-info {CURRENT}", 1))

    def test_another_version_after_the_installation_is_an_error(self):
        run, _, _ = self.run_install(installed="1.0.72")
        self.assertNotEqual(run.returncode, 0)
        self.assertIn(f"Expected cargo-version-info {CURRENT}", run.stderr)

    def test_a_binary_that_does_not_run_after_the_installation_is_an_error(self):
        run, _, _ = self.run_install(installed='"; exit 3; "')
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("does not run", run.stderr)

    def test_a_failed_installation_is_an_error(self):
        run, _, _ = self.run_install(existing='echo "cargo-version-info 1.0.72"', fail=True)
        self.assertEqual(run.returncode, 19)

    def test_an_unresolved_latest_version_is_always_installed(self):
        run, actual, calls = self.run_install(
            existing='echo "cargo-version-info 1.0.72"', expected="latest")
        self.assertEqual((run.returncode, actual), (0, f"cargo-version-info {CURRENT}"))
        self.assertEqual(calls, ["binstall --locked --no-confirm --force cargo-version-info"])


if __name__ == "__main__":
    unittest.main()
