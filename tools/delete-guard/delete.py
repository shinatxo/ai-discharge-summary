"""The delete script (decisions 51, 54, 55 and 57, Dec 2026): how a Claude Code
session deletes anything but a tracked file in this repository's work.

    ~/.venvs/discharge-313/bin/python -I -S \\
        '/Library/Application Support/ClaudeCode/discharge-guard/delete.py' PATH...

The temp folder is /tmp/claude-<uid>, with /tmp itself resolved (on Shina's
Mac /private/tmp/claude-501) and nothing else: it must be a real folder, not a
link, owned by this user. It comes from the uid, never from TMPDIR, an argument
or a flag. A path is taken as given, or from the working folder if relative;
a leading /tmp is the one link resolved in it.

It deletes a path only when, as it checks it, it lies strictly inside the temp
folder and is reached from it through real folders only. It refuses:
  no argument, an empty argument, the temp folder itself, anything outside it;
  a path with a .. part, or with a link anywhere in it, the argument itself
    included (a link inside a folder it deletes is removed as a link);
  anything at, above or inside a .git entry (a working tree or a clone);
  anything at or inside the three protected folders, or holding one;
  Claude Code's own folders in the temp folder;
  a path that ends in / or /. and is not a folder;
  a path that does not exist, and a folder it cannot read all of.
Names are compared case-folded, because the Mac's volume ignores case.

It checks every argument first, opening each folder on the way from the one
above (with O_NOFOLLOW), and keeping open the one that holds the entry. It notes
the device, inode and type of the entry, and the identity of each folder on its
way. Then it checks every entry again at the folder it holds: one refusal, or
one entry that is no longer the one it noted, and nothing is deleted. Only then
does it remove, each entry by name inside the folder it holds (unlink, or
shutil.rmtree with dir_fd, which removes a link inside a folder as a link and
never follows it), so nothing is reached through the path again. Where rmtree
cannot promise that, the script refuses to run. It prints each path it deletes.
An argument that this run has already deleted, itself or with a folder it was
in, is reported and passed over, told by identity and not by spelling.

The limits: it trusts that no other process changes the temp folder while it
runs. Decision 57 partly reverses decision 54's ruling that finding 1 be fixed,
not stated.
  (1) A checked folder that is moved before the removal is followed: if a is
      moved out of the temp folder, a checked a/f.txt is deleted where a went.
  (2) An entry replaced after its last check is deleted, whatever took its
      name, a git checkout included.
If it finds that an entry it has not yet removed has changed, it stops there and
says what it deleted before. What is inside a folder can change between the
check and the removal; rmtree still never leaves that folder.

It runs as a Bash command, so the sandbox's write rules apply on top.
No network, no state, no log.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys

PROTECTED = (("evals", "runs"), ("evals", "calibration"), ("docs", "_local"))
OWN_FOLDERS = ("bash-edit-diff", "plugin-tool-staging")   # and every name starting "-"
FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


class Refused(Exception):
    """Why a path may not be deleted."""


class Held:
    """A checked entry: the folder that holds it, held open, what it was, and the
    identity of every folder on its way from the temp folder."""

    def __init__(self, arg, rest, root, parent, st, above):
        self.arg, self.rest, self.parent, self.above = arg, rest, parent, above
        self.shown = os.path.join(root, *rest)
        self.what = (st.st_dev, st.st_ino, stat.S_IFMT(st.st_mode))
        self.folder = stat.S_ISDIR(st.st_mode)

    def unchanged(self) -> bool:
        try:
            st = os.lstat(self.rest[-1], dir_fd=self.parent)
        except OSError:
            return False
        return (st.st_dev, st.st_ino, stat.S_IFMT(st.st_mode)) == self.what

    def missing(self) -> bool:
        try:
            os.lstat(self.rest[-1], dir_fd=self.parent)
        except FileNotFoundError:
            return True
        return False

    def went_with(self, done) -> str | None:
        """How this run already deleted this entry, or None. By identity, so another
        spelling of the same path counts."""
        if any(d.folder and d.what[:2] in self.above for d in done):
            return "already gone with its folder"
        if any(d.what == self.what for d in done):
            return "already deleted"
        return None


def temp_root(tmp: str = "/tmp") -> str:
    return os.path.join(os.path.realpath(tmp), f"claude-{os.getuid()}")


def parts_below(arg: str, root: str) -> list[str]:
    """The parts of arg's path below root, read from the text alone."""
    if not arg:
        raise Refused("an empty argument")
    path = arg if os.path.isabs(arg) else os.path.join(os.getcwd(), arg)
    if path == "/tmp" or path.startswith("/tmp/"):
        path = os.path.realpath("/tmp") + path[4:]
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise Refused("a .. in the path")
    top = [p for p in root.split("/") if p]
    if parts[:len(top)] != top:
        raise Refused("outside the temp folder")
    if len(parts) == len(top):
        raise Refused("the temp folder itself")
    return parts[len(top):]


def has_protected(parts: list[str]) -> bool:
    folded = [p.casefold() for p in parts]
    return any(tuple(folded[i:i + 2]) in PROTECTED for i in range(len(folded) - 1))


def holds_git(fd: int) -> bool:
    with os.scandir(fd) as entries:
        return any(entry.name.casefold() == ".git" for entry in entries)


