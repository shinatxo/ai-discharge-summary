"""The delete script, tools/delete-guard/delete.py (decisions 51, 54, 55 and 57, Dec 2026).

THE CLASS: it deletes a path only when, as it checks it, the path lies strictly
inside Claude Code's temp folder, a real folder (not a link) owned by this user,
and is reached from it through real folders only, with no .. part and no link
anywhere in it, the argument itself included; outside any git working tree, the
three protected folders and Claude Code's own folders, with names compared
case-folded; and, when the path ends in / or /., names a folder. It refuses the
rest. One refusal, a folder it cannot read, or an entry that is no longer the
one it noted when it checks each again before removing any, means nothing is
deleted. What it removes it reaches through the folders it held open from the
check, never through the path again.

It trusts that no other process changes the temp folder while it runs (decision
57). The two tests named test_limit_... show what happens when one does.

The tests run it in-process, with a folder under pytest's tmp_path standing in
for the temp folder (main's `root` argument, which the command line cannot
set). Every file they delete is one they made there. The script is loaded at
test time, so this file collects before it exists.
"""

from __future__ import annotations

import builtins
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

DELETE = Path(__file__).resolve().parents[1] / "tools" / "delete-guard" / "delete.py"


@pytest.fixture
def mod():
    assert DELETE.is_file(), f"the delete script is missing: {DELETE}"
    spec = importlib.util.spec_from_file_location("delete_guard_delete", DELETE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "claude-tmp"
    folder.mkdir()
    return Path(os.path.realpath(folder))


@pytest.fixture
def outside(tmp_path):
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "keep.txt").write_text("keep")
    return Path(os.path.realpath(folder))


