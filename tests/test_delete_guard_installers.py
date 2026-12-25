"""install.sh and uninstall.sh (decisions 51, 54, 55, 57, 64, 67 and 70, Dec 2026), run without sudo.

THE CLASS: each script makes its checks before it changes anything, and a failed
check changes nothing. It changes the policy only as Shina, through a temp file
in the same folder and a rename, and refuses a policy, kept copy or policy folder
that is a link or that another account owns. Only one install.sh runs at a time.
It compares what it installed, and the policy, with their pins before it lets go
of recovery; when a step fails after the changes began, it puts the policy back
and removes what that run made. Recovery goes by what the policy holds, not by a
record that an interrupt can leave behind the facts, and removes the kept copy, a
file of its own, only when it reads the same sha256 for both (decision 67).
uninstall.sh refuses without the kept copy, reports success only after the
restored policy's sha256 matches, and makes a folder it could not remove an error
unless the folder holds other files. Wherever either stops, the hook is not left
without its script. Every file either script writes or removes is checked against
a pinned sha256. Both trust that no other program writes the policy while they run
(decision 70); four rows show what that costs.

How they run here: each test runs a copy of the real script that differs in four
lines only, a test checks. The four are the install folder (dest and guard) and
the two policy sha256s, which here are those of an invented stand-in policy.
Stub programs on PATH stand in for id (uid 0 for `id -u`), sudo (runs the
command as the test user), dscl (names the fixture's home folder) and install
(without -o and -g). The stubs for awk, cat, shasum, rmdir and ls run the real
program, and fail, wait or act first or after only where a test asks. awk is the
last program install.sh runs before its last check, so what a test does there
comes after the checks that a path is free. The stubs for chmod, mv, mkdir, cp and
rm, and sudo's when it starts a shell, run the real program and then, after the
one step a test names, that test's own lines: an interrupt, another program's
policy, or both. The step stub can kill the script after any step. Everything the
scripts write or remove is under pytest's temp folder.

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
import signal
import stat
import subprocess
import shlex
import sys
import time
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


def test_the_readmes_command_rebuilds_the_old_policy_and_a_second_run_leaves_it_alone(tmp_path):
    """Decisions 70 and 74: the README's own line, beside the last resort, run twice on the stand-in
    policy, which another program changes in between. The second run fails its check, and leaves the
    good copy that the first one made, because each run makes a file of its own. The line's sha256 is
    the pinned one; here the stand-in's takes its place."""
    old_sha = constants(TOOL / "install.sh")["OLD_POLICY_SHA"]
    resort = (TOOL / "README.md").read_text().split("3. The last resort")[1].split("\n## ")[0]
    [command] = re.findall(r"`(p=~/\.claude/discharge-policy\.json; [^`]*)`", resort)
    assert command.count(old_sha) == 1
    command = command.replace(old_sha, hashlib.sha256(stand_in().encode()).hexdigest())
    policy = tmp_path / ".claude" / "discharge-policy.json"
    policy.parent.mkdir()
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}

    def run(holds):
        """The line, run while the policy holds this: how it ended, and every file beside the policy."""
        policy.write_text(holds)
        done = subprocess.run(["/bin/sh", "-c", command], env=env,
                              capture_output=True, text=True, timeout=60)
        assert policy.read_text() == holds      # it only reads the policy
        return done, {p.name: p.read_text() for p in policy.parent.iterdir() if p != policy}

    new = subprocess.run(["awk", "-f", str(TOOL / "policy-c.awk")], input=stand_in(),
                         capture_output=True, text=True, check=True).stdout
    changed = new.replace('"~/invented/read-6"', '"~/invented/another-programs"')
    assert len({stand_in(), new, changed}) == 3
    first, made = run(new)
    assert first.returncode == 0 and first.stdout.endswith(": OK\n"), first.stderr
    assert list(made.values()) == [stand_in()]
    second, both = run(changed)
    assert second.returncode == 1 and second.stdout.endswith(": FAILED\n"), second.stderr
    assert {name: both[name] for name in made} == made      # the first run's file is still the old policy
    assert len(both) == 2                                   # and the second run made one of its own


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
    # A copy that stops part-way, where a test asks: the first ten bytes, and a failure.
    "cat": ('#!/bin/sh\n[ -n "${FAIL_CAT:-}" ] || exec /bin/cat "$@"\n'
            'head -c 10 "$1"\necho "cat: failed on purpose" >&2\nexit 1\n'),
    "dscl": '#!/bin/sh\necho "NFSHomeDirectory: $FIXTURE_HOME"\n',
    "install": (
        f"#!{sys.executable} -I\n"
        "import os, subprocess, sys\n"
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
        "first_only = os.environ.get('FAIL_INSTALL_AFTER_FIRST')\n"
        "if first_only:\n"
        "    args = args[:3] + args[-1:]                 # -m, the mode, the first file, the folder\n"
        "code = subprocess.call(['/usr/bin/install'] + args)\n"
        "change = os.environ.get('CHANGE_INSTALLED')\n"
        "target = args[-1] + change if change and args[-1].endswith('/') else args[-1]\n"
        "if change and target.endswith('/' + change) and os.path.exists(target):\n"
        "    open(target, 'a').write('\\n')\n"
        "if os.environ.get('CHANGE_POLICY'):\n"
        "    open(os.environ['CHANGE_POLICY'], 'a').write('\\n')\n"
        "if subprocess.call(['step', str(os.getppid()), 'install ' + os.path.basename(args[-1].rstrip('/'))]):\n"
        "    sys.exit(1)\n"
        "sys.exit('install: failed on purpose after one file' if first_only else code)\n"
    ),
    # The stubs of the programs that change something call this after each change, a step. STEPS keeps the
    # list. After the step KILL_AFTER, once the step KILL_FROM is on the list, it sends SIGKILL to the
    # script, whose process id is $1, and the program that ran the step stops too.
    "step": ('#!/bin/sh\n[ -n "${STEPS:-}" ] || exit 0\necho "$2" >> "$STEPS"\n'
             '{ [ "$2" = "${KILL_AFTER:-}" ] && grep -qxF "${KILL_FROM:-$2}" "$STEPS"; } || exit 0\n'
             'kill -KILL "$1"\nexit 1\n'),
    "awk": '#!/bin/sh\n/usr/bin/awk "$@" || exit $?\nif [ -n "${AFTER_CHECKS:-}" ]; then sh "$AFTER_CHECKS"; fi\n',
    # The wait is bounded: 30 seconds at most.
    "shasum": (
        '#!/bin/sh\n'
        'for last; do :; done\n'
        'case "$last" in "${FAIL_SHA_UNDER:-//none}"*) echo "shasum: failed on purpose" >&2; exit 1;; esac\n'
        'if [ -e "${FAIL_SHA_ONCE_THERE:-//none}" ]; then echo "shasum: failed on purpose" >&2; exit 1; fi\n'
        'out=$(/usr/bin/shasum "$@") || exit $?\n'
        # AFTER_LOOK: the test's lines, once, just after the policy's sha256 is read for the second time.
        'case "${AFTER_LOOK:+$last}" in */discharge-policy.json)\n'
        '  if [ ! -e "$AFTER_LOOK.1" ]; then : > "$AFTER_LOOK.1"\n'
        '  elif [ ! -e "$AFTER_LOOK.2" ]; then : > "$AFTER_LOOK.2"; . "$AFTER_LOOK"; fi;;\nesac\n'
        'if [ -n "${HOLD:-}" ] && [ ! -e "$HOLD.held" ]; then\n'
        '  : > "$HOLD.held"\n'
        '  n=0\n'
        '  while [ ! -e "$HOLD.go" ] && [ "$n" -lt 300 ]; do sleep 0.1; n=$((n + 1)); done\n'
        'fi\n'
        'printf "%s\\n" "$out"\n'
    ),
    "rmdir": ('#!/bin/sh\nfor last; do :; done\n'
              'case "$last" in *"${FAIL_RMDIR_ON:-//none}") echo "rmdir: failed on purpose" >&2; exit 1;; esac\n'
              '/bin/rmdir "$@" || exit $?\nstep "$PPID" "rmdir ${last##*/}"\n'),
    "ls": ('#!/bin/sh\nfor last; do :; done\n'
           'case "$last" in *"${FAIL_LS_ON:-//none}") echo "ls: failed on purpose" >&2; exit 1;; esac\n'
           'exec /bin/ls "$@"\n'),
}
# rm takes its names one at a time, so that each is a step; as the real one does, it goes on after a
# name it cannot remove, and then exits 1.
RUN = {name: f'for last; do :; done\n/bin/{name} "$@" || exit $?\nstep "$PPID" "{name} ${{last##*/}}" || exit 1\n'
       for name in ("chmod", "mv", "mkdir", "cp")}
