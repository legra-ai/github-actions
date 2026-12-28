import isolation
from pathlib import Path
import os
import subprocess
import unittest

ACTION = Path(__file__).resolve().parents[1] / ".github/actions/setup-dioxus/action.yml"


def download_script():
    marker = "    - name: Download Dioxus CLI if not cached\n"
    step = ACTION.read_text().split(marker, 1)[1].split("\n    - name:", 1)[0]
    body = step.split("      run: |\n", 1)[1]
    script = "\n".join(line[8:] for line in body.splitlines())
    return script.replace("${{ inputs.version }}", "0.7.3")


def run_download(os_name, arch):
    shell = """
OSTYPE=unexpected
curl() { printf '%s\n' "$2"; }
powershell.exe() { :; }
tar() { :; }
mkdir() { :; }
mv() { :; }
chmod() { :; }
rm() { :; }
"""
    return subprocess.run(
        ["bash", "-c", shell + download_script()],
        env=os.environ | {"RUNNER_OS": os_name, "RUNNER_ARCH": arch},
        check=False, text=True, capture_output=True,
    )


class SetupDioxusTest(unittest.TestCase):
    def test_download_uses_runner_platform(self):
        expected = {
            ("Linux", "X64"): "x86_64-unknown-linux-gnu.tar.gz",
            ("Linux", "ARM64"): "aarch64-unknown-linux-gnu.tar.gz",
            ("macOS", "ARM64"): "aarch64-apple-darwin.tar.gz",
            ("Windows", "X64"): "x86_64-pc-windows-msvc.zip",
        }
        for (os_name, arch), asset in expected.items():
            with self.subTest(os=os_name, arch=arch):
                run = run_download(os_name, arch)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(
                    run.stdout.strip(),
                    f"https://github.com/DioxusLabs/dioxus/releases/download/v0.7.3/dx-{asset}",
                )

    def test_rejects_an_unsupported_platform_before_downloading(self):
        run = run_download("macOS", "X64")
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(run.stdout, "")
        self.assertIn("Unsupported Dioxus prebuilt runner", run.stderr)


if __name__ == "__main__":
    unittest.main()
