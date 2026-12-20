"""install.sh and uninstall.sh (decisions 51, 54 and 55, 20 Dec 2026), run without sudo.

THE CLASS: each script makes every check before it changes anything, and a
failed check changes nothing. It changes the policy only as Shina, through a
temp file in the same folder and a rename, never through a link, and never a
policy, kept copy or policy folder another account owns. When a step fails after
the changes began, install.sh puts back what it changed. uninstall.sh refuses
without the kept copy and reports success only after the restored policy's
sha256 matches. Every file either script writes or removes is checked against a
pinned sha256.

How they run here: each test runs a copy of the real script that differs in four
lines only, a test checks. The four are the install folder (dest and guard) and
the two policy sha256s, which here are those of an invented stand-in policy.
Stub programs on PATH stand in for id (uid 0 for `id -u`), sudo (runs the
command as the test user), dscl (names the fixture's home folder) and install
(without -o and -g). Everything the scripts write or remove is under pytest's
temp folder.

The scripts use dscl and BSD stat, so the tests that run them are for macOS
only. CI's Ubuntu runner skips them; the constant checks at the top run
everywhere.
"""

from __future__ import annotations

import hashlib
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "delete-guard"
INSTALLED = "/Library/Application Support/ClaudeCode/discharge-guard"
PINNED = ("bash_guard.py", "delete.py", "uninstall.sh", "managed-settings.json", "policy-c.awk")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def constants(script: Path) -> dict:
    return dict(re.findall(r"^([A-Z_]+_SHA)=([0-9a-f]{64})$", script.read_text(), re.M))


def test_install_pins_every_file_it_installs():
    found = constants(TOOL / "install.sh")
    assert found["GUARD_SHA"] == sha256(TOOL / "bash_guard.py")
    assert found["DELETE_SHA"] == sha256(TOOL / "delete.py")
    assert found["MANAGED_SHA"] == sha256(TOOL / "managed-settings.json")
    assert found["UNINSTALL_SHA"] == sha256(TOOL / "uninstall.sh")
    assert found["POLICY_C_SHA"] == sha256(TOOL / "policy-c.awk")
    assert set(found) == {"GUARD_SHA", "DELETE_SHA", "MANAGED_SHA", "UNINSTALL_SHA",
                          "POLICY_C_SHA", "OLD_POLICY_SHA", "NEW_POLICY_SHA"}


def test_uninstall_pins_what_install_wrote():
    install, uninstall = constants(TOOL / "install.sh"), constants(TOOL / "uninstall.sh")
    assert set(uninstall) == {"MANAGED_SHA", "GUARD_SHA", "DELETE_SHA", "OLD_POLICY_SHA",
                              "NEW_POLICY_SHA"}
    assert all(uninstall[k] == install[k] for k in uninstall)


@pytest.mark.parametrize("name", ["install.sh", "uninstall.sh", "managed-settings.json"])
def test_every_file_names_the_same_install_folder(name):
    assert INSTALLED in (TOOL / name).read_text()


# The bench: a fixture home, the stubs, and the test copies.

macos = pytest.mark.skipif(sys.platform != "darwin", reason="the scripts use dscl and BSD stat")

LINE_28 = "      ]"
LINE_41 = '      "Edit(~/Projects/ai-discharge-summary/docs/_local/**)",'


def stand_in() -> str:
    """An invented stand-in for the policy, valid JSON, with line 28 closing its
    denyRead list and line 41 its last Edit() deny for the protected folders."""
    lines = ["{", '  "disableAllHooks": true,', '  "sandbox": {', '    "filesystem": {',
             '      "denyRead": [']
    lines += [f'        "~/invented/read-{n}",' for n in range(6, 27)]
    lines += ['        "~/invented/read-27"', LINE_28, "    }", "  },", '  "permissions": {',
              '    "deny": [']
    lines += [f'      "Read(~/invented/deny-{n}/**)",' for n in range(33, 41)]
    lines += [LINE_41, '      "mcp__*"', "    ]", "  }", "}"]
    return "".join(f"{line}\n" for line in lines)


