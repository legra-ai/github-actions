"""Upload one crate with `cargo publish`, and wait when crates.io says that the account publishes too fast."""

from collections import deque
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import os
import random
import re
import subprocess
import sys
import time

# The publish jobs that call this allow 90 minutes: this wait, and the work around it.
WAIT_LIMIT = timedelta(minutes=45)
# Every repository that waits is given the same moment, and crates.io then admits one version per
# minute. Different pauses keep them from all asking at once.
PAUSE_SECONDS = (10, 90)
# bounded: the end of Cargo's output, where it puts the error.
KEPT_LINES = 200
ESCAPES = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')


class UploadFailed(subprocess.CalledProcessError):
    """`cargo publish` failed; `output` is the end of what it printed."""

    def __str__(self):
        return f'cargo publish failed with exit code {self.returncode}'


class RateLimited(RuntimeError):
    """crates.io refuses the upload for now, and this run does not wait for it any longer."""

    def __init__(self, message):
        super().__init__(message)
        print(f'::error title=crates.io rate limit::{message}', flush=True)


class Refusal:
    """What crates.io said in a failed upload, if a rate limit refused it."""

    # https://github.com/rust-lang/crates.io: src/rate_limiter.rs, src/util/errors/json.rs and
    # src/controllers/krate/publish.rs
    PER_ACCOUNT = re.compile(r'You have published too many (?:updates to existing crates|new crates) '
                             r'in a short period of time')
    PER_CRATE = 'You have published too many versions of this crate in the last 24 hours'
    AGAIN = re.compile(r'Please try again after (.+?) and see ')

    def __init__(self, output):
        self.text = ' '.join(ESCAPES.sub('', output).split())

    def per_account(self):
        return self.PER_ACCOUNT.search(self.text) is not None

    def per_crate(self):
        return self.PER_CRATE in self.text

    def until(self):
        """The moment from which crates.io accepts a version again, or None if it cannot be read."""
        match = self.AGAIN.search(self.text)
        if match is None:
            return None
        try:
            moment = parsedate_to_datetime(match[1])
        except (TypeError, ValueError):
            return None
        return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


class Patience:
    """How long one run waits for crates.io in total, over all its crates."""

    def __init__(self, limit=WAIT_LIMIT, *, clock=lambda: datetime.now(timezone.utc), sleep=time.sleep,
                 pause=lambda: random.uniform(*PAUSE_SECONDS)):
        self.limit = limit
        self.clock = clock
        self.sleep = sleep
        self.pause = pause
        self.deadline = None

    def wait_until(self, moment):
        now = self.clock()
        if self.deadline is None:
            self.deadline = now + self.limit
        again = max(now, moment) + timedelta(seconds=self.pause())
        if again > self.deadline:
            raise RateLimited(
                f'crates.io accepts versions of this account again from {moment:%Y-%m-%d %H:%M:%S} UTC. That is '
                f'beyond the {self.limit.total_seconds() / 60:.0f} minutes that this run may wait in total. '
                'Run this job again after that time.')
        print(f'crates.io accepts versions of this account again from {moment:%Y-%m-%d %H:%M:%S} UTC; '
              f'trying again at {again:%H:%M:%S} UTC', flush=True)
        self.sleep((again - now).total_seconds())


class CargoUpload:
    """One `cargo publish`, repeated when crates.io names a time to try again."""

    def __init__(self, crate, command, patience):
        self.crate = crate
        self.command = command
        self.patience = patience

    def run(self, already_public):
        """Return whether Cargo uploaded the crate; False if `already_public` found it after a refusal."""
        while True:
            try:
                self.attempt()
                return True
            except UploadFailed as error:
                self.wait_after(error)
            # The refused attempt, or another run, may have published it in the meantime.
            if already_public():
                return False

    def attempt(self):
        """Run Cargo once, with its output in the log while it runs."""
        kept = deque(maxlen=KEPT_LINES)
        with subprocess.Popen(self.command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              errors='replace') as cargo:
            for line in cargo.stdout:
                print(line, end='', flush=True)
                kept.append(line)
        if cargo.returncode != 0:
            raise UploadFailed(cargo.returncode, self.command, ''.join(kept))

    def wait_after(self, error):
        """Wait as long as crates.io asks; every other failure ends the run."""
        refusal = Refusal(error.output)
        if refusal.per_crate():
            raise RateLimited(
                f'crates.io accepts no more versions of {self.crate} today: too many were published in the last '
                '24 hours. Run this job again when the oldest of them is a day old; '
                f'https://crates.io/crates/{self.crate}/versions has the times.') from error
        if not refusal.per_account():
            raise error
        moment = refusal.until()
        if moment is None:
            raise RateLimited(
                'crates.io refused the upload because this account published too much in a short time, and its answer '
                'names no time that can be read. It accepts one more version per minute, or one new crate per ten '
                'minutes: run this job again in about half an hour.') from error
        self.patience.wait_until(moment)


def main():
    """Publish the crate of the current directory; a version that is already there is a success."""
    crate, version = (os.environ[key] for key in ['RELEASE_CRATE', 'RELEASE_VERSION'])
    try:
        CargoUpload(crate, ['cargo', 'publish', '--allow-dirty'], Patience()).run(lambda: False)
    except UploadFailed as error:
        if 'already exists on crates.io' not in error.output:
            return error.returncode
        print(f'{crate} {version} is already on crates.io')
    except RateLimited:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