# sudo runs its command as the test user. A shell run this way writes the file it is given last: a step.
RUN["sudo"] = ('if [ "$1" = -u ]; then shift 2; fi\n[ "$1" = sh ] || exec "$@"\nfor last; do :; done\n'
               '"$@" || exit $?\nstep "$PPID" "sh ${last##*/}" || exit 1\n')
RUN["rm"] = ('code=0\nfor last; do\n  case "$last" in\n    -f) continue;;\n'
             '    *"${FAIL_RM_ON:-//none}") echo "rm: failed on purpose" >&2; code=1; continue;;\n  esac\n'
             '  /bin/rm -f "$last" || { code=1; continue; }\n  step "$PPID" "rm ${last##*/}" || exit 1\ndone\n'
             '[ "$code" = 0 ] || exit 1\n')
# After the one step a test names, each of them runs the test's lines in its own shell, where $PPID
# is the installer. It does so once, so the calls that recovery makes later are left alone.
STUBS |= {name: (f'#!/bin/sh\n{run}'
                 f'if [ "${{AFTER_STEP:-}}" = "{"sh" if name == "sudo" else name} ${{last##*/}}" ] && '
                 '[ ! -e "$ACTED" ]; then\n  : > "$ACTED"\n  . "$THEN"\nfi\n')
          for name, run in RUN.items()}