STUBS = {
    "id": '#!/bin/sh\nif [ "$#" = 1 ] && [ "$1" = -u ]; then echo 0; exit 0; fi\nexec /usr/bin/id "$@"\n',
    "sudo": '#!/bin/sh\nif [ "$1" = -u ]; then shift 2; fi\nexec "$@"\n',
    "dscl": '#!/bin/sh\necho "NFSHomeDirectory: $FIXTURE_HOME"\n',
    "install": (
        f"#!{sys.executable} -I\n"
        "import os, sys\n"
        "args, skip = [], False\n"
        "for a in sys.argv[1:]:\n"
        "    if skip:\n"
        "        skip = False\n"
        "        continue\n"
        "    if a in ('-o', '-g'):\n"
        "        skip = True\n"
        "        continue\n"
        "    args.append(a)\n"
        "fail = os.environ.get('FAIL_INSTALL_ON')\n"
        "if fail and args[-1].endswith(fail):\n"
        "    sys.exit('install: failed on purpose')\n"
        "os.execv('/usr/bin/install', ['install'] + args)\n"
    ),
}


def test_copy(real: Path, dest: str, old: str, new: str) -> str:
    """The real script with its install folder and its two policy sha256s replaced."""
    out = []
    for line in real.read_text().splitlines(keepends=True):
        if line.startswith("dest="):
            line = f'dest="{dest}"\n'
        elif line.startswith("guard="):
            line = f'guard="{dest}/discharge-guard"\n'
        elif line.startswith("OLD_POLICY_SHA="):
            line = f"OLD_POLICY_SHA={old}\n"
        elif line.startswith("NEW_POLICY_SHA="):
            line = f"NEW_POLICY_SHA={new}\n"
        out.append(line)
    return "".join(out)


test_copy.__test__ = False      # a helper, not a test


class Bench:
    def __init__(self, tmp: Path, policy_text: str | None = None):
        self.tmp = tmp
        self.src = tmp / "src"
        self.src.mkdir()
        for name in PINNED:
            shutil.copy2(TOOL / name, self.src / name)
        self.home = tmp / "home"
        self.folder = self.home / ".claude"
        self.folder.mkdir(parents=True)
        self.folder.chmod(0o700)
        self.policy = self.folder / "discharge-policy.json"
        self.policy.write_text(policy_text or stand_in())
        self.policy.chmod(0o600)
        self.kept = self.folder / "discharge-policy.json.pre-guard"
        self.new = self.folder / "discharge-policy.json.guard-new"
        venv = self.home / ".venvs" / "discharge-313" / "bin"
        venv.mkdir(parents=True)
        (venv / "python").symlink_to(sys.executable)
        (self.home / "Projects" / "ai-discharge-summary").mkdir(parents=True)
        self.bin = tmp / "bin"
        self.bin.mkdir()
        for name, text in STUBS.items():
            (self.bin / name).write_text(text)
            (self.bin / name).chmod(0o755)
        self.dest = tmp / "Library" / "Application Support" / "ClaudeCode"
        self.guard = self.dest / "discharge-guard"
        self.dest.parent.mkdir(parents=True)          # /Library/Application Support exists on a Mac
        self.original = self.policy.read_bytes()
        self.old_sha = sha256(self.policy)
        good = subprocess.run(["awk", "-f", str(TOOL / "policy-c.awk")], input=stand_in(),
                              capture_output=True, text=True, check=True).stdout
        self.new_sha = hashlib.sha256(good.encode()).hexdigest()
        self.install = self.src / "install.sh"
        self.install.write_text(test_copy(TOOL / "install.sh", str(self.dest), self.old_sha, self.new_sha))
        self.uninstall = tmp / "uninstall-test.sh"
        self.uninstall.write_text(test_copy(TOOL / "uninstall.sh", str(self.dest), self.old_sha, self.new_sha))

    def run(self, script: Path, user: str | None = None, **extra):
        env = {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "FIXTURE_HOME": str(self.home),
               "SUDO_USER": user or pwd.getpwuid(os.getuid()).pw_name, **extra}
        return subprocess.run(["/bin/sh", str(script)], env=env, capture_output=True, text=True,
                              timeout=120)

    def nothing_changed(self):
        assert self.policy.read_bytes() == self.original and not self.policy.is_symlink()
        assert not os.path.lexists(self.kept) and not os.path.lexists(self.new)
        assert not os.path.lexists(self.dest)

    def installed(self):
        assert self.policy.read_bytes() != self.original and sha256(self.policy) == self.new_sha
        assert sha256(self.kept) == self.old_sha and not os.path.lexists(self.new)
        assert (self.dest / "managed-settings.json").read_bytes() == (TOOL / "managed-settings.json").read_bytes()
        for name in ("bash_guard.py", "delete.py", "uninstall.sh"):
            assert (self.guard / name).read_bytes() == (TOOL / name).read_bytes()


