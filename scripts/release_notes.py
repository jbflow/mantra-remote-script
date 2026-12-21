#!/usr/bin/env python3
"""Print the CHANGELOG.md section for one version, for use as GitHub release notes.

Exits non-zero if the section is missing or empty.

Usage:
    python scripts/release_notes.py 0.3.0
"""
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def changelog_section(text, version):
    lines = text.splitlines()
    heading = re.compile(rf"^## \[{re.escape(version)}\]")
    start = next((i for i, line in enumerate(lines) if heading.match(line)), None)
    if start is None:
        raise SystemExit(f"CHANGELOG.md has no section for [{version}]")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## [")), len(lines))
    body = "\n".join(lines[start + 1:end]).strip()
    if not body:
        raise SystemExit(f"CHANGELOG.md section for [{version}] is empty")
    return body


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        raise SystemExit("usage: release_notes.py VERSION")
    text = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    print(changelog_section(text, argv[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
