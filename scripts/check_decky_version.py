"""Checks that the Steam Deck plugin's version went up if the plugin changed.

The plugin ships the Linux agent's files, and its users are told about an
update only when the version in decky/package.json goes up. So a change to
either since the last full release needs a new version, even when the change
was made for desktop Linux. Run from anywhere in the repository, before
tagging:

    python scripts/check_decky_version.py [tag being released]

The release workflow runs it too, before anything is published. Needs the
repository's tags and history. Exits non-zero if the version has to change.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FULL_RELEASE = re.compile(r"\d{4}\.\d+\.\d+")
VERSION = re.compile(r"\d+\.\d+\.\d+")
# What the plugin is made of. Left out: its readme and license, and what only
# builds the panel (package.json, the lockfile, and the TypeScript setup).
# After a dependency update that changes the panel, raise the version by hand.
PLUGIN_PATHS = (
    "linux/gsa_linux.py", "linux/gsa_server.py", "linux/gsa_emulators.py",
    "linux/gsa_epic.py",
    "decky/main.py", "decky/src", "decky/plugin.json", "decky/requirements-vendor.txt",
)


def parse(version: str) -> tuple[int, ...]:
    if not VERSION.fullmatch(version):
        raise ValueError(f"decky/package.json's version must look like 1.2.3, found {version!r}")
    return tuple(int(part) for part in version.split("."))


def problem(version: str, previous: str | None, changed: list[str]) -> str:
    """Why this version can't be released, or "" if it can. previous is the
    last release's version, or None if that release had no plugin."""
    try:
        new = parse(version)
    except ValueError as e:
        return str(e)
    if previous is None:
        return ""
    if new < parse(previous):
        return f"decky/package.json has {version}, older than the last release's {previous}."
    if changed and new == parse(previous):
        return (f"The Steam Deck plugin changed ({', '.join(changed)}) but its version is still "
                f"{version}. Raise it in decky/package.json, or Deck users won't hear about it.")
    return ""


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def last_release(releasing: str) -> str:
    """The newest full release's tag in this history, other than this one."""
    tags = [tag for tag in git("tag", "--merged", "HEAD").splitlines()
            if FULL_RELEASE.fullmatch(tag) and tag != releasing]
    return max(tags, key=lambda tag: tuple(map(int, tag.split("."))), default="")


def main() -> int:
    releasing = sys.argv[1] if len(sys.argv) > 1 else ""
    version = json.loads((ROOT / "decky/package.json").read_text(encoding="utf-8"))["version"]
    tag = last_release(releasing)
    if not tag:
        print("No earlier release found. Fetch the tags and history first.")
        return 1
    previous = None
    if git("ls-tree", "--name-only", tag, "decky/package.json"):
        previous = json.loads(git("show", f"{tag}:decky/package.json"))["version"]
    changed = git("diff", "--name-only", tag, "--", *PLUGIN_PATHS).splitlines()
    if error := problem(version, previous, changed):
        print(error)
        return 1
    print(f"Steam Deck plugin {version} (last release, {tag}: {previous or 'not included'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