def snapshot(folder: Path):
    return sorted((str(p), p.is_symlink(), p.read_bytes() if p.is_file() else b"")
                  for p in folder.rglob("*"))


@pytest.fixture
def bench(tmp_path):
    return Bench(tmp_path)


@macos
@pytest.mark.parametrize("name", ["install.sh", "uninstall.sh"])
def test_the_test_copies_differ_from_the_real_scripts_in_four_lines_only(bench, name):
    real = (TOOL / name).read_text().splitlines()
    copy = (bench.install if name == "install.sh" else bench.uninstall).read_text().splitlines()
    changed = [r.split("=")[0] for r, c in zip(real, copy) if r != c]
    assert len(real) == len(copy) and changed == ["OLD_POLICY_SHA", "NEW_POLICY_SHA", "dest", "guard"]


# install.sh

@macos
def test_install_on_a_clean_bench(bench):
    done = bench.run(bench.install)
    assert done.returncode == 0, done.stderr
    bench.installed()
    assert stat.S_IMODE(bench.policy.stat().st_mode) == 0o600
    assert bench.policy.stat().st_uid == os.getuid() == bench.kept.stat().st_uid
    assert stat.S_IMODE((bench.guard / "bash_guard.py").stat().st_mode) == 0o644
    assert bench.new_sha in done.stdout and bench.old_sha in done.stdout


@macos
@pytest.mark.parametrize("name", PINNED)
def test_install_stops_when_a_pinned_file_is_changed(bench, name):
    """Finding 19: the pinned sha256s are enforced, not only written down."""
    with open(bench.src / name, "a") as f:
        f.write("\n")
    done = bench.run(bench.install)
    assert done.returncode == 1 and f"{name} is not the reviewed one" in done.stderr, done.stderr
    bench.nothing_changed()


@macos
@pytest.mark.parametrize("what", ["policy", "kept-dangling", "new-dangling", "folder"])
def test_install_stops_at_a_link(bench, tmp_path, what):
    """Finding 12: root never writes through a link. A dangling link at the kept
    copy's path passes a plain -e test, so the script checks -L too."""
    other = tmp_path / "other-account"
    other.mkdir()
    if what == "policy":
        shutil.copy2(bench.policy, other / "policy.json")
        os.replace(bench.policy, tmp_path / "moved-policy.json")
        bench.policy.symlink_to(other / "policy.json")
    elif what == "kept-dangling":
        bench.kept.symlink_to(other / "would-be-written")
    elif what == "new-dangling":
        bench.new.symlink_to(other / "would-be-written")
    else:
        os.rename(bench.folder, other / ".claude")
        bench.folder.symlink_to(other / ".claude")
    before = snapshot(other)
    done = bench.run(bench.install)
    assert done.returncode == 1 and "stopped before changing anything" in done.stderr, done.stderr
    assert snapshot(other) == before and not os.path.lexists(bench.dest)


@macos
def test_install_stops_for_a_policy_another_account_owns(bench):
    done = bench.run(bench.install, user="nobody")
    assert done.returncode == 1 and "is not owned by nobody" in done.stderr, done.stderr
    bench.nothing_changed()


@macos
def test_install_leaves_the_live_policy_as_it_was_when_option_c_fails(tmp_path):
    """Finding 13: the new policy is written to a temp file first. Here the policy
    passes its sha256 check but option (c) fails on it (line 28 is not the reviewed
    one): the live policy is left byte for byte, and the temp file is gone."""
    bad = stand_in().replace(LINE_28 + "\n", "      ],\n", 1)
    bench = Bench(tmp_path, policy_text=bad)
    done = bench.run(bench.install)
    assert done.returncode == 1 and "stopped before changing anything" in done.stderr, done.stderr
    bench.nothing_changed()


