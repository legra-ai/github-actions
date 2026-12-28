# Upload crate

Runs `cargo publish --allow-dirty` in the working directory. Supply
`CARGO_REGISTRY_TOKEN` through the calling step's env. A version that is already
on crates.io is a success, so that a rerun is safe.

crates.io limits how fast one account publishes: 30 new versions at once and
then one per minute, and 5 new crates at once and then one per 10 minutes. It
answers with the time from which it accepts the next one. This action waits
until then, plus 10 to 90 seconds because other repositories wait for the same
moment, and tries again. It waits at most 45 minutes in total. If the job has a
`timeout-minutes`, make it at least 90.

It fails at once, with a sentence that says when to run the job again, if

- crates.io accepts no more versions of this crate for now, because too many
  were published in the last 24 hours;
- the answer has no time that can be read;
- the time is beyond the 45 minutes.

Any other error of Cargo ends the action with Cargo's exit code. The output of
Cargo is in the log while it runs.

`publish-tested-crate` uses the same code (`upload.py`). It also looks whether
the validated revision has become public before it tries again.