INTERRUPT = 'kill -INT "$PPID"\nkill -INT $$\n'     # as Ctrl-C does: the script, and the program it is running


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

    def env(self, user: str | None = None, **extra):
        return {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "FIXTURE_HOME": str(self.home),
                "SUDO_USER": user or pwd.getpwuid(os.getuid()).pw_name, **extra}

    def run(self, script: Path, user: str | None = None, **extra):
        # An interrupt works in the script even when the tests run with it ignored, as in the background.
        return subprocess.run(["/bin/sh", str(script)], env=self.env(user, **extra), capture_output=True,
                              text=True, timeout=120,
                              preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))

    def run_then(self, script: Path, step: str, then: str, **extra):
        """Run it, and the shell lines `then` once `step`, a program and the name it acts on, has succeeded."""
        lines, acted = self.tmp / "then.sh", self.tmp / "acted"
        lines.write_text(then)
        done = self.run(script, AFTER_STEP=step, THEN=str(lines), ACTED=str(acted), **extra)
        assert acted.exists(), f"the script never ran: {step}"
        return done

    def nothing_changed(self):
        assert self.policy.read_bytes() == self.original and not self.policy.is_symlink()
        assert not os.path.lexists(self.kept) and not os.path.lexists(self.new)
        assert not os.path.lexists(self.dest)

    def left(self):
        return [name for name in ("kept", "new", "dest", "guard") if os.path.lexists(getattr(self, name))]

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


# Re-check 1, findings 3 and 12, and decision 64.

