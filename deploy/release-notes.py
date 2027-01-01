#!/usr/bin/env python3
"""Print the text of a release page: the section of one version in CHANGELOG.md.

    python3 -I deploy/release-notes.py VERSION [CHANGELOG]

GitHub shows every line break of a release text, so wrapped lines are joined.
Standard library only; called by the release workflow.
"""

import re
import sys
from pathlib import Path

INSTALL = (
    "### Install or upgrade\n\n"
    "Take the archive for your architecture and follow the "
    "[installation guide](docs/installation.md). It also shows how to verify the download. "
    "The same archive [upgrades](docs/upgrade-and-backup.md) an existing gateway.\n"
)
#: Lines that never continue the one before: headings, list items, code fences.
STARTS = re.compile(r"\s*(#|[-*] |\d+\. |```)")


def section(changelog: str, version: str) -> list[str]:
    heading = re.compile(rf"## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}")
    lines = iter(changelog.splitlines())
    if not any(heading.fullmatch(line) for line in lines):
        sys.exit(f"ERROR: the changelog has no section with a date for version {version}")
    found = []
    for line in lines:
        if line.startswith(("## ", "[Unreleased]: ")):
            break
        found.append(line.rstrip())
    return found


def unwrap(lines: list[str]) -> str:
    """One line per paragraph and list item. Code blocks stay as they are."""
    result: list[str] = []
    in_code = continues = False
    for line in lines:
        fence = line.lstrip().startswith("```")
        if continues and line and not in_code and not STARTS.match(line):
            result[-1] += " " + line.strip()
            continue
        result.append(line)
        in_code ^= fence
        continues = bool(line) and not in_code and not fence and not line.startswith("#")
    return "\n".join(result).strip() + "\n"


def main() -> None:
    if len(sys.argv) not in (2, 3):
        sys.exit("usage: release-notes.py VERSION [CHANGELOG]")
    default = Path(__file__).resolve().parent.parent / "CHANGELOG.md"
    changelog = Path(sys.argv[2]) if len(sys.argv) == 3 else default
    print(unwrap(section(changelog.read_text(encoding="utf-8"), sys.argv[1])))
    print(INSTALL, end="")


if __name__ == "__main__":
    main()
