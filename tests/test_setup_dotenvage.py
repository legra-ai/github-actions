import isolation
from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest

ACTION = Path(__file__).resolve().parents[1] / ".github/actions/setup-dotenvage/action.yml"


def install_script():
    source = ACTION.read_text()
    names = ("Install the requested dotenvage version", "Install dotenvage if not cached")
    for name in names:
        marker = f"    - name: {name}\n"
        if marker in source:
            step = source.split(marker, 1)[1].split("\n    - name:", 1)[0]
            script = step.split("      run: |\n", 1)[1]
            return "\n".join(line[8:] for line in script.splitlines())
    raise AssertionError("dotenvage installation step missing")


def program(path, source):
    path.write_text("#!/usr/bin/env bash\n" + source + "\n")
    path.chmod(0o755)


class SetupDotenvageTest(unittest.TestCase):
    def run_install(self, existing=None, installed="0.8.52", fail=False):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            bin_dir = home / ".cargo/bin"
            bin_dir.mkdir(parents=True)
            binary = bin_dir / "dotenvage"
            marker = home / "calls"
            if existing:
                program(binary, f'printf "dotenvage {existing}\\n"')
            program(home / "cargo", """
printf '%s\\n' "$*" >> "$TEST_CALLS"
if [ "$TEST_FAIL" = yes ]; then
    exit 19
fi
printf '#!/bin/bash\\nprintf "dotenvage %s\\\\n"\\n' "$TEST_INSTALLED" > "$HOME/.cargo/bin/dotenvage"
chmod +x "$HOME/.cargo/bin/dotenvage"
""")
            env = os.environ | {
                "HOME": tmp, "PATH": f"{tmp}:{os.environ['PATH']}",
                "EXPECTED_DOTENVAGE_VERSION": "0.8.52", "DOTENVAGE_EXTENSION": "",
                "TEST_CALLS": str(marker), "TEST_INSTALLED": installed,
                "TEST_FAIL": "yes" if fail else "no",
            }
            # Substitute the two expressions used by the old shell body when
            # the same regression is run against that revision.
            code = re.sub(r"\$\{\{ steps.version.outputs.version \}\}", "0.8.52", install_script())
            code = re.sub(r"\$\{\{ runner.os[^}]+\}\}", "", code)
            run = subprocess.run(["bash", "-c", code], env=env, text=True, capture_output=True)
            actual = subprocess.check_output([binary, "--version"], text=True).strip() if binary.exists() else None
            calls = marker.read_text().splitlines() if marker.exists() else []
            return run, actual, calls

    def test_default_version_uses_the_current_release(self):
        source = ACTION.read_text().split("    - name: Determine version\n", 1)[1]
        step = source.split("\n    - name:", 1)[0].split("      run: |\n", 1)[1]
        script = "\n".join(line[8:] for line in step.splitlines())
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "github-output"
            env = os.environ | {
                "INPUT_DOTENVAGE_VERSION": "", "DOTENVAGE_VERSION": "",
                "GITHUB_OUTPUT": str(output),
            }
            subprocess.run(["bash", "-c", script], env=env, check=True, capture_output=True)
            self.assertEqual(output.read_text(), "version=0.8.56\n")

    def test_stale_binary_is_replaced_by_exact_requested_version(self):
        run, actual, calls = self.run_install(existing="0.2.2")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(actual, "dotenvage 0.8.52")
        self.assertEqual(len(calls), 1)
        self.assertIn("--version =0.8.52 dotenvage", calls[0])

    def test_matching_binary_is_reused(self):
        run, actual, calls = self.run_install(existing="0.8.52")
        self.assertEqual((run.returncode, actual, calls), (0, "dotenvage 0.8.52", []))

    def test_rejects_a_different_version_after_install(self):
        run, actual, calls = self.run_install(installed="0.8.51")
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(actual, "dotenvage 0.8.51")
        self.assertEqual(len(calls), 1)

    def test_install_failure_does_not_try_an_unpinned_version(self):
        run, _, calls = self.run_install(fail=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
