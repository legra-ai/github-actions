import isolation
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "scripts"))
from repository_settings import reconcile


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.policy = {
            "settings": {"allow_squash_merge": True},
            "rulesets": [
                {"name": "review", "target": "branch", "enforcement": "active",
                 "conditions": {}, "bypass_actors": [],
                 "rules": [{"type": "pull_request", "parameters": {"required_approving_review_count": 1}}]},
            ],
        }
        self.calls = []
        self.live = dict(self.policy["rulesets"][0], id=1)

    def api(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.endswith("includes_parents=false"):
            return [{"id": 1, "name": "review"}]
        if path.endswith("/1"):
            return self.live
        return {"allow_squash_merge": False}

    def test_dry_run_and_apply_only_change_managed_fields(self):
        self.assertEqual(reconcile(self.api, "org/repo", self.policy, False), ["repository settings"])
        self.assertTrue(all(method == "GET" for method, _, _ in self.calls))
        reconcile(self.api, "org/repo", self.policy, True)
        writes = [call for call in self.calls if call[0] != "GET"]
        self.assertEqual(writes, [("PATCH", "repos/org/repo", {"allow_squash_merge": True})])

    def test_github_defaults_do_not_cause_repeated_updates(self):
        self.live = dict(self.live, rules=[{"type": "pull_request", "parameters": {
            "required_approving_review_count": 1, "require_code_owner_review": False,
        }}])
        self.assertEqual(reconcile(self.api, "org/repo", self.policy, False), ["repository settings"])

    def test_added_bypass_actor_is_drift(self):
        self.live = dict(self.live, bypass_actors=[{"actor_type": "Integration", "actor_id": 42}])
        self.assertIn("update ruleset review", reconcile(self.api, "org/repo", self.policy, False))

    def test_hidden_bypass_actors_fail_before_write(self):
        del self.live["bypass_actors"]
        with self.assertRaisesRegex(ValueError, "bypass"):
            reconcile(self.api, "org/repo", self.policy, True)
        self.assertTrue(all(method == "GET" for method, _, _ in self.calls))