@macos
def test_a_second_install_stops_while_the_first_is_in_its_checks(bench):
    """Finding 3: two runs could pass the checks together. The first is held just
    after its checks that nothing is there yet; the second must stop."""
    hold = bench.tmp / "hold"
    first = subprocess.Popen(["/bin/sh", str(bench.install)], env=bench.env(HOLD=str(hold)),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(200):
            if Path(f"{hold}.held").exists():
                break
            time.sleep(0.05)
        assert Path(f"{hold}.held").exists(), "the first run never reached its checks"
        second = bench.run(bench.install)
        assert second.returncode == 1 and "another install.sh is running" in second.stderr, second.stderr
        bench.nothing_changed()
    finally:
        Path(f"{hold}.go").touch()
        _, err = first.communicate(timeout=60)
    assert first.returncode == 0, err
    bench.installed()
    assert os.listdir(bench.dest.parent) == ["ClaudeCode"]          # the lock leaves nothing behind


@macos
@pytest.mark.parametrize("what", ["kept-copy", "kept-copy-folder", "install-folder", "managed-settings"])
def test_what_appears_after_the_checks_is_never_changed_or_removed(bench, what):
    """Finding 3: another account's or program's file at a path install.sh checked
    was free. It must stop, put the policy back, and leave that file as it is."""
    theirs = {"kept-copy": [bench.kept],
              "kept-copy-folder": [bench.kept / "theirs.txt"],
              "install-folder": [bench.guard / n for n in ("bash_guard.py", "delete.py", "uninstall.sh")],
              "managed-settings": [bench.dest / "managed-settings.json"]}[what]
    script = bench.tmp / "after-checks.sh"
    script.write_text("".join(f"mkdir -p {shlex.quote(str(p.parent))} && printf theirs > {shlex.quote(str(p))}\n"
                              for p in theirs))
    done = bench.run(bench.install, AFTER_CHECKS=str(script))
    assert done.returncode == 1 and "a step failed" in done.stderr, done.stderr
    assert [p.read_text() for p in theirs] == ["theirs"] * len(theirs)
    assert bench.policy.read_bytes() == bench.original and not os.path.lexists(bench.new)
    if what.startswith("kept-copy"):
        assert not os.path.lexists(bench.dest)
        assert bench.kept.is_file() or list(bench.kept.iterdir()) == theirs
    else:
        assert not os.path.lexists(bench.kept)
        assert sorted(p for p in bench.dest.rglob("*") if p.is_file()) == sorted(theirs)


@macos
def test_a_policy_something_else_changed_first_is_left_as_it_is(bench):
    """Finding 3: the policy changes after its check and before the kept copy is
    made. This run has not changed it, so recovery leaves it, says so, and removes
    the kept copy that this run made."""
    script = bench.tmp / "after-checks.sh"
    script.write_text(f"echo >> {shlex.quote(str(bench.policy))}\n")
    done = bench.run(bench.install, AFTER_CHECKS=str(script))
    assert done.returncode == 1 and "this run has not changed it" in done.stderr, done.stderr
    assert bench.policy.read_bytes() == bench.original + b"\n"
    assert not any(os.path.lexists(p) for p in (bench.kept, bench.new, bench.dest))


@macos
def test_a_copy_that_fails_after_its_first_file_leaves_nothing_behind(bench):
    """Decision 64: once this run has made a folder, recovery removes the names it
    installs there, whether or not the copying finished."""
    done = bench.run(bench.install, FAIL_INSTALL_AFTER_FIRST="1")
    assert done.returncode == 1 and "after one file" in done.stderr and "put back" in done.stderr, done.stderr
    bench.nothing_changed()


@macos
@pytest.mark.parametrize("extra", [
    {"CHANGE_INSTALLED": "bash_guard.py"}, {"CHANGE_INSTALLED": "delete.py"},
    {"CHANGE_INSTALLED": "uninstall.sh"}, {"CHANGE_INSTALLED": "managed-settings.json"},
    {"CHANGE_POLICY": "POLICY"}, {"FAIL_SHA_UNDER": "DEST"}],
    ids=["guard", "delete-script", "uninstall", "managed-settings", "policy", "sha256-cannot-be-read"])
def test_install_compares_what_it_installed_before_it_lets_go_of_recovery(bench, extra):
    """Finding 12: a file that is not its pin once installed, a policy changed
    during the install, or a sha256 that cannot be read puts everything back."""
    names = {"POLICY": str(bench.policy), "DEST": str(bench.dest)}
    done = bench.run(bench.install, **{k: names.get(v, v) for k, v in extra.items()})
    assert done.returncode == 1 and "put back" in done.stderr, done.stderr
    assert "is in force" not in done.stdout
    bench.nothing_changed()


# Decision 67: recovery goes by what the policy holds, and removes the kept copy only when both hold the same.

@macos
@pytest.mark.parametrize("step,left", [
    ("mv discharge-policy.json", []),
    ("sh discharge-policy.json.pre-guard", ["kept"]),
    ("mkdir ClaudeCode", ["dest"]),
    ("mkdir discharge-guard", ["dest", "guard"])],
    ids=["the-rename", "the-kept-copy", "the-install-folder", "the-guard-folder"])
def test_an_interrupt_just_after_a_step_leaves_the_old_policy_in_place(bench, step, left):
    """The class: a record that an interrupt leaves behind the facts. Ctrl-C comes just after each
    step that recovery has to know of, before the script can note it. The old policy is in place
    every time, and after the rename nothing is left. The kept copy or an empty folder that this
    run made can stay; the messages then say where."""
    done = bench.run_then(bench.install, step, INTERRUPT)
    assert done.returncode != 0 and "put back" in done.stderr, done.stderr
    assert bench.policy.read_bytes() == bench.original and bench.left() == left, bench.left()
    assert all(str(getattr(bench, name)) in done.stderr for name in left if name != "guard"), done.stderr
    assert "kept" not in left or bench.kept.read_bytes() == bench.original
    assert not any(p.is_file() for p in bench.dest.rglob("*"))


@macos
@pytest.mark.parametrize("step,then", [
    ("sh discharge-policy.json.pre-guard", ""),
    ("chmod discharge-policy.json.guard-new", INTERRUPT),
    ("mv discharge-policy.json", "")],
    ids=["before-the-rename", "before-the-rename-then-an-interrupt", "after-the-rename"])
def test_a_policy_something_else_puts_in_place_is_left_and_the_kept_copy_stays(bench, step, then):
    """Something else renames its own policy into place after the kept copy is made. That policy is
    left as it is. The kept copy is then the only copy of the old one: it stays, and is named."""
    theirs = bench.folder / "theirs.json"
    theirs.write_text("theirs")
    done = bench.run_then(bench.install, step,
                          f"/bin/mv {shlex.quote(str(theirs))} {shlex.quote(str(bench.policy))}\n{then}")
    assert done.returncode != 0 and "this run has not changed it" in done.stderr, done.stderr
    assert bench.policy.read_text() == "theirs"
    assert bench.left() == ["kept"] and bench.kept.read_bytes() == bench.original
    assert f"the old policy is at {bench.kept}" in done.stderr, done.stderr


@macos
def test_the_new_policy_saved_again_by_something_else_still_goes(bench):
    """By then it is another file, so only what it holds says that this run's rename happened."""
    again, policy = (shlex.quote(str(p)) for p in (bench.folder / "again.json", bench.policy))
    done = bench.run_then(bench.install, "mv discharge-policy.json",
                          f"/bin/cp -p {policy} {again} && /bin/mv {again} {policy}\n{INTERRUPT}")
    assert done.returncode != 0 and "put back" in done.stderr, done.stderr
    bench.nothing_changed()


@macos
@pytest.mark.parametrize("once_there", ["kept", "dest"], ids=["before-the-rename", "after-the-rename"])
def test_the_kept_copy_stays_when_no_sha256_can_be_read(bench, once_there):
    """Two sha256s that could not be read are not the same sha256, and do not show that something
    else changed the policy."""
    done = bench.run(bench.install, FAIL_SHA_ONCE_THERE=str(getattr(bench, once_there)))
    assert done.returncode == 1 and str(bench.kept) in done.stderr, done.stderr
    assert "something else" not in done.stderr and "put back (sha256" not in done.stderr, done.stderr
    assert bench.left() == ["kept"] and bench.kept.read_bytes() == bench.original


@macos
@pytest.mark.parametrize("what", ["the-copy-fails", "the-kept-copy-has-changed"])
def test_the_policy_and_the_kept_copy_stay_when_the_old_policy_cannot_go_back(bench, what):
    """A full disk, say; or something else changed the kept copy, so it no longer holds the old
    policy and must not take the policy's place. The reviewed new policy stays."""
    cp, kept = (shlex.quote(str(p)) for p in (bench.bin / "cp", bench.kept))
    then, extra = {"the-copy-fails": (f"printf '#!/bin/sh\\nexit 1\\n' > {cp}\n",
                                      {"FAIL_INSTALL_ON": "managed-settings.json"}),
                   "the-kept-copy-has-changed": (f"echo >> {kept}\n", {})}[what]
    done = bench.run_then(bench.install, "mkdir ClaudeCode", then, **extra)
    assert done.returncode == 1 and str(bench.kept) in done.stderr, done.stderr
    assert "put back (sha256" not in done.stderr and sha256(bench.policy) == bench.new_sha
    assert "something else changed the policy" not in done.stderr, done.stderr
    assert "nothing it installed is left" not in done.stderr, "the new policy is"
    assert bench.left() == ["kept"]
    assert bench.kept.read_bytes() == bench.original + (b"" if what == "the-copy-fails" else b"\n")


@macos
@pytest.mark.parametrize("policy_holds", ["old", "new"])
def test_a_kept_copy_that_this_run_did_not_make_is_neither_removed_nor_used(bench, policy_holds):
    """Something else copies the policy to the kept path after the checks, and in one row writes the
    new policy too. Holding the right thing does not make either of them this run's."""
    policy, kept, new = (shlex.quote(str(p)) for p in (bench.policy, bench.kept, bench.new))
    script = bench.tmp / "after-checks.sh"
    script.write_text(f"/bin/cp -p {policy} {kept}\n" + (f"/bin/cp {new} {policy}\n" if policy_holds == "new" else ""))
    done = bench.run(bench.install, AFTER_CHECKS=str(script))
    assert done.returncode == 1 and "a step failed" in done.stderr, done.stderr
    assert sha256(bench.policy) == (bench.old_sha if policy_holds == "old" else bench.new_sha)
    assert bench.left() == ["kept"] and bench.kept.read_bytes() == bench.original


# Re-check 2, finding 1: the kept copy is its own file, so writing into the policy never reaches it.

@macos
def test_a_program_that_has_the_policy_open_cannot_change_the_kept_copy(bench):
    """It opened the policy before the run, and writes after the rename."""
    with open(bench.policy, "r+b", buffering=0) as handle:
        done = bench.run(bench.install)
        assert done.returncode == 0, done.stderr
        handle.write(b"theirs")
    bench.installed()
    assert bench.kept.read_bytes() == bench.original


@macos
def test_a_policy_written_over_in_place_leaves_the_kept_copy_whole(bench):
    """The same, before the rename: install.sh stops, and the kept copy is the old policy still."""
    done = bench.run_then(bench.install, "chmod discharge-policy.json.guard-new",
                          f"printf theirs > {shlex.quote(str(bench.policy))}\n")
    assert done.returncode == 1 and "this run has not changed it" in done.stderr, done.stderr
    assert bench.policy.read_text() == "theirs"
    assert bench.left() == ["kept"] and bench.kept.read_bytes() == bench.original


@macos
def test_the_kept_copy_has_the_policys_mode_and_uninstall_brings_it_back(bench):
    bench.policy.chmod(0o644)
    assert bench.run(bench.install).returncode == 0
    assert [stat.S_IMODE(p.stat().st_mode) for p in (bench.policy, bench.kept)] == [0o644, 0o644]
    assert bench.run(bench.uninstall).returncode == 0
    bench.nothing_changed()
    assert stat.S_IMODE(bench.policy.stat().st_mode) == 0o644


@macos
def test_a_kept_copy_that_stops_part_way_stays_and_is_named(bench):
    """Accepted by decision 70. The policy has not been touched by then."""
    done = bench.run(bench.install, FAIL_CAT="1")
    assert done.returncode == 1 and "cat: failed on purpose" in done.stderr, done.stderr
    assert f"{bench.kept} is still there, and is not known to be the old policy" in done.stderr, done.stderr
    assert bench.policy.read_bytes() == bench.original and bench.left() == ["kept"]
    assert bench.kept.read_bytes() == bench.original[:10]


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
@pytest.mark.parametrize("extra,left", [
    ({"FAIL_RMDIR_ON": "discharge-guard"}, ["discharge-guard", ""]),
    ({"FAIL_RMDIR_ON": "ClaudeCode"}, [""]),
    ({"FAIL_RMDIR_ON": "ClaudeCode", "FAIL_LS_ON": "ClaudeCode"}, [""])],
    ids=["the-guard-folder", "the-install-folder", "one-it-cannot-list"])
def test_uninstall_reports_an_empty_folder_it_could_not_remove(installed, extra, left):
    """Re-check 1, finding 11, and decision 64: by then uninstall.sh has removed
    itself, so the error says what holds now and gives the command for the rest.
    The test runs that command's own words, and install.sh works again after it."""
    done = installed.run(installed.uninstall, **extra)
    assert done.returncode == 1 and "removed. The policy" not in done.stdout, done.stdout
    err = done.stderr
    assert "the guard is off" in err and f"back to sha256 {installed.old_sha} (checked)" in err, err
    assert installed.policy.read_bytes() == installed.original and not os.path.lexists(installed.kept)
    [command] = re.findall(r"sudo rmdir .*", err)
    folders = shlex.split(command)[2:]
    assert folders == [str(installed.dest / name) if name else str(installed.dest) for name in left]
    for folder in folders:
        os.rmdir(folder)
    installed.nothing_changed()
    assert installed.run(installed.install).returncode == 0


@macos
@pytest.mark.parametrize("where", ["discharge-guard", ""], ids=["the-guard-folder", "the-install-folder"])
def test_uninstall_leaves_a_folder_that_holds_another_file(installed, where):
    other = installed.dest / where / "other.txt"
    other.write_text("theirs")
    done = installed.run(installed.uninstall)
    assert done.returncode == 0, done.stderr
    assert f"left {other.parent} in place: it holds other files" in done.stdout
    assert "removed. The policy" in done.stdout and other.read_text() == "theirs"
    assert [p for p in installed.dest.rglob("*") if p.is_file()] == [other]
    assert installed.policy.read_bytes() == installed.original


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


@macos
@pytest.mark.parametrize("step,policy_holds,left", [
    ("cp discharge-policy.json.guard-new", "new", ["kept", "new", "dest", "guard"]),
    ("mv discharge-policy.json", "old", ["kept", "dest", "guard"]),
    ("rm discharge-policy.json.pre-guard", "old", ["dest", "guard"]),
    ("rm uninstall.sh", "old", ["dest", "guard"])],
    ids=["the-copy", "the-rename", "the-kept-copy", "the-files"])
def test_an_interrupted_uninstall_never_loses_the_old_policy(installed, step, policy_holds, left):
    """Decision 67: uninstall.sh keeps no record and has no recovery. Wherever Ctrl-C ends it, the old
    policy is in place or still at the kept copy's path, and the next run stops at a check."""
    done = installed.run_then(installed.uninstall, step, INTERRUPT)
    assert done.returncode != 0 and installed.left() == left, (installed.left(), done.stderr)
    assert sha256(installed.policy) == (installed.old_sha if policy_holds == "old" else installed.new_sha)
    assert all(getattr(installed, name).read_bytes() == installed.original for name in left[:-2])
    files = sorted(p.name for p in installed.dest.rglob("*") if p.is_file())
    assert files == ([] if step == "rm uninstall.sh" else
                     ["bash_guard.py", "delete.py", "managed-settings.json", "uninstall.sh"])
    again = installed.run(installed.uninstall)
    assert again.returncode == 1 and "stopped before changing anything" in again.stderr, again.stderr


# Re-check 2, finding 6: the hook is never there without the script it runs. A hook with no script
# refuses every Bash and Monitor call in every Claude Code session on the Mac.

# What undoes an install, in install.sh's recovery and in uninstall.sh alike, step by step.
UNDO = ["cp discharge-policy.json.guard-new", "mv discharge-policy.json", "rm discharge-policy.json.pre-guard",
        "rm managed-settings.json", "rm bash_guard.py", "rm delete.py", "rm uninstall.sh",
        "rmdir discharge-guard", "rmdir ClaudeCode"]


@macos
@pytest.mark.parametrize("step", [*UNDO, None])
@pytest.mark.parametrize("script", ["recovery", "uninstall"])
def test_the_hook_is_never_there_without_its_script(bench, script, step):
    """SIGKILL after each step: of recovery, with everything installed by then, and of uninstall.sh.
    Each time the hook has its script, and the old policy is in place or at the kept copy's path.
    The run that nothing kills shows that UNDO is the whole list."""
    log, last = bench.tmp / "steps", "install managed-settings.json"
    if script == "uninstall":
        assert bench.run(bench.install).returncode == 0
        done = bench.run(bench.uninstall, STEPS=str(log), KILL_AFTER=step or "")
    else:
        done = bench.run(bench.install, STEPS=str(log), KILL_AFTER=step or "", KILL_FROM=last,
                         CHANGE_INSTALLED="uninstall.sh")
    steps = log.read_text().splitlines()
    steps = steps[steps.index(last) + 1:] if script == "recovery" else steps
    hook = (bench.dest / "managed-settings.json").exists()
    assert not hook or (bench.guard / "bash_guard.py").exists(), f"a hook with no script, after {steps}"
    assert any(p.exists() and p.read_bytes() == bench.original for p in (bench.policy, bench.kept)), steps
    if step:
        assert done.returncode == -signal.SIGKILL and steps == UNDO[:UNDO.index(step) + 1], done.stderr
    else:
        assert done.returncode == (1 if script == "recovery" else 0) and steps == UNDO, done.stderr
        bench.nothing_changed()


# What decision 70 states and does not fix: the README says each of these.

@macos
def test_an_interrupt_during_the_checks_can_leave_the_temp_file_and_the_next_run_stops(bench):
    done = bench.run_then(bench.install, "sh discharge-policy.json.guard-new", INTERRUPT)
    assert done.returncode != 0 and bench.left() == ["new"], done.stderr
    assert bench.policy.read_bytes() == bench.original
    again = bench.run(bench.install)
    assert again.returncode == 1 and f"{bench.new} already exists" in again.stderr, again.stderr


@macos
@pytest.mark.parametrize("script,when,policy_holds,left", [
    ("install", "look", "new", ["kept", "dest", "guard"]),
    ("recovery", "cp", "old", []),
    ("uninstall", "cp", "old", []),
    ("uninstall", "look", "theirs", [])],
    ids=["after-the-last-look", "during-recovery", "after-uninstalls-checks", "once-the-old-one-is-back"])
def test_the_setup_scripts_trust_that_nothing_else_writes_the_policy(bench, script, when, policy_holds, left):
    """Re-check 2, findings 2 and 5. Another program renames its policy into place while a script runs.
    In the first three rows it is overwritten. In the last one it stays, and no copy of the old policy
    is left."""
    if script == "uninstall":
        assert bench.run(bench.install).returncode == 0
    theirs, lines = bench.folder / "theirs.json", bench.tmp / "theirs.sh"
    theirs.write_text("theirs")
    put = f"/bin/mv {shlex.quote(str(theirs))} {shlex.quote(str(bench.policy))}\n"
    lines.write_text(put)
    run = bench.uninstall if script == "uninstall" else bench.install
    extra = {"CHANGE_INSTALLED": "uninstall.sh"} if script == "recovery" else {}
    done = (bench.run(run, AFTER_LOOK=str(lines)) if when == "look" else
            bench.run_then(run, "cp discharge-policy.json.guard-new", put, **extra))
    assert done.returncode == (1 if script == "recovery" else 0) and not theirs.exists(), done.stderr
    holds = {"old": bench.old_sha, "new": bench.new_sha, "theirs": hashlib.sha256(b"theirs").hexdigest()}
    assert sha256(bench.policy) == holds[policy_holds] and bench.left() == left, bench.left()


@macos
def test_recovery_keeps_the_scripts_when_the_hook_cannot_be_removed(bench):
    done = bench.run(bench.install, CHANGE_INSTALLED="uninstall.sh", FAIL_RM_ON="managed-settings.json")
    hook = bench.dest / "managed-settings.json"
    assert done.returncode == 1 and f"the hook, {hook}, could not be removed" in done.stderr, done.stderr
    assert hook.exists() and sorted(os.listdir(bench.guard)) == ["bash_guard.py", "delete.py", "uninstall.sh"]
    assert bench.policy.read_bytes() == bench.original and bench.left() == ["dest", "guard"]


@macos
def test_uninstall_keeps_the_scripts_when_the_hook_cannot_be_removed(installed):
    done = installed.run(installed.uninstall, FAIL_RM_ON="managed-settings.json")
    hook = installed.dest / "managed-settings.json"
    assert done.returncode == 1 and f"the hook, {hook}, could not be removed" in done.stderr, done.stderr
    assert "the guard is still in force" in done.stderr and "removed. The policy" not in done.stdout
    assert hook.exists() and sorted(os.listdir(installed.guard)) == ["bash_guard.py", "delete.py", "uninstall.sh"]
    assert installed.policy.read_bytes() == installed.original and installed.left() == ["dest", "guard"]
