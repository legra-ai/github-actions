# generate-changelog

Generates a changelog from conventional commits using
cargo-version-info.

## Usage

```yaml
- name: Generate changelog
  uses: ./.github/actions/generate-changelog
  with:
    revision: ${{ github.sha }}
    output-file: CHANGELOG.md # optional, defaults to CHANGELOG.md
```

## Inputs

| Input         | Description                               | Required | Default        |
| ------------- | ----------------------------------------- | -------- | -------------- |
| `revision`    | Git revision of the release (must exist)  | Yes      | -              |
| `output-file` | File to write changelog to                | No       | `CHANGELOG.md` |

The checkout needs the full history and the tags: use `fetch-depth: 0`
with `actions/checkout`.

## Features

- Uses `cargo version-info changelog` for unified version management
- Lists what came after the previous version tag in the history of the
  revision, up to the revision itself
- Gives the same entries before and after the release tag is created
- Lists everything at the first release

## What it does

1. Sets up cargo-version-info (dependency)
2. Calls `cargo version-info changelog --at <revision> --output <file>`
3. Generates changelog based on conventional commits

## Dependencies

- `setup-cargo-version-info` (called automatically)

## Output

Creates a markdown file with the changelog for the specified release.

## Example

```yaml
- name: Generate changelog
  uses: ./.github/actions/generate-changelog
  with:
    revision: ${{ github.sha }}
    output-file: CHANGELOG.md
```