@macos
def test_install_stops_when_the_probe_fails(bench):
    stub = bench.tmp / "python-that-lets-everything-through"
    stub.write_text("#!/bin/sh\ncat >/dev/null\nexit 0\n")
    stub.chmod(0o755)
    os.replace(stub, bench.home / ".venvs" / "discharge-313" / "bin" / "python")
    done = bench.run(bench.install)
    assert done.returncode == 1 and "the guard did not refuse" in done.stderr, done.stderr
    bench.nothing_changed()


@macos
def test_install_stops_when_the_install_folder_exists(bench):
    bench.dest.mkdir(parents=True)
    done = bench.run(bench.install)
    assert done.returncode == 1 and "already exists" in done.stderr, done.stderr
    assert bench.policy.read_bytes() == bench.original and not os.path.lexists(bench.kept)


@macos
def test_install_puts_everything_back_when_a_later_step_fails(bench):
    """Finding 13: the policy has changed when the managed file fails to install;
    the policy goes back, and nothing install.sh wrote is left."""
    done = bench.run(bench.install, FAIL_INSTALL_ON="managed-settings.json")
    assert done.returncode == 1 and "put back" in done.stderr, done.stderr
    bench.nothing_changed()


# uninstall.sh

@pytest.fixture
def installed(bench):
    done = bench.run(bench.install)
    assert done.returncode == 0, done.stderr
    return bench


@macos
def test_uninstall_after_install_puts_the_policy_back_and_removes_what_install_wrote(installed):
    done = installed.run(installed.uninstall)
    assert done.returncode == 0, done.stderr
    installed.nothing_changed()
    assert f"back to sha256 {installed.old_sha} (checked)" in done.stdout


@macos
def test_uninstall_refuses_without_the_kept_copy(installed):
    """Finding 14: with no kept copy there is nothing to check the restore against."""
    os.rename(installed.kept, installed.tmp / "kept-moved")
    done = installed.run(installed.uninstall)
    assert done.returncode == 1 and "no kept copy" in done.stderr, done.stderr
    assert sha256(installed.policy) == installed.new_sha
    assert (installed.dest / "managed-settings.json").exists()


@macos
@pytest.mark.parametrize("name", ["managed-settings.json", "discharge-guard/bash_guard.py",
                                  "discharge-guard/delete.py"])
def test_uninstall_stops_when_an_installed_file_has_changed(installed, name):
    """Finding 14: each installed file is checked before anything is removed."""
    with open(installed.dest / name, "a") as f:
        f.write("\n")
    done = installed.run(installed.uninstall)
    assert done.returncode == 1 and "has changed since install" in done.stderr, done.stderr
    assert sha256(installed.policy) == installed.new_sha and installed.kept.exists()


@macos
@pytest.mark.parametrize("which", ["policy", "kept"])
def test_uninstall_stops_when_the_policy_or_the_kept_copy_has_changed(installed, which):
    with open(installed.policy if which == "policy" else installed.kept, "a") as f:
        f.write("\n")
    done = installed.run(installed.uninstall)
    assert done.returncode == 1 and "stopped before changing anything" in done.stderr, done.stderr
    assert (installed.dest / "managed-settings.json").exists()


@macos
@pytest.mark.parametrize("which", ["policy", "kept"])
def test_uninstall_stops_at_a_link(installed, which):
    path = installed.policy if which == "policy" else installed.kept
    copy = installed.tmp / f"{which}-copy"
    shutil.copy2(path, copy)
    os.replace(path, installed.tmp / f"{which}-moved")
    path.symlink_to(copy)
    done = installed.run(installed.uninstall)
    assert done.returncode == 1 and "stopped before changing anything" in done.stderr, done.stderr
    assert copy.read_bytes() == (installed.tmp / f"{which}-moved").read_bytes()


@macos
@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only folder")
def test_uninstall_reports_a_failed_restore_and_removes_nothing(installed):
    installed.folder.chmod(0o500)
    try:
        done = installed.run(installed.uninstall)
    finally:
        installed.folder.chmod(0o700)
    assert done.returncode == 1 and "uninstall.sh: stopped" in done.stderr, done.stderr
    assert "removed" not in done.stdout
    assert sha256(installed.policy) == installed.new_sha
    assert (installed.dest / "managed-settings.json").exists()