def open_root(root: str) -> int:
    try:
        st = os.lstat(root)
    except FileNotFoundError:
        raise Refused("the temp folder is missing") from None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise Refused("the temp folder is not a real folder")
    if st.st_uid != os.getuid():
        raise Refused("the temp folder is not owned by this user")
    fd = os.open(root, FOLDER)
    try:
        if not os.path.samestat(os.fstat(fd), st):
            raise Refused("the temp folder changed while it was opened")
    except BaseException:                       # an interrupt too: the caller has no fd to close
        os.close(fd)
        raise
    return fd


def walk(parent: int, name: str, st, rest: list[str]) -> None:
    """Refuse a folder that holds a .git entry or a protected folder, or that the
    walk cannot read all of."""
    fd = os.open(name, FOLDER, dir_fd=parent)
    try:
        if not os.path.samestat(os.fstat(fd), st):
            raise Refused("it changed while it was checked")

        def unreadable(error):
            raise Refused(f"a folder it cannot read ({error.filename or error})")

        reached = False
        for here, folders, files, _ in os.fwalk(".", dir_fd=fd, follow_symlinks=False,
                                                onerror=unreadable):
            reached = True
            if any(n.casefold() == ".git" for n in folders + files):
                raise Refused("a folder that holds a git working tree")
            base = rest + [p for p in here.split("/") if p not in ("", ".")]
            if any(has_protected(base + [f]) for f in folders):
                raise Refused("a folder that holds a protected folder")
        if not reached:
            raise Refused("a folder it cannot read")
    finally:
        os.close(fd)


def check(arg: str, root: str, root_fd: int) -> Held:
    rest = parts_below(arg, root)
    first = rest[0].casefold()
    if first.startswith("-") or first in OWN_FOLDERS:
        raise Refused("one of Claude Code's own folders")
    if ".git" in (p.casefold() for p in rest):
        raise Refused("a .git folder or file")
    if has_protected(rest):
        raise Refused("a protected folder")
    fd, above = os.dup(root_fd), []
    try:
        if holds_git(fd):
            raise Refused("inside a git working tree")
        for part in rest[:-1]:
            try:
                st = os.lstat(part, dir_fd=fd)
            except FileNotFoundError:
                raise Refused("no such path") from None
            if stat.S_ISLNK(st.st_mode):
                raise Refused("a link in its path")
            if not stat.S_ISDIR(st.st_mode):
                raise Refused("no such path")
            below = os.open(part, FOLDER, dir_fd=fd)
            os.close(fd)
            fd = below
            if not os.path.samestat(os.fstat(fd), st):
                raise Refused("it changed while it was checked")
            above.append((st.st_dev, st.st_ino))
            if holds_git(fd):
                raise Refused("inside a git working tree")
        try:
            st = os.lstat(rest[-1], dir_fd=fd)
        except FileNotFoundError:
            raise Refused("no such path") from None
        if stat.S_ISLNK(st.st_mode):
            raise Refused("a link (no link is deleted on its own: delete the folder that holds it)")
        if stat.S_ISDIR(st.st_mode):
            walk(fd, rest[-1], st, rest)
        elif arg.endswith(("/", "/.")):
            raise Refused("its path names a folder (it ends in / or /.), and it is not one")
        return Held(arg, rest, root, fd, st, above)
    except OSError as error:
        os.close(fd)
        raise Refused(f"a folder it cannot read ({error.strerror})") from None
    except BaseException:                       # a refusal, or an interrupt
        os.close(fd)
        raise


def recheck(held: list[Held]) -> list[tuple[str, str]]:
    """Decision 55: every held entry, checked again before any is removed."""
    return [(h.arg, "it changed after the check") for h in held if not h.unchanged()]


def remove(held: list[Held]) -> int:
    done: list[Held] = []
    for h in held:
        if not h.unchanged():
            gone = h.went_with(done) if h.missing() else None
            if gone:
                print(f"{gone}: {h.shown}")
                continue
            print(f"delete.py: stopped: {h.shown} changed while the removals ran. "
                  f"Deleted before it: {', '.join(d.shown for d in done) or 'nothing'}",
                  file=sys.stderr)
            return 2
        if h.folder:
            shutil.rmtree(h.rest[-1], dir_fd=h.parent)
        else:
            os.unlink(h.rest[-1], dir_fd=h.parent)
        print(f"deleted {h.shown}")
        done.append(h)
    return 0


def main(argv: list[str], root: str | None = None) -> int:
    if not shutil.rmtree.avoids_symlink_attacks:
        print("delete.py: refused: shutil.rmtree here can follow links; nothing was deleted",
              file=sys.stderr)
        return 2
    if not argv:
        print("delete.py: refused: no path given. Usage: delete.py PATH...", file=sys.stderr)
        return 2
    root = root or temp_root()
    try:
        root_fd = open_root(root)
    except Refused as why:
        print(f"delete.py: refused: {why}; nothing was deleted", file=sys.stderr)
        return 2
    held: list[Held] = []
    try:
        refused = []
        for arg in argv:
            try:
                held.append(check(arg, root, root_fd))
            except Refused as why:
                refused.append((arg, str(why)))
        if not refused:
            refused = recheck(held)
        if refused:
            for arg, why in refused:
                print(f"delete.py: refused {arg!r}: {why}", file=sys.stderr)
            print("delete.py: nothing was deleted", file=sys.stderr)
            return 2
        return remove(held)
    finally:
        for h in held:
            os.close(h.parent)
        os.close(root_fd)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
