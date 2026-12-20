"""The delete script, tools/delete-guard/delete.py (decision 51, 20 Dec 2026).

THE CLASS: it deletes a path only when the path, and where its links lead, lie
strictly inside Claude Code's temp folder, outside any git working tree, the
three protected folders and Claude Code's own folders; it refuses everything
else, and one refusal means nothing is deleted.

The tests run it in-process, with a folder under pytest's tmp_path standing in
for the temp folder (main's `root` argument, which the command line cannot
set). Every file they delete is one they made there. The script is loaded at
test time, so this file collects before it exists.
"""

from __future__ import annotations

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


def test_a_link_inside_is_removed_as_a_link(mod, root):
    target = make(root / "target.txt")
    link = root / "link"
    link.symlink_to(target)
    assert delete(mod, root, link) == 0
    assert not os.path.lexists(link) and target.read_text() == "x"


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


def _git_dir(root):
    make(root / "clone" / ".git" / "HEAD")
    return root / "clone"


def _worktree_file(root):
    make(root / "wt" / ".git", "gitdir: /elsewhere")
    return make(root / "wt" / "f.txt")


REFUSALS = [
    ("empty", lambda r, o: "", "an empty argument"),
    ("root", lambda r, o: r, "the temp folder itself"),
    ("root-slash", lambda r, o: f"{r}/", "the temp folder itself"),
    ("root-dotdot", lambda r, o: (r / "a").mkdir() or r / "a" / "..", "the temp folder itself"),
    ("outside", lambda r, o: o / "keep.txt", "outside the temp folder"),
    ("dotdot-escape", lambda r, o: r / ".." / "outside" / "keep.txt", "outside the temp folder"),
    ("link-out-file", lambda r, o: _link(r / "l", o / "keep.txt"), "a link that leads out"),
    ("link-out-folder", lambda r, o: _link(r / "l", o), "a link that leads out"),
    ("through-a-link", lambda r, o: _link(r / "l", o) / "keep.txt", "outside the temp folder"),
    ("no-such-path", lambda r, o: r / "nope", "no such path"),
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
]


@pytest.mark.parametrize("build,reason", [(b, w) for _, b, w in REFUSALS], ids=[n for n, _, _ in REFUSALS])
def test_refused(mod, root, outside, capsys, build, reason):
    arg = build(root, outside)
    before = sorted(str(p) for p in root.parent.rglob("*"))
    assert delete(mod, root, arg) == 2
    err = capsys.readouterr().err
    assert reason in err and "nothing was deleted" in err, err
    assert sorted(str(p) for p in root.parent.rglob("*")) == before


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


def test_the_temp_folder_comes_from_the_uid_not_tmpdir(mod, monkeypatch):
    monkeypatch.setenv("TMPDIR", "/")
    assert mod.temp_root() == os.path.realpath(f"/tmp/claude-{os.getuid()}")


def test_from_the_command_line_with_no_argument_it_refuses():
    done = subprocess.run([sys.executable, "-I", "-S", str(DELETE)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 2 and "no path given" in done.stderr and done.stdout == ""
