#!/usr/bin/env bats
# The text of the release page, made from the changelog.

setup() {
    NOTES="$BATS_TEST_DIRNAME/../release-notes.py"
    LOG="$BATS_TEST_TMPDIR/CHANGELOG.md"
    cat >"$LOG" <<'EOF'
# Changelog

## [Unreleased]

- Not finished.

## [0.3.0] - unreleased

- Not dated.

## [0.2.0] - 2026-02-03

A sentence that is
wrapped twice in
the file.

### Added

- One entry, also
  wrapped.
- Another entry
  - with a detail
    of its own.

```bash
first command
second command
```

## [0.1.0] - 2026-01-02

- Old entry.

[Unreleased]: https://example.com/compare
[0.2.0]: https://example.com/0.2.0
EOF
}

@test "release notes hold one version, with a line per paragraph and entry" {
    run python3 -I "$NOTES" 0.2.0 "$LOG"
    echo "$output"
    [ "$status" -eq 0 ]
    [ "${lines[0]}" = "A sentence that is wrapped twice in the file." ]
    [ "${lines[1]}" = "### Added" ]
    [ "${lines[2]}" = "- One entry, also wrapped." ]
    [ "${lines[3]}" = "- Another entry" ]
    [ "${lines[4]}" = "  - with a detail of its own." ]
    [[ "$output" == *$'```bash\nfirst command\nsecond command\n```'* ]]
    [[ "$output" == *"### Install or upgrade"* ]]
    [[ "$output" != *"0.2.0"* && "$output" != *"Old entry"* && "$output" != *"Not "* ]]
}

@test "the notes of the oldest version end before the links" {
    run python3 -I "$NOTES" 0.1.0 "$LOG"
    echo "$output"
    [ "$status" -eq 0 ]
    [ "${lines[0]}" = "- Old entry." ]
    [ "${lines[1]}" = "### Install or upgrade" ]
}

@test "there are no release notes without a section that has a date" {
    for version in 0.3.0 0.4.0 0.2 Unreleased; do
        run python3 -I "$NOTES" "$version" "$LOG"
        echo "$version: $output"
        [ "$status" -ne 0 ]
        [[ "$output" == *"no section with a date"* ]]
    done
}
