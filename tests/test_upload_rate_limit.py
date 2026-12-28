"""An upload that crates.io refuses for its rate limit is repeated when crates.io says so, and not for ever."""
import isolation
import contextlib
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).parents[1]
SOURCE = ROOT / '.github/actions/upload-crate/upload.py'
SPEC = importlib.util.spec_from_file_location('upload_rate_limit', SOURCE)
upload = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(upload)

START = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
PER_CRATE = 'You have published too many versions of this crate in the last 24 hours'
UPDATES = 'You have published too many updates to existing crates in a short period of time'
NEW = 'You have published too many new crates in a short period of time'


def refusal(message):
    """What Cargo prints when crates.io answers 429."""
    return ('   Uploading example v1.2.3\n'
            'error: failed to publish example v1.2.3 to registry at https://crates.io\n\nCaused by:\n'
            '  the remote server responded with an error (status 429 Too Many Requests): ' + message + '\n')


def again(moment, message=UPDATES):
    date = moment if isinstance(moment, str) else moment.strftime('%a, %d %b %Y %H:%M:%S GMT')
    return refusal(f'{message}. Please try again after {date} and see https://crates.io/docs/rate-limits '
                   'for more details.')


class Clock:
    """Time that passes only while someone sleeps."""

    def __init__(self):
        self.now = START
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += timedelta(seconds=seconds)


class Cargo:
    """A `cargo` program that gives one answer after another; an empty answer is a success."""

    def __init__(self, directory, answers):
        self.directory = Path(directory)
        self.calls = self.directory / 'calls'
        for number, answer in enumerate(answers, 1):
            (self.directory / f'answer-{number}').write_text(answer)
        self.program = self.directory / 'cargo'
        self.program.write_text(
            '#!/bin/sh\ncd "$(dirname "$0")" || exit 99\necho called >> calls\n'
            'answer="answer-$(wc -l < calls | tr -d " ")"\n[ -f "$answer" ] || exit 98\n'
            'cat "$answer" >&2\n[ -s "$answer" ] && exit 101\nexit 0\n')
        self.program.chmod(self.program.stat().st_mode | stat.S_IXUSR)

    def called(self):
        return len(self.calls.read_text().splitlines()) if self.calls.exists() else 0


class UploadTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.clock = Clock()
        self.log = io.StringIO()

    def upload(self, *answers, public=lambda: False):
        self.cargo = Cargo(self.directory, answers)
        patience = upload.Patience(clock=self.clock, sleep=self.clock.sleep, pause=lambda: 20)
        with contextlib.redirect_stdout(self.log):
            return upload.CargoUpload('example', [str(self.cargo.program), 'publish'], patience).run(public)

    def test_an_accepted_upload_waits_for_nothing(self):
        self.assertTrue(self.upload(''))
        self.assertEqual((self.cargo.called(), self.clock.slept), (1, []))

    def test_it_waits_until_the_named_moment_and_a_pause(self):
        for message in [UPDATES, NEW]:
            with self.subTest(message):
                self.setUp()
                self.assertTrue(self.upload(again(START + timedelta(minutes=3), message), ''))
                self.assertEqual((self.cargo.called(), self.clock.slept), (2, [200]))

    def test_two_refusals_after_each_other_are_waited_out(self):
        answers = [again(START + timedelta(minutes=1)), again(START + timedelta(minutes=5)), '']
        self.assertTrue(self.upload(*answers))
        self.assertEqual((self.cargo.called(), self.clock.slept), (3, [80, 240]))

    def test_a_moment_in_the_past_needs_the_pause_only(self):
        self.assertTrue(self.upload(again(START - timedelta(minutes=2)), ''))
        self.assertEqual(self.clock.slept, [20])

    def test_moments_in_the_past_do_not_go_on_for_ever(self):
        with self.assertRaisesRegex(upload.RateLimited, '45 minutes'):
            self.upload(*[again(START)] * 200)
        self.assertEqual(self.clock.now - START, timedelta(minutes=45))

    def test_a_moment_beyond_the_total_limit_fails_at_once(self):
        with self.assertRaisesRegex(upload.RateLimited, '2026-12-28 12:46:00 UTC.*Run this job again'):
            self.upload(again(START + timedelta(minutes=46)))
        self.assertEqual((self.cargo.called(), self.clock.slept), (1, []))

    def test_the_total_limit_counts_all_waiting(self):
        with self.assertRaisesRegex(upload.RateLimited, '45 minutes'):
            self.upload(again(START + timedelta(minutes=30)), again(START + timedelta(minutes=50)))
        self.assertEqual((self.cargo.called(), self.clock.slept), (2, [1820]))

    def test_the_limit_of_one_crate_fails_at_once(self):
        with self.assertRaisesRegex(upload.RateLimited, 'example.*24 hours.*a day old'):
            self.upload(refusal(PER_CRATE))
        self.assertEqual((self.cargo.called(), self.clock.slept), (1, []))
        self.assertIn('::error title=crates.io rate limit::', self.log.getvalue())

    def test_a_moment_that_cannot_be_read_fails_at_once(self):
        for answer in [again('soon'), refusal(UPDATES), again('Mon, 99 Foo 2026 25:00:00 GMT')]:
            with self.subTest(answer):
                self.setUp()
                with self.assertRaisesRegex(upload.RateLimited, 'no time that can be read.*half an hour'):
                    self.upload(answer)
                self.assertEqual((self.cargo.called(), self.clock.slept), (1, []))

    def test_a_version_that_became_public_is_not_uploaded_again(self):
        public = MagicMock(return_value=True)
        self.assertFalse(self.upload(again(START + timedelta(minutes=1)), public=public))
        self.assertEqual(self.cargo.called(), 1)
        public.assert_called_once_with()

    def test_another_error_fails_as_cargo_does(self):
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            self.upload('error: no matching package named `missing` found\n')
        self.assertEqual((failure.exception.returncode, self.clock.slept), (101, []))

    def test_the_output_of_cargo_is_in_the_log(self):
        self.upload(again(START), '')
        self.assertIn('Uploading example v1.2.3\n', self.log.getvalue())
        self.assertIn('trying again at 12:00:20 UTC', self.log.getvalue())

    def test_colours_and_line_ends_do_not_hide_the_refusal(self):
        text = again(START + timedelta(minutes=1)).replace('too many', 'too\x1b[0m\n  many')
        self.assertEqual(upload.Refusal(text).until(), START + timedelta(minutes=1))
        self.assertTrue(upload.Refusal(text).per_account())

    def test_the_pauses_differ(self):
        patience = upload.Patience()
        pauses = {patience.pause() for _ in range(20)}
        self.assertGreater(len(pauses), 1)
        self.assertTrue(all(10 <= pause <= 90 for pause in pauses))


class ProgramTests(unittest.TestCase):
    """The program behind the action `upload-crate`."""

    def program(self, answer):
        with tempfile.TemporaryDirectory() as directory:
            Cargo(directory, [answer])
            path = directory + os.pathsep + os.environ['PATH']
            with patch.dict(os.environ, PATH=path, RELEASE_CRATE='example', RELEASE_VERSION='1.2.3'):
                return subprocess.run([sys.executable, str(SOURCE)], capture_output=True, text=True)

    def test_a_version_that_exists_is_a_success(self):
        done = self.program('error: crate example@1.2.3 already exists on crates.io index\n')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('example 1.2.3 is already on crates.io', done.stdout)

    def test_a_failure_keeps_its_exit_code(self):
        self.assertEqual(self.program('error: something else\n').returncode, 101)

    def test_a_rate_limit_fails_with_a_sentence_and_no_traceback(self):
        done = self.program(refusal(PER_CRATE))
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertIn('Run this job again when the oldest of them is a day old', done.stdout)


class WorkflowTests(unittest.TestCase):
    def test_the_jobs_that_publish_allow_the_whole_wait(self):
        for name, job in [('cargo-maintenance', 'publish'), ('cargo-auto-version-bump', 'bump-version')]:
            text = (ROOT / f'.github/workflows/{name}.yml').read_text()
            body = text.split(f'\n  {job}:\n', 1)[1]
            minutes = int(body.split('    timeout-minutes: ', 1)[1].split('\n', 1)[0])
            self.assertGreaterEqual(timedelta(minutes=minutes), upload.WAIT_LIMIT + timedelta(minutes=30), name)


if __name__ == '__main__':
    unittest.main()
