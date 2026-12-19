"""First-release history starts when the package manifest enters main."""

import pathlib
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SOURCE = pathlib.Path(__file__).resolve().parents[1] / ".github/actions/prepare-cargo-release/release.py"
release = runpy.run_path(str(SOURCE))


class FirstReleaseHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = pathlib.Path(temporary.name)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Release fixture")
        self.git("config", "user.email", "release@example.test")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args):
        return subprocess.check_output(
            ["git", *args], cwd=self.repo, text=True, stderr=subprocess.PIPE
        ).strip()

    def commit(self, message, filename="README.md"):
        (self.repo / filename).write_text(message + "\n")
        self.git("add", filename)
        self.git("commit", "-m", message)

    def history(self, tag=None):
        function = release["release_messages"]
        with patch.dict(function.__globals__, run=lambda *args: self.git(*args[1:])):
            return function(tag, "Cargo.toml")

    def test_excludes_pre_package_history_but_checks_manifest_commit(self):
        self.commit("Initial project setup")
        self.commit("feat(codec): add the manifest", "Cargo.toml")
        self.commit("fix(codec): validate records")
        messages = self.history()
        self.assertEqual(messages, [
            "fix(codec): validate records", "feat(codec): add the manifest",
        ])
        self.assertEqual(release["next_version"]("0.0.1", None, messages), "0.0.1")

    def test_invalid_package_history_still_fails(self):
        self.commit("Initial project setup")
        self.commit("Add the package without a valid header", "Cargo.toml")
        self.commit("fix(codec): validate records")
        with self.assertRaisesRegex(ValueError, "Conventional Commit required"):
            release["next_version"]("0.0.1", None, self.history())

    def merge(self, message, *commits):
        self.git("switch", "-c", "topic")
        for commit in commits:
            self.commit(commit, "topic.md")
        self.git("switch", "main")
        self.git("merge", "--no-ff", "-m", message, "topic")
        self.git("branch", "-d", "topic")

    def test_first_release_skips_merges_but_checks_what_they_bring_in(self):
        self.commit("feat(codec): add the manifest", "Cargo.toml")
        self.merge("Merge pull request #1 from example/topic", "docs(codec): describe it")
        messages = self.history()
        # Commits of the same second have no fixed order across a merge.
        self.assertCountEqual(messages, [
            "docs(codec): describe it", "feat(codec): add the manifest",
        ])
        self.assertEqual(release["next_version"]("0.0.1", None, messages), "0.0.1")
        self.merge("Merge pull request #2 from example/topic", "Describe it without a header")
        with self.assertRaisesRegex(ValueError, "Conventional Commit required"):
            release["next_version"]("0.0.1", None, self.history())

    def test_tagged_ranges_still_check_merges(self):
        self.commit("feat(codec): add the manifest", "Cargo.toml")
        self.git("tag", "v0.0.1")
        self.merge("Merge pull request #1 from example/topic", "fix(codec): validate records")
        with self.assertRaisesRegex(ValueError, "Conventional Commit required"):
            release["next_version"]("0.0.1", "0.0.1", self.history("v0.0.1"))

    def test_root_manifest_and_tagged_ranges(self):
        self.commit("feat(codec): add the manifest", "Cargo.toml")
        self.assertEqual(self.history(), ["feat(codec): add the manifest"])
        self.git("tag", "v0.0.1")
        self.commit("fix(codec): validate records")
        self.assertEqual(self.history("v0.0.1"), ["fix(codec): validate records"])


if __name__ == "__main__":
    unittest.main()
