#!/usr/bin/env bash
# Make ~/.cargo/bin hold the requested version of a cargo tool.
#
# usage: install-cargo-tool.sh <crate> <version, or latest> <argument that prints the version>
#
# Other caches, such as that of Swatinem/rust-cache, restore an older binary to
# the same place, and it can then have been saved under the key of a newer
# version. So only the version that the binary itself reports counts.
crate="$1"
version="$2"
version_argument="$3"

binary="$HOME/.cargo/bin/$crate"
if [ "${RUNNER_OS:-}" = Windows ]; then
  binary="$binary.exe"
fi

# The last word that the binary prints, or nothing when it does not run.
installed_version() {
  local output
  if chmod +x "$binary" 2>/dev/null && output=$("$binary" "$version_argument" 2>/dev/null); then
    output="${output%$'\r'}"
    printf '%s' "${output##* }"
  fi
}

if [ "$(installed_version)" != "$version" ]; then
  requested=()
  if [ "$version" != latest ]; then
    requested=(--version "=$version")
  fi
  cargo binstall --locked --no-confirm --force "${requested[@]}" "$crate" || exit $?
fi

installed="$(installed_version)"
if [ -z "$installed" ]; then
  printf '%s does not run after its installation\n' "$crate" >&2
  exit 1
fi
if [ "$version" != latest ] && [ "$installed" != "$version" ]; then
  printf 'Expected %s %s, but found %s\n' "$crate" "$version" "$installed" >&2
  exit 1
fi
printf '✓ %s %s is ready\n' "$crate" "$installed"
