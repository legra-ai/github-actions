"""The release decision of `cargo version-info plan`, which owns the shared version policy."""

import json
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class ReleasePlan:
    """One planned release; versions use the policy spelling, such as 1.2.3-alpha.1."""

    release: bool
    version: str
    bump_level: str
    approval_required: bool
    baseline_tag: str | None
    tag: str | None
    revision: str | None

    @classmethod
    def read(cls, *arguments):
        # Called by its own name: a uv project has no use for Cargo itself.
        result = subprocess.run(['cargo-version-info', 'version-info', 'plan', '--format', 'json',
                                 *arguments], capture_output=True, text=True)
        if result.returncode != 0:
            raise ValueError(f'Release planning failed: {result.stderr.strip()}')
        return cls(**json.loads(result.stdout))