def make(path: Path, text="x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def delete(mod, root, *args):
    return mod.main([str(a) for a in args], root=str(root))


def test_deletes_a_file_and_prints_it(mod, root, capsys):
    f = make(root / "a.txt")
    assert delete(mod, root, f) == 0 and not f.exists()
    assert capsys.readouterr().out == f"deleted {f}\n"


def test_deletes_a_folder_with_its_contents(mod, root):
    d = root / "export"
    make(d / "tests" / "test_x.py")
    make(d / "src" / "a.py")
    assert delete(mod, root, d) == 0 and not d.exists()


def test_deletes_several_paths_and_prints_each(mod, root, capsys):
    a, b = make(root / "a.txt"), make(root / "s" / "b.txt")
    assert delete(mod, root, a, b) == 0 and not a.exists() and not b.exists()
    assert capsys.readouterr().out.splitlines() == [f"deleted {a}", f"deleted {b}"]


def test_a_path_inside_a_folder_already_deleted_is_reported_not_refused(mod, root, capsys):
    d = root / "d"
    f = make(d / "f.txt")
    assert delete(mod, root, d, f) == 0 and not d.exists()
    assert capsys.readouterr().out.splitlines() == [f"deleted {d}", f"already gone with its folder: {f}"]


def test_a_relative_path_is_taken_from_the_working_folder(mod, root, monkeypatch, capsys):
    f = make(root / "sub" / "a.txt")
    monkeypatch.chdir(root)
    assert mod.main(["sub/a.txt"], root=str(root)) == 0 and not f.exists()
    assert capsys.readouterr().out == f"deleted {f}\n"


def test_a_folder_holding_a_link_out_is_deleted_and_the_target_kept(mod, root, outside):
    d = root / "d"
    d.mkdir()
    (d / "out").symlink_to(outside)
    (d / "out-file").symlink_to(outside / "keep.txt")
    assert delete(mod, root, d) == 0 and not d.exists()
    assert (outside / "keep.txt").read_text() == "keep"


def test_rmtree_here_removes_links_as_links():
    """The platform property the script relies on (it refuses to run without it)."""
    assert shutil.rmtree.avoids_symlink_attacks


# Each refusal: (name, build(root, outside) -> the argument, words in the reason).
def _link(at: Path, to: Path) -> Path:
    at.symlink_to(to)
    return at


def _git_dir(root, name=".git"):
    make(root / "clone" / name / "HEAD")
    return root / "clone"


def _worktree_file(root, name=".git"):
    make(root / "wt" / name, "gitdir: /elsewhere")
    return make(root / "wt" / "f.txt")


def _nested_link(root):
    """link -> nested/sub, so link/../x is nested/x to the system, but root/x to a
    lexical reading of the path (finding 4)."""
    make(root / "nested" / "sub" / "keep.txt")
    make(root / "nested" / "x")
    make(root / "x")
    _link(root / "link", root / "nested" / "sub")
    return f"{root}/link/../x"


REFUSALS = [
    ("empty", lambda r, o: "", "an empty argument"),
    ("root", lambda r, o: r, "the temp folder itself"),
    ("root-slash", lambda r, o: f"{r}/", "the temp folder itself"),
    ("root-dotdot", lambda r, o: (r / "a").mkdir() or f"{r}/a/..", "a .. in the path"),
    ("outside", lambda r, o: o / "keep.txt", "outside the temp folder"),
    ("dotdot-escape", lambda r, o: f"{r}/../outside/keep.txt", "a .. in the path"),
    ("dotdot-inside", lambda r, o: make(r / "b") and f"{r}/a/../b", "a .. in the path"),
    ("dotdot-through-a-link", lambda r, o: _nested_link(r), "a .. in the path"),
    ("link-out-file", lambda r, o: _link(r / "l", o / "keep.txt"), "a link"),
    ("link-out-folder", lambda r, o: _link(r / "l", o), "a link"),
    ("link-inside", lambda r, o: _link(r / "l", make(r / "target.txt")), "a link"),
    ("through-a-link", lambda r, o: _link(r / "l", o) / "keep.txt", "a link in its path"),
    ("no-such-path", lambda r, o: r / "nope", "no such path"),
    ("no-such-folder", lambda r, o: r / "nope" / "x", "no such path"),
    ("git-folder-inside", lambda r, o: _git_dir(r), "holds a git working tree"),
    ("in-a-worktree", lambda r, o: _worktree_file(r), "inside a git working tree"),
    ("the-git-folder", lambda r, o: _git_dir(r) / ".git", "a .git folder or file"),
    ("protected-runs", lambda r, o: make(r / "x" / "evals" / "runs" / "a.json"), "a protected folder"),
    ("protected-calibration", lambda r, o: make(r / "x" / "evals" / "calibration" / "a"), "a protected folder"),
    ("protected-local", lambda r, o: make(r / "x" / "docs" / "_local" / "a.png"), "a protected folder"),
    ("holds-protected", lambda r, o: make(r / "x" / "evals" / "runs" / "a.json").parents[2], "holds a protected folder"),
    ("session-folder", lambda r, o: make(r / "-Users-x-project" / "s1" / "tasks" / "a.output"), "Claude Code's own folders"),
    ("bash-edit-diff", lambda r, o: make(r / "bash-edit-diff" / "a"), "Claude Code's own folders"),
    ("plugin-tool-staging", lambda r, o: make(r / "plugin-tool-staging" / "a"), "Claude Code's own folders"),
    ("a-root-flag", lambda r, o: "--root", "outside the temp folder"),   # a word, never a flag
    # Finding 3: names compared case-folded, as the Mac's volume compares them.
    ("protected-local-upper", lambda r, o: make(r / "x" / "DOCS" / "_LOCAL" / "a.png"), "a protected folder"),
    ("protected-runs-mixed", lambda r, o: make(r / "x" / "Evals" / "Runs" / "a.json"), "a protected folder"),
    ("holds-protected-mixed", lambda r, o: make(r / "x" / "Docs" / "_Local" / "a").parents[2], "holds a protected folder"),
    ("git-folder-upper", lambda r, o: _git_dir(r, ".GIT"), "holds a git working tree"),
    ("the-git-folder-upper", lambda r, o: _git_dir(r, ".GIT") / ".GIT", "a .git folder or file"),
    ("in-a-worktree-upper", lambda r, o: _worktree_file(r, ".Git"), "inside a git working tree"),
    ("bash-edit-diff-mixed", lambda r, o: make(r / "Bash-Edit-Diff" / "a"), "Claude Code's own folders"),
    ("plugin-tool-staging-upper", lambda r, o: make(r / "PLUGIN-TOOL-STAGING" / "a"), "Claude Code's own folders"),
    # Re-check 1, finding 10: a path that names a folder, given for something that is not one.
    ("file-slash", lambda r, o: f"{make(r / 'f')}/", "names a folder"),
    ("file-two-slashes", lambda r, o: f"{make(r / 'f')}//", "names a folder"),
    ("file-dot", lambda r, o: f"{make(r / 'f')}/.", "names a folder"),
    ("file-dot-slash", lambda r, o: f"{make(r / 'f')}/./", "names a folder"),
    ("pipe-slash", lambda r, o: os.mkfifo(r / "p") or f"{r}/p/", "names a folder"),
]


def snapshot(folder: Path):
    return sorted((str(p), p.is_symlink()) for p in folder.rglob("*"))


@pytest.mark.parametrize("build,reason", [(b, w) for _, b, w in REFUSALS], ids=[n for n, _, _ in REFUSALS])
def test_refused(mod, root, outside, capsys, build, reason):
    arg = build(root, outside)
    before = snapshot(root.parent)
    assert delete(mod, root, arg) == 2
    err = capsys.readouterr().err
    assert reason in err and "nothing was deleted" in err, err
    assert snapshot(root.parent) == before


@pytest.mark.parametrize("end", ["/", "//", "/.", "/./"])
def test_a_folder_given_with_a_slash_or_a_dot_is_deleted(mod, root, end):
    make(root / "d" / "f.txt")
    assert delete(mod, root, f"{root}/d{end}") == 0 and not (root / "d").exists()


def test_no_argument_is_refused(mod, root, capsys):
    assert mod.main([], root=str(root)) == 2
    assert "no path given" in capsys.readouterr().err


def test_all_or_nothing(mod, root, outside, capsys):
    good = make(root / "good.txt")
    assert delete(mod, root, good, outside / "keep.txt") == 2
    assert good.exists() and (outside / "keep.txt").exists()
    assert "nothing was deleted" in capsys.readouterr().err


def test_it_refuses_to_run_where_rmtree_can_follow_links(mod, root, monkeypatch, capsys):
    good = make(root / "good.txt")
    monkeypatch.setattr(shutil.rmtree, "avoids_symlink_attacks", False)
    assert delete(mod, root, good) == 2 and good.exists()
    assert "can follow links" in capsys.readouterr().err


# Finding 2: the temp folder itself must be a real folder this user owns.

def test_the_temp_folder_comes_from_the_uid_with_only_tmp_resolved(mod, monkeypatch):
    monkeypatch.setenv("TMPDIR", "/")
    assert mod.temp_root() == os.path.join(os.path.realpath("/tmp"), f"claude-{os.getuid()}")


def test_a_tmp_spelling_of_the_temp_folder_is_the_same_folder(mod):
    root = mod.temp_root()
    assert mod.parts_below(f"/tmp/claude-{os.getuid()}/a/b.txt", root) == ["a", "b.txt"]
    assert mod.parts_below(f"{root}/./a//b.txt", root) == ["a", "b.txt"]


def test_a_temp_folder_that_is_a_link_is_refused(mod, tmp_path, capsys):
    """If /tmp/claude-<uid> were a link into a checkout, the checkout's folder must
    not become the temp folder: the root is not resolved through a link."""
    fake_tmp = tmp_path / "tmp"
    fake_tmp.mkdir()
    keep = make(tmp_path / "checkout" / "sub" / "keep.txt")
    make(tmp_path / "checkout" / ".git" / "HEAD")
    (fake_tmp / f"claude-{os.getuid()}").symlink_to(tmp_path / "checkout" / "sub")
    root = mod.temp_root(str(fake_tmp))
    assert root == os.path.join(os.path.realpath(fake_tmp), f"claude-{os.getuid()}")
    assert mod.main([f"{root}/keep.txt"], root=root) == 2 and keep.exists()
    assert "the temp folder is not a real folder" in capsys.readouterr().err


def test_a_temp_folder_another_user_owns_is_refused(mod, root, monkeypatch, capsys):
    good = make(root / "good.txt")
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    assert delete(mod, root, good) == 2 and good.exists()
    assert "not owned by this user" in capsys.readouterr().err


def test_a_missing_temp_folder_is_refused(mod, tmp_path, capsys):
    assert mod.main([str(tmp_path / "gone" / "a")], root=str(tmp_path / "gone")) == 2
    assert "the temp folder is missing" in capsys.readouterr().err


@pytest.mark.parametrize("step,fails,error", [("open_root", "fstat", OSError("injected")),
                                              ("open_root", "fstat", KeyboardInterrupt()),
                                              ("check", "scandir", KeyboardInterrupt())],
                         ids=["the-temp-folder-os-error", "the-temp-folder-interrupt", "a-check-interrupt"])
def test_a_folder_it_opened_is_closed_when_a_later_step_fails(mod, root, monkeypatch, step, fails, error):
    """Re-check 1, finding 16: open_root and check close the descriptor they opened
    on any exception before they hand it over."""
    target, root_fd = make(root / "f.txt"), mod.open_root(str(root))
    opened = []

    def spy(real):
        def opening(*args, **kw):
            opened.append(real(*args, **kw))
            return opened[-1]
        return opening

    def fail(*args, **kw):
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", spy(os.open))
        patch.setattr(os, "dup", spy(os.dup))
        patch.setattr(os, fails, fail)
        with pytest.raises(type(error)):
            mod.open_root(str(root)) if step == "open_root" else mod.check(str(target), str(root), root_fd)
    os.close(root_fd)
    [fd] = opened
    try:
        os.fstat(fd)
    except OSError:
        return
    os.close(fd)
    pytest.fail("a folder it opened was left open")


# Finding 16 of round 1: a folder the walk cannot read is refused, before anything is deleted.

@pytest.fixture
def locked(root):
    folder = root / "d" / "locked"
    make(folder / ".git" / "HEAD")
    folder.chmod(0)
    yield folder
    folder.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
def test_a_folder_it_cannot_read_is_refused(mod, root, locked, capsys):
    assert delete(mod, root, root / "d") == 2
    err = capsys.readouterr().err
    assert "a folder it cannot read" in err and "nothing was deleted" in err, err
    locked.chmod(0o700)
    assert (locked / ".git" / "HEAD").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
def test_an_unreadable_folder_later_in_the_list_keeps_the_earlier_ones(mod, root, locked):
    good = make(root / "good.txt")
    assert delete(mod, root, good, root / "d") == 2 and good.exists()


# Finding 1 and decision 55: a change between the check and the removal.

def wrap_recheck(mod, monkeypatch, change):
    original = mod.recheck

    def recheck(held):
        change()
        return original(held)

    monkeypatch.setattr(mod, "recheck", recheck)


def test_a_checked_folder_swapped_for_a_link_does_not_lead_the_delete_out(mod, root, outside, monkeypatch):
    """The parent is replaced by a link to outside after the check. The script holds
    the folder it checked, so it deletes there, and outside is untouched."""
    target = make(root / "a" / "keep.txt")
    (outside / "keep.txt").write_text("outside")

    def swap():
        os.rename(root / "a", root / "a.old")
        (root / "a").symlink_to(outside)

    wrap_recheck(mod, monkeypatch, swap)
    assert delete(mod, root, target) == 0
    assert (outside / "keep.txt").read_text() == "outside"
    assert not (root / "a.old" / "keep.txt").exists()


def test_an_entry_changed_after_the_check_stops_everything(mod, root, monkeypatch, capsys):
    """Decision 55: every held entry is checked again before any is removed."""
    a, b = make(root / "a.txt"), make(root / "b.txt")

    def change():
        make(root / "b.new", "new")
        os.replace(root / "b.new", b)

    wrap_recheck(mod, monkeypatch, change)
    assert delete(mod, root, a, b) == 2
    err = capsys.readouterr().err
    assert "changed after the check" in err and "nothing was deleted" in err, err
    assert a.exists() and b.read_text() == "new"


def test_an_entry_changed_while_the_removals_run_stops_there(mod, root, outside, monkeypatch, capsys):
    """A change it does find while the removals run: the script stops at the changed
    entry and says what it deleted before it."""
    a, b = make(root / "a.txt"), make(root / "b.txt")
    swapped = []

    def spy(*args, **kw):
        builtins.print(*args, **kw)
        if args and str(args[0]).startswith("deleted ") and not swapped:
            (root / "b.link").symlink_to(outside)
            os.replace(root / "b.link", b)
            swapped.append(True)

    monkeypatch.setattr(mod, "print", spy, raising=False)
    assert delete(mod, root, a, b) == 2
    err = capsys.readouterr().err
    assert "changed while the removals ran" in err and str(a) in err, err
    assert not a.exists() and b.is_symlink() and (outside / "keep.txt").read_text() == "keep"


# Re-check 1, finding 17: an argument that this run has already deleted, told by identity.

def case_insensitive(folder: Path) -> bool:
    (folder / "CaseProbe").mkdir()
    return (folder / "caseprobe").exists()


@pytest.mark.parametrize("name", ["a.txt", "d"], ids=["a-file", "a-folder"])
def test_an_argument_given_twice_is_reported_not_refused(mod, root, capsys, name):
    make(root / "a.txt")
    make(root / "d" / "f.txt")
    assert delete(mod, root, root / name, root / name) == 0 and not (root / name).exists()
    assert capsys.readouterr().out.splitlines() == [f"deleted {root / name}", f"already deleted: {root / name}"]


@pytest.mark.parametrize("first,second,word", [("a.txt", "A.TXT", "already deleted"),
                                               ("d", "D/f.txt", "already gone with its folder")],
                         ids=["the-same-file", "a-file-in-the-folder"])
def test_another_spelling_of_what_it_deleted_is_reported_too(mod, root, tmp_path, capsys, first, second, word):
    if not case_insensitive(tmp_path):
        pytest.skip("this volume is case-sensitive: the other spelling is another entry")
    make(root / "a.txt")
    make(root / "d" / "f.txt")
    assert delete(mod, root, root / first, root / second) == 0 and not (root / first).exists()
    assert capsys.readouterr().out.splitlines() == [f"deleted {root / first}", f"{word}: {root / second}"]


def test_two_hard_links_to_one_file_are_both_deleted(mod, root, capsys):
    a, b = make(root / "a.txt"), root / "b.txt"
    os.link(a, b)
    assert delete(mod, root, a, b) == 0 and not a.exists() and not b.exists()
    assert capsys.readouterr().out.splitlines() == [f"deleted {a}", f"deleted {b}"]


def test_an_entry_something_else_removed_is_still_a_change(mod, root, monkeypatch, capsys):
    a, b = make(root / "a.txt"), make(root / "d" / "b.txt")

    def spy(*args, **kw):
        builtins.print(*args, **kw)
        if args and str(args[0]).startswith("deleted "):
            os.rename(b, root / "taken-away")

    monkeypatch.setattr(mod, "print", spy, raising=False)
    assert delete(mod, root, a, b) == 2
    err = capsys.readouterr().err
    assert f"{b} changed while the removals ran" in err and str(a) in err, err
    assert (root / "taken-away").exists()


# The docstring's two limits (decision 57): the script trusts that no other process changes the
# temp folder while it runs. Everything here is made under pytest's temp folder.

def test_limit_1_a_checked_folder_that_is_moved_is_followed(mod, root, outside, monkeypatch):
    target = make(root / "a" / "f.txt")
    make(outside / "a.txt")
    wrap_recheck(mod, monkeypatch, lambda: os.rename(root / "a", outside / "a"))
    assert delete(mod, root, target) == 0
    assert (outside / "a").is_dir() and not (outside / "a" / "f.txt").exists()
    assert (outside / "keep.txt").exists() and (outside / "a.txt").exists()


def test_limit_2_an_entry_replaced_after_its_last_check_is_deleted(mod, root, outside, monkeypatch):
    b, checkout = root / "b", outside / "checkout"
    make(b / "f.txt")
    make(checkout / ".git" / "HEAD")
    original, answers = mod.Held.unchanged, []

    def unchanged(self):
        answers.append(original(self))
        if len(answers) == 2:                   # the last check, just before the removal
            os.rename(b, root / "b.old")
            os.rename(checkout, b)
        return answers[-1]

    monkeypatch.setattr(mod.Held, "unchanged", unchanged)
    assert delete(mod, root, b) == 0
    assert answers == [True, True] and not b.exists() and (root / "b.old" / "f.txt").exists()


def test_from_the_command_line_with_no_argument_it_refuses():
    done = subprocess.run([sys.executable, "-I", "-S", str(DELETE)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 2 and "no path given" in done.stderr and done.stdout == ""
