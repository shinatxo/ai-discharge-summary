"""The delete script (decision 51, 20 Dec 2026): the one way a Claude Code
session deletes files in this repository's work.

    ~/.venvs/discharge-313/bin/python -I -S \\
        '/Library/Application Support/ClaudeCode/discharge-guard/delete.py' PATH...

It deletes a path only when the path, and where its links lead, lie strictly
inside Claude Code's temp folder: /tmp/claude-<uid> with links resolved (on
Shina's Mac /private/tmp/claude-501). The folder comes from the uid, never
from TMPDIR, an argument or a flag.

It refuses no argument, an empty argument, the temp folder itself, anything
outside it or led out of it by a link, anything at, above or inside a .git
entry (a working tree or a clone), anything at or inside the three protected
folders, Claude Code's own folders in the temp folder, and a path that does
not exist. It checks every argument first: one refusal and nothing is
deleted. A folder goes with shutil.rmtree, which removes a link inside it as
a link and never follows it; where rmtree cannot promise that, the script
refuses to run. It prints each path it deletes.

It runs as a Bash command, so the sandbox's write rules apply on top.
No network, no state, no log.
"""

from __future__ import annotations

import os
import shutil
import sys

PROTECTED = (("evals", "runs"), ("evals", "calibration"), ("docs", "_local"))
OWN_FOLDERS = ("bash-edit-diff", "plugin-tool-staging")   # and every name starting "-"


def temp_root() -> str:
    return os.path.realpath(f"/tmp/claude-{os.getuid()}")


def inside(path: str, root: str) -> bool:
    return path.startswith(root + os.sep)


def has_protected(parts: list[str]) -> bool:
    return any(tuple(parts[i:i + 2]) in PROTECTED for i in range(len(parts) - 1))


def location(arg: str) -> str:
    """Where the entry itself is: its folder's links resolved, not its own."""
    path = os.path.abspath(arg)
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


def refusal(arg: str, root: str) -> str | None:
    """Why arg may not be deleted, or None when it may."""
    if not arg:
        return "an empty argument"
    entry, real = location(arg), os.path.realpath(arg)
    if root in (entry, real):
        return "the temp folder itself"
    if not inside(entry, root):
        return "outside the temp folder"
    if not inside(real, root):
        return "a link that leads out of the temp folder"
    if not os.path.lexists(entry):
        return "no such path"
    first = entry[len(root) + 1:].split(os.sep)[0]
    if first.startswith("-") or first in OWN_FOLDERS:
        return "one of Claude Code's own folders"
    for path in (entry, real):
        parts = path.split(os.sep)
        if ".git" in parts:
            return "a .git folder or file"
        if has_protected(parts):
            return "a protected folder"
    folder = os.path.dirname(entry)
    while folder == root or inside(folder, root):
        if os.path.lexists(os.path.join(folder, ".git")):
            return "inside a git working tree"
        if folder == root:
            break
        folder = os.path.dirname(folder)
    if os.path.isdir(entry) and not os.path.islink(entry):
        for here, folders, files in os.walk(entry):
            if ".git" in folders or ".git" in files:
                return "a folder that holds a git working tree"
            if any(has_protected(here.split(os.sep) + [f]) for f in folders):
                return "a folder that holds a protected folder"
    return None


def main(argv: list[str], root: str | None = None) -> int:
    root = root or temp_root()
    if not shutil.rmtree.avoids_symlink_attacks:
        print("delete.py: refused: shutil.rmtree here can follow links; nothing was deleted",
              file=sys.stderr)
        return 2
    if not argv:
        print("delete.py: refused: no path given. Usage: delete.py PATH...", file=sys.stderr)
        return 2
    refused = [(arg, why) for arg in argv if (why := refusal(arg, root))]
    if refused:
        for arg, why in refused:
            print(f"delete.py: refused {arg!r}: {why}", file=sys.stderr)
        print("delete.py: nothing was deleted", file=sys.stderr)
        return 2
    for arg in argv:
        entry = location(arg)
        if not os.path.lexists(entry):
            print(f"already gone with its folder: {entry}")
        elif os.path.isdir(entry) and not os.path.islink(entry):
            shutil.rmtree(entry)
            print(f"deleted {entry}")
        else:
            os.unlink(entry)
            print(f"deleted {entry}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
