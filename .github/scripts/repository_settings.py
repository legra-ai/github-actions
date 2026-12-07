"""Reconcile declared GitHub repository settings with an installation token."""

import argparse
import json
from pathlib import Path
import subprocess


def matches(live, desired):
    if isinstance(desired, dict):
        return isinstance(live, dict) and all(
            key in live and matches(live[key], value) for key, value in desired.items()
        )
    if isinstance(desired, list):
        if not isinstance(live, list) or len(live) != len(desired):
            return False
        remaining = live.copy()
        for value in desired:
            for index, candidate in enumerate(remaining):
                if matches(candidate, value):
                    remaining.pop(index)
                    break
            else:
                return False
        return True
    return live == desired


def reconcile(api, repository, policy, apply):
    path = f"repos/{repository}"
    current = api("GET", path)
    settings = {key: value for key, value in policy["settings"].items() if current.get(key) != value}
    operations = []
    if settings:
        operations.append(("repository settings", "PATCH", path, settings))
    rules_path = f"{path}/rulesets"
    rulesets = api("GET", f"{rules_path}?includes_parents=false")
    for desired in policy["rulesets"]:
        name = desired["name"]
        found = [rule for rule in rulesets if rule["name"] == name]
        if len(found) > 1:
            raise ValueError(f"multiple repository rulesets named {name}")
        if not found:
            operations.append((f"create ruleset {name}", "POST", rules_path, desired))
            continue
        rule_path = f"{rules_path}/{found[0]['id']}"
        existing = api("GET", rule_path)
        if "bypass_actors" not in existing:
            raise ValueError(f"cannot read bypass actors for {name}")
        if not matches(existing, desired):
            operations.append((f"update ruleset {name}", "PUT", rule_path, desired))
    if apply:
        for _, method, target, body in operations:
            api(method, target, body)
    return [description for description, _, _, _ in operations]


def github_api(method, path, body=None):
    command = ["gh", "api", "--method", method, path]
    if body is not None:
        command.extend(["--input", "-"])
    result = subprocess.run(
        command, input=json.dumps(body) if body is not None else None,
        stdout=subprocess.PIPE, text=True, check=True,
    )
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    parser.add_argument("repository")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    policy = json.loads(args.policy.read_text())[args.repository]
    operations = reconcile(github_api, args.repository, policy, args.apply)
    for operation in operations:
        print(f"{args.repository}: {operation}")
    if args.apply and reconcile(github_api, args.repository, policy, False):
        raise SystemExit(f"{args.repository}: settings still differ after reconciliation")
    if not operations:
        print(f"{args.repository}: in policy")


if __name__ == "__main__":
    main()
