# setup-dotenvage

Installs `dotenvage` with caching for environment file processing.

## Usage

```yaml
- name: Setup dotenvage
  uses: ./.github/actions/setup-dotenvage
```

## Features

- Uses cargo-binstall for fast installation
- Caches the binary between runs
- Cross-platform support
- Automatically configures PATH

## What it does

1. Sets up cargo-binstall (dependency)
2. Checks for cached `dotenvage` binary
3. Installs the exact version via cargo-binstall when the existing binary reports a different version
4. Adds `~/.cargo/bin` to PATH
5. Verifies installation

## After this step

```bash
dotenvage --help  # See available commands
```

## Dependencies

- `setup-cargo-binstall` (called automatically)

## Cross-Platform Support

Works on:

- Linux (ubuntu-latest, ubuntu-24.04, etc.)
- macOS (macos-latest, macos-15-xlarge, etc.)
- Windows (windows-latest)

## Version

The default version is 0.8.52. Set the `version` input to select another
exact version or set `DOTENVAGE_VERSION` when no input is supplied. The
action checks the installed version on every run, including cache hits.
