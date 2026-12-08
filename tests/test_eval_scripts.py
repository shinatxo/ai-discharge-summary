"""infra/eval/*.sh - the operator's guarded scripts (WS7 slice 3; docs/WS7-RUNBOOK.md).

THE RULE these tests hold: no image is pushed unless check 5 has passed on that same
image, identified by its image ID, after its last build. And: the schedules' state
is changed by schedules.sh only.

NO TEST HERE CAN REACH A REAL docker OR A REAL aws. This machine and CI both have
them, and this machine has real credentials. So every script is run:

- from a copy in the test's own folder, never from the repository;
- with an environment built from nothing, not copied: no AWS_* variable but
  AWS_CONFIG_FILE and AWS_SHARED_CREDENTIALS_FILE, which point at two empty files;
- with DOCKER_HOST naming a socket that does not exist;
- with PATH starting at a folder of stubs named `docker`, `aws` and `git`.

The scripts call docker and aws by name only (a test reads them for a path to
either), so the stub is what runs. A stub answers only the calls a test planned: any
other call is recorded, answered with status 97, and FAILS THE TEST.

`git` is the real git behind a wrapper. The wrapper lets one thing differ: a clone of
the GitHub URL is given the test's own scratch repository instead, fetched as a
remote is (`--no-local`: only what the branch reaches), and a clone of anything else
is a failed test. Every repository, commit, account and digest here
is invented.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "infra" / "eval"
GUIDE = ROOT / "docs" / "WS7-ENTRYPOINT.md"
GITHUB = "https://github.com/shinatxo/ai-discharge-summary.git"
BRANCH = "feat/agentic-pipeline"
ACCOUNT = "000000000000"                         # invented
REGION = "eu-west-2"
IMAGE = "sha256:" + "ab" * 32                    # an invented image ID
OTHER_IMAGE = "sha256:" + "cd" * 32
URI = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/discharge-eval"
TOPIC = f"arn:aws:sns:{REGION}:{ACCOUNT}:discharge-eval-alerts"
RUN_LIMIT_S = 120
REAL_GIT = shutil.which("git")
ANY, REST = "*", "..."

STUB = '''#!{python}
import json, os, signal, sys, time
tool, args = os.path.basename(sys.argv[0]), sys.argv[1:]
# "at": when this stand-in was called, on the machine's clock. tests/test_eval_checks.py brackets
# the minute in which the C2 launcher read its clock with it (Codex re-check 4, finding 2).
entry = {{"tool": tool, "args": args, "at": time.time()}}
if tool == "aws":
    entry["ignores_endpoints"] = os.environ.get("AWS_IGNORE_CONFIGURED_ENDPOINT_URLS")
if tool == "git":
    entry["environment"] = sorted(os.environ)
def note():
    with open({log!r}, "a") as log:
        log.write(json.dumps(entry) + "\\n")
if tool == "git":
    if "clone" in args:
        if args[-2] != {github!r}:
            entry["unexpected"] = True
            note()
            sys.exit(97)
        note()
        # The scratch remote in GitHub's place, fetched as a remote is: only what the
        # branch reaches, never a copy of every object in the folder.
        args[-2] = {remote!r}
        args.insert(args.index("clone") + 1, "--no-local")
        os.execv({git!r}, [{git!r}] + args)
    note()
    os.execv({git!r}, [{git!r}] + args)
with open({plan!r}) as plan:
    rules = json.load(plan)
def fits(rule):
    want = list(rule["args"])
    if rule["tool"] != tool:
        return False
    if want and want[-1] == "...":
        want = want[:-1]
        if len(args) < len(want):
            return False
    elif len(args) != len(want):
        return False
    return all(w == "*" or w == a for w, a in zip(want, args))
rule = next((r for r in rules if fits(r)), None)
if rule is None:
    entry["unexpected"] = True
    note()
    sys.stderr.write("stub: unplanned call: %s %s\\n" % (tool, " ".join(args)))
    sys.exit(97)
entry["rule"] = rule["name"]
if "seq" in rule:
    # One answer per call of this rule, in order; the last one repeats.
    before = 0
    if os.path.exists({log!r}):
        with open({log!r}) as earlier:
            before = sum(json.loads(line).get("rule") == rule["name"] for line in earlier)
    rule = dict(rule, **rule["seq"][min(before, len(rule["seq"]) - 1)])
does = str(rule.get("do", "")).split("+")       # one thing, or several: "input+sigkill"
if "input" in does:
    given = [a for a in args if a.startswith("file://")]
    with open(given[0][len("file://"):]) as body:
        entry["input"] = json.load(body)
if "context" in does:
    root = args[-1]
    entry["context"] = sorted(os.path.relpath(os.path.join(d, f), root)
                              for d, _dirs, files in os.walk(root) for f in files)
if "stdin" in does:
    entry["stdin"] = sys.stdin.read()
note()
for name, number in (("sigterm", signal.SIGTERM), ("sigint", signal.SIGINT), ("sigkill", signal.SIGKILL)):
    if name in does:
        os.kill(os.getppid(), number)
sys.stdout.write(rule.get("out", ""))
sys.stderr.write(rule.get("err", ""))
sys.exit(rule.get("status", 0))
'''


def rule(name: str, tool: str, args: list, out: str = "", status: int = 0, **more) -> dict:
    return {"name": name, "tool": tool, "args": list(args),
            "out": out + ("\n" if out and not out.endswith("\n") else ""), "status": status, **more}


class Bench:
    """One test's world: the scripts' copy, the stubs, the environment and the log."""

    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        self.repo = tmp_path / "copy"
        (self.repo / "infra" / "eval").mkdir(parents=True)
        for script in SCRIPTS.glob("*.sh"):
            shutil.copy2(script, self.repo / "infra" / "eval" / script.name)
        shutil.copy2(ROOT / "infra" / "eval-template.yaml", self.repo / "infra" / "eval-template.yaml")
        self.bin = tmp_path / "stubs"
        self.bin.mkdir()
        self.log, self.plan = tmp_path / "calls.jsonl", tmp_path / "plan.json"
        self.remote = tmp_path / "remote.git"
        # The stubs are told where their log, plan and remote are when they are written,
        # not through the environment: the script runs git with an environment of its own.
        for name in ("docker", "aws", "git"):
            stub = self.bin / name
            stub.write_text(STUB.format(python=sys.executable, github=GITHUB, git=REAL_GIT,
                                        log=str(self.log), plan=str(self.plan),
                                        remote=str(self.remote)))
            stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.work = tmp_path / "tmp"
        self.work.mkdir()
        home = tmp_path / "home"
        home.mkdir()
        self.empty = [tmp_path / "aws-config", tmp_path / "aws-credentials"]
        for path in self.empty:
            path.write_bytes(b"")
        self.socket = tmp_path / "no-such-docker.sock"
        # Built from nothing: nothing of the developer's or the runner's own environment.
        self.env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(self.work),
                    "LC_ALL": "C", "AWS_CONFIG_FILE": str(self.empty[0]),
                    "AWS_SHARED_CREDENTIALS_FILE": str(self.empty[1]),
                    "DOCKER_HOST": f"unix://{self.socket}"}

    def environment(self, env: dict | None = None) -> dict:
        """The bench's environment with `env` laid over it. A name given as None is
        REMOVED: that is how a test runs a script with no LC_ALL at all."""
        merged = {**self.env, **(env or {})}
        return {name: value for name, value in merged.items() if value is not None}

    def run(self, script: str, argv: list, rules: list, stdin: str = "", env: dict | None = None,
            allow_unplanned: bool = False, trace: bool = False):
        self.plan.write_text(json.dumps(rules))
        if self.log.exists():
            self.log.unlink()
        shell = ["/bin/bash", "-x"] if trace else ["/bin/bash"]
        done = subprocess.run([*shell, str(self.repo / "infra" / "eval" / script), *argv],
                              input=stdin, capture_output=True, text=True, timeout=RUN_LIMIT_S,
                              env=self.environment(env), cwd=str(self.tmp))
        self.calls = [json.loads(line) for line in self.log.read_text().splitlines()] \
            if self.log.exists() else []
        if not allow_unplanned:
            unplanned = [c for c in self.calls if c.get("unexpected")]
            assert not unplanned, f"a stub was called with something no test planned: {unplanned}"
        return done

    def did(self, tool: str, *first: str) -> list:
        """The calls of `tool` whose arguments start with `first`."""
        return [c for c in self.calls if c["tool"] == tool and c["args"][:len(first)] == list(first)]

    def names(self) -> list:
        return [c.get("rule") for c in self.calls if c["tool"] != "git"]

    def left_behind(self) -> list:
        """The push script's work folders still in TMPDIR. Other files there are not
        the script's: on a Mac /usr/bin/git itself leaves an `xcrun_db` behind."""
        return sorted(path.name for path in self.work.glob("ws7-push.*"))


@pytest.fixture
def bench(tmp_path):
    assert REAL_GIT, "git is needed for these tests"
    return Bench(tmp_path)


# --------------------------------------------------------- a scratch remote

FILES = {"Dockerfile": "FROM scratch\n", ".dockerignore": "evals/runs\nevals/calibration\n",
         "requirements-eval.txt": "pytest==0\n", "src/app.py": "x = 1\n",
         "prompts/p.md": "invented\n", "evals/ws7_x.py": "y = 2\n",
         "evals/runs/saved.json": "{\"invented\": true}\n",
         "evals/calibration/sheet.json": "{\"invented\": true}\n",
         "tests/test_x.py": "def test_x():\n    pass\n", "docs/d.md": "doc\n", "infra/t.yaml": "t: 1\n"}
IMAGE_FILES = sorted(["Dockerfile", ".dockerignore", "requirements-eval.txt", "src/app.py",
                      "prompts/p.md", "evals/ws7_x.py", "tests/test_x.py"])
GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin",
           "GIT_AUTHOR_NAME": "Invented", "GIT_AUTHOR_EMAIL": "invented@example.invalid",
           "GIT_COMMITTER_NAME": "Invented", "GIT_COMMITTER_EMAIL": "invented@example.invalid"}


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run([REAL_GIT, *args], cwd=str(cwd), env=GIT_ENV, capture_output=True, text=True)
    assert done.returncode == 0, (args, done.stderr)
    return done.stdout.strip()


def make_remote(bench: Bench, change=None) -> dict:
    """A scratch repository with the image's paths and the protected folders, tracked,
    and a history shaped like this repository's: a task branch of two commits, merged
    into the base branch with a merge commit. Returns:

    - `old` and `tip`: the base branch's first-parent chain. `tip` is the merge commit.
    - `merged_first` and `merged_head`: the task branch's own commits. Both are
      ancestors of the base branch, and neither is on its first-parent chain.
    - `side`: a commit on a branch that was never merged.
    - `tree`: the tip's tree (40 hex that is not a commit)."""
    work = bench.tmp / "remote-work"
    work.mkdir()
    git(work, "init", "--quiet", "--initial-branch", BRANCH)
    for name, body in FILES.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(body)
    git(work, "add", "--all")
    git(work, "commit", "--quiet", "-m", "first")
    old = git(work, "rev-parse", "HEAD")
    git(work, "checkout", "--quiet", "-b", "task/merged")
    (work / "prompts" / "p.md").write_text("invented, a first try that review faulted\n")
    git(work, "commit", "--quiet", "-am", "a head that review found faults in")
    merged_first = git(work, "rev-parse", "HEAD")
    (work / "prompts" / "p.md").write_text("invented\n")
    (work / "src" / "app.py").write_text("x = 2\n")
    if change:
        change(work)
    git(work, "add", "--all")
    git(work, "commit", "--quiet", "-m", "second")
    merged_head = git(work, "rev-parse", "HEAD")
    git(work, "checkout", "--quiet", BRANCH)
    git(work, "merge", "--quiet", "--no-ff", "-m", "Merge pull request (invented)", "task/merged")
    tip = git(work, "rev-parse", "HEAD")
    assert git(work, "rev-list", "--parents", "-n", "1", tip).split() == [tip, old, merged_head]
    git(work, "checkout", "--quiet", "-b", "task/unmerged")
    (work / "src" / "app.py").write_text("x = 3\n")
    git(work, "commit", "--quiet", "-am", "unreviewed")
    side = git(work, "rev-parse", "HEAD")
    git(work, "clone", "--quiet", "--bare", str(work), str(bench.remote))
    return {"old": old, "tip": tip, "merged_first": merged_first, "merged_head": merged_head,
            "side": side, "tree": git(work, "rev-parse", f"{tip}^{{tree}}")}


# ------------------------------------------------------------ the push plan

def push_rules(commit: str, **change) -> list:
    """Every call a push that succeeds makes, by name. `change` replaces a rule's
    answer: `name={"out": ..., "status": ...}`."""
    tag = f"{commit}-{IMAGE[7:19]}"
    local = f"discharge-eval:push-{commit[:12]}"
    run = ["run", "--rm", "--network", "none"]
    env_lines = "PATH=/usr/local/bin\nPYTHONDONTWRITEBYTECODE=1\nWS7_GIT_COMMIT=" + commit
    rules = [
        rule("sts_account", "aws", ["sts", "get-caller-identity", "--region", REGION, "--query",
                                    "Account", "--output", "text"], ACCOUNT),
        rule("sts_arn", "aws", ["sts", "get-caller-identity", "--region", REGION, "--query", "Arn",
                                "--output", "text"], f"arn:aws:iam::{ACCOUNT}:user/invented"),
        rule("build", "docker", ["build", "--platform", "linux/arm64", "--build-arg",
                                 f"WS7_GIT_COMMIT={commit}", "-t", local, ANY], do="context"),
        rule("inspect_local", "docker", ["image", "inspect", "--format", "{{.Id}}", local], IMAGE),
        rule("tests", "docker", run + [IMAGE], "....\n4 passed in 0.10s"),
        rule("printenv", "docker", run + [IMAGE, "printenv", "WS7_GIT_COMMIT"], commit),
        rule("usage", "docker", run + [IMAGE, "python", "evals/ws7_entry.py"], status=2),
        rule("identity", "docker", run + ["-e", "WS7_IMAGE_DIGEST=sha256:" + "0" * 64, IMAGE,
                                          "python", "-c", ANY], commit),
        rule("arch", "docker", ["image", "inspect", "--format",
                                "{{.Architecture}} {{.Os}} {{.Config.User}}", IMAGE], "arm64 linux app"),
        rule("env", "docker", ["image", "inspect", "--format",
                               "{{range .Config.Env}}{{println .}}{{end}}", IMAGE], env_lines),
        rule("check5_id", "docker", ["image", "inspect", "--format", "{{.Id}}", IMAGE], IMAGE),
        rule("check5", "docker", run + [IMAGE, "sh", "-c", ANY, "check5", "/app"], "absent docs"),
        rule("repository", "aws", ["ecr", "describe-repositories", "--region", REGION, "--registry-id",
                                   ACCOUNT, "--repository-names", "discharge-eval", "--query",
                                   "repositories[0].repositoryUri", "--output", "text"], URI),
        rule("password", "aws", ["ecr", "get-login-password", "--region", REGION], "invented-password"),
        rule("login", "docker", ["login", "--username", "AWS", "--password-stdin", URI.split("/")[0]],
             do="stdin"),
        rule("tag", "docker", ["tag", IMAGE, f"{URI}:{tag}"]),
        rule("inspect_tag", "docker", ["image", "inspect", "--format", "{{.Id}}", f"{URI}:{tag}"], IMAGE),
        rule("push", "docker", ["push", f"{URI}:{tag}"]),
        rule("pushed", "aws", ["ecr", "describe-images", "--region", REGION, "--registry-id", ACCOUNT,
                               "--repository-name", "discharge-eval", "--image-ids", f"imageTag={tag}",
                               "--query", "imageDetails[0].imageDigest", "--output", "text"], IMAGE),
    ]
    assert set(change) <= {r["name"] for r in rules}, change
    for r in rules:
        r.update(change.get(r["name"], {}))
    return rules


PUSH_STEPS = ("repository", "password", "login", "tag", "inspect_tag", "push", "pushed")


def nothing_reached_the_registry(bench: Bench) -> None:
    assert not bench.did("docker", "push") and not bench.did("docker", "tag")
    assert not bench.did("docker", "login") and not bench.did("aws", "ecr")


def test_the_scripts_run_against_the_stubs_and_nothing_else(bench):
    """The control for this whole file. In the environment every script is given, `docker`,
    `aws` and `git` are the stubs; no AWS_* variable is set but the two that point at
    empty files; and DOCKER_HOST names a socket that is not there."""
    done = subprocess.run(["/bin/bash", "-c", "command -v docker; command -v aws; command -v git"],
                          env=bench.env, capture_output=True, text=True)
    assert done.stdout.split() == [str(bench.bin / name) for name in ("docker", "aws", "git")]
    aws_names = sorted(name for name in bench.env if name.startswith("AWS_"))
    assert aws_names == ["AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE"]
    assert all(path.read_bytes() == b"" for path in bench.empty)
    assert bench.env["DOCKER_HOST"] == f"unix://{bench.socket}" and not bench.socket.exists()
    assert not any(name.startswith(("DOCKER_CONFIG", "GIT_", "WS7_")) for name in bench.env)
    # A call nobody planned is answered 97 and recorded as unexpected.
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", "0" * 40], [],
                     allow_unplanned=True)
    assert done.returncode == 1 and [c for c in bench.calls if c.get("unexpected")]
    with pytest.raises(AssertionError, match="no test planned"):
        bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", "0" * 40], [])


def paths_to(text: str) -> list:
    """Every word that reaches docker or aws by a path, not by name."""
    words = re.split(r"[\s\"'`;|&()<>=]+", text)
    return [w for w in words if "/" in w and w.rsplit("/", 1)[1] in ("docker", "aws")]


def test_the_scripts_call_docker_and_aws_by_name_only():
    assert paths_to("x=$(/usr/local/bin/docker ps); /opt/homebrew/bin/aws s3 ls; ./aws") == \
        ["/usr/local/bin/docker", "/opt/homebrew/bin/aws", "./aws"]                # the control
    scripts = sorted(SCRIPTS.glob("*.sh"))
    assert [s.name for s in scripts] == ["check5.sh", "deploy.sh", "guard.sh", "locale.sh",
                                         "push-image.sh", "schedules.sh", "setup-check-c2.sh",
                                         "setup-check.sh"]
    for script in scripts:
        text = script.read_text()
        assert paths_to(text) == [], script.name
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        # The one PATH the scripts write is git's, and it is the caller's own, unchanged.
        assert code.count("PATH=") == code.count('PATH="$PATH"') == (1 if script.name == "push-image.sh" else 0)
        code = code.replace('PATH="$PATH"', "")
        for way_round in ("command -v", "which docker", "which aws", "type -p", "env docker",
                          "env aws", "exec -a", "PATH="):
            assert way_round not in code, (script.name, way_round)


def test_check5_in_the_script_is_part_6s_check_5_byte_for_byte():
    """One check 5: the control in the push script is the text the guide documents."""
    guide = GUIDE.read_text(encoding="utf-8")
    start = guide.index("CHECK5_SCRIPT='\n")
    documented = guide[start:guide.index('check5 $IMG; echo "check 5 status $?"', start)].rstrip("\n")
    script = (SCRIPTS / "check5.sh").read_text(encoding="utf-8")
    ours = script[script.index("# --- begin part 6 check 5 ---\n") + len("# --- begin part 6 check 5 ---\n"):
                  script.index("\n# --- end part 6 check 5 ---")]
    assert ours == documented and "check5() {" in ours and "[Rr][Uu][Nn][Ss]" in ours
    assert script.count("docker ") == ours.count("docker ")           # nothing else here calls docker


# ================================================================ the push ==

def test_a_push_checks_the_image_by_its_id_and_pushes_that_id(bench):
    c = make_remote(bench)["tip"]
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c))
    assert done.returncode == 0, done.stderr
    names = bench.names()
    # The guard first; the build; every check; check 5 last of the checks; then the push.
    assert names == ["sts_account", "sts_arn", "build", "inspect_local", "tests", "printenv", "usage",
                     "identity", "arch", "env", "check5_id", "check5", *PUSH_STEPS]
    assert done.stdout.splitlines()[-4:] == [f"PUSHED {URI}@{IMAGE}", f"commit {c}",
                                             f"tag    {c}-{IMAGE[7:19]}",
                                             f"digest {IMAGE}   (the ImageDigest for infra/eval/deploy.sh)"]
    # What the builder was given: the commit's image files and nothing else.
    built = bench.did("docker", "build")[0]
    assert built["context"] == IMAGE_FILES
    assert built["args"][-1].startswith(str(bench.work))               # the export, never the checkout
    assert bench.did("docker", "login")[0]["stdin"] == "invented-password\n"
    assert bench.left_behind() == []                            # the temporary folder is gone


def test_the_commit_comes_from_github_with_this_machines_git_configuration_left_out(bench):
    """Two ways this machine could send the clone somewhere else, each tried alone: a
    global git configuration, and configuration passed in the environment. Each one
    rewrites the clone's source to a folder that does not exist. With the script's
    isolation neither is read, and the clone is the scratch remote's."""
    c = make_remote(bench)["tip"]
    elsewhere = f"[url \"{bench.tmp}/nowhere/\"]\n\tinsteadOf = {bench.remote}\n"
    (Path(bench.env["HOME"]) / ".gitconfig").write_text(elsewhere + "[core]\n\tautocrlf = true\n")
    by_environment = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.{bench.tmp}/nowhere/.insteadOf",
                      "GIT_CONFIG_VALUE_0": str(bench.remote)}
    # The control: real git, without the script's isolation, does follow each of them.
    for env in ({"HOME": bench.env["HOME"]}, by_environment):
        moved = subprocess.run([REAL_GIT, "ls-remote", str(bench.remote)], capture_output=True, text=True,
                               env={"PATH": "/usr/bin:/bin", "HOME": str(bench.tmp / "nohome"),
                                    "GIT_CONFIG_NOSYSTEM": "1", **env})
        assert moved.returncode != 0 and "nowhere" in moved.stderr, moved.stderr
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c),
                     env={"GIT_DIR": str(ROOT / ".git"), "GIT_WORK_TREE": str(ROOT), **by_environment})
    assert done.returncode == 0, done.stderr
    gits = bench.did("git")
    clone = gits[0]["args"]
    assert clone == ["clone", "--quiet", "--bare", "--single-branch", "--branch", BRANCH,
                     GITHUB, clone[-1]]                                # what the script asked git for
    assert clone[-1].startswith(str(bench.work))
    # Every later git call names the clone; none can read the local checkout.
    assert len(gits) > 5 and all(g["args"][0] == f"--git-dir={clone[-1]}" for g in gits[1:])
    script = (SCRIPTS / "push-image.sh").read_text()
    assert f"REMOTE={GITHUB}\n" in script and f"BRANCH={BRANCH}\n" in script
    assert "GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1" in script
    assert bench.did("docker", "build")[0]["context"] == IMAGE_FILES


GIT_ALLOWED = {"GIT_ATTR_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_TERMINAL_PROMPT",
               "HOME", "LC_ALL", "PATH", "TMPDIR"}
# Not inherited: macOS gives the first to every process, and the stub's own Python
# sets the second when it starts in the C locale.
ADDED_BY_THE_SYSTEM = {"__CF_USER_TEXT_ENCODING", "LC_CTYPE"}


def _graft(bench, made) -> dict:
    """A graft file that swaps the merge's parents, so the task branch's head is the
    merge's FIRST parent. Returns the environment that names it."""
    grafts = bench.tmp / "grafts"
    grafts.write_text(f"{made['tip']} {made['merged_head']} {made['old']}\n")
    return {"GIT_GRAFT_FILE": str(grafts)}


INHERITED = {
    "GIT_GRAFT_FILE": _graft,
    "GIT_REPLACE_REF_BASE": lambda bench, made: {"GIT_REPLACE_REF_BASE": "refs/heads/"},
    "GIT_DIR": lambda bench, made: {"GIT_DIR": str(ROOT / ".git"), "GIT_WORK_TREE": str(ROOT)},
    "GIT_OBJECT_DIRECTORY": lambda bench, made: {
        "GIT_OBJECT_DIRECTORY": str(bench.tmp / "remote-work" / ".git" / "objects"),
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(bench.tmp / "remote-work" / ".git" / "objects")},
    "GIT_NAMESPACE and others": lambda bench, made: {
        "GIT_NAMESPACE": "elsewhere", "GIT_INDEX_FILE": str(bench.tmp / "an-index"),
        "GIT_CEILING_DIRECTORIES": "/", "GIT_EXEC_PATH": str(bench.tmp / "nowhere"),
        "GIT_SSH_COMMAND": "false", "GIT_TRACE": "1", "GIT_SHALLOW_FILE": str(bench.tmp / "shallow")},
}


def test_the_control_a_graft_in_the_environment_does_put_a_side_branch_commit_on_the_chain(bench):
    """Why the next test matters. With GIT_GRAFT_FILE inherited, plain git lists the task
    branch's head on the base branch's first-parent chain. Without it, it does not."""
    made = make_remote(bench)

    def chain(env: dict) -> list:
        done = subprocess.run([REAL_GIT, f"--git-dir={bench.remote}", "rev-list", "--first-parent", BRANCH],
                              capture_output=True, text=True, env={**GIT_ENV, **env})
        assert done.returncode == 0, done.stderr
        return done.stdout.split()
    assert made["merged_head"] not in chain({})
    assert made["merged_head"] in chain(_graft(bench, made))


@pytest.mark.parametrize("inherited", list(INHERITED))
def test_nothing_inherited_from_the_environment_changes_what_git_reads(bench, inherited):
    """The author's ruling H1 (26 Nov 2026). The class: anything in the caller's
    environment that changes what git reads. Every git command runs under `env -i`
    with a fixed list of variables, so none of these reaches git: the task branch's
    head is still refused, and the merge commit is still built from the clone."""
    made = make_remote(bench)
    env = INHERITED[inherited](bench, made)
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", made["merged_head"]],
                     push_rules(made["merged_head"]), env=env)
    assert done.returncode == 1 and NOT_ON_THE_CHAIN in done.stderr, done.stderr
    assert not bench.did("docker") and bench.left_behind() == []
    # What every git call was given, by name: the allowed list and nothing else.
    gits = bench.did("git")
    assert len(gits) >= 4
    for call in gits:
        assert set(call["environment"]) - ADDED_BY_THE_SYSTEM == GIT_ALLOWED, call["environment"]

    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", made["tip"]],
                     push_rules(made["tip"]), env=env)                 # the partner
    assert done.returncode == 0, done.stderr
    assert bench.did("docker", "build")[0]["context"] == IMAGE_FILES


def test_gits_home_and_temporary_folder_are_inside_the_work_folder_and_go_with_it(bench):
    c = make_remote(bench)["tip"]
    script = (SCRIPTS / "push-image.sh").read_text()
    assert 'env -i PATH="$PATH" HOME="$WORK/home" TMPDIR="$WORK/tmp" LC_ALL=C' in script
    code = [line for line in script.splitlines()
            if not line.lstrip().startswith("#") and re.search(r"\bgit ", line)]
    assert code == ['    git "$@"']                    # the one place git is called: inside g()
    assert "unset GIT_" not in script
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c))
    assert done.returncode == 0 and bench.left_behind() == []


NOT_ON_THE_CHAIN = "is not on the first-parent chain of feat/agentic-pipeline as fetched"
NOT_IN_THE_CLONE = "is not a commit on feat/agentic-pipeline as fetched"


@pytest.mark.parametrize("which, says", [
    ("tip", None),                                   # the merge commit: the branch's head
    ("old", None),                                   # where the branch itself was before it
    # The task branch's own commits. Each is in the clone and is an ANCESTOR of the
    # branch, and is refused: it is not on the first-parent chain.
    ("merged_head", NOT_ON_THE_CHAIN),
    ("merged_first", NOT_ON_THE_CHAIN),
    # Commits that are not in the clone at all: a branch that was never merged, and a
    # SHA nothing has.
    ("side", NOT_IN_THE_CLONE),
    ("unknown", NOT_IN_THE_CLONE),
    ("tree", NOT_IN_THE_CLONE),                      # 40 hex that is not a commit
    ("short", "must be the full 40-character commit"),
    ("upper", "must be the full 40-character commit"),
    ("branch", "must be the full 40-character commit")])
def test_only_a_commit_on_the_base_branchs_first_parent_chain_is_built(bench, which, says):
    """An image is only ever of a reviewed, merged commit (the author's ruling, 26 Nov
    2026). A merge keeps every commit of the task branch in the history, and one of
    them can be a head that review found faults in. So the commit must be on the
    branch's first-parent chain in the fresh clone: the merge commit passes, and a
    commit from the merged side branch is refused, though it is an ancestor."""
    made = make_remote(bench)
    if which in ("merged_head", "merged_first"):     # the control: it IS an ancestor of the branch
        assert git(bench.remote, "merge-base", "--is-ancestor", made[which], made["tip"]) == ""
        assert made[which] not in git(bench.remote, "rev-list", "--first-parent", BRANCH).split()
    commit = {"short": made["tip"][:12], "upper": made["tip"].upper(), "branch": BRANCH,
              "unknown": "1" * 40}.get(which) or made[which]
    plan = push_rules(commit if len(commit) == 40 else made["tip"])
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", commit], plan)
    if says is None:
        assert done.returncode == 0 and bench.did("docker", "push")
        return
    assert done.returncode == 1 and says in done.stderr and "Nothing was pushed." in done.stderr
    assert not bench.did("docker") and not bench.did("aws", "ecr")
    assert bench.left_behind() == []


def test_the_chain_is_the_branchs_as_fetched_not_as_this_machine_last_knew_it(bench):
    """The branch on GitHub is one commit behind what was asked for (the merge has not
    landed there). The clone decides: the commit is refused, and the one the branch
    is at is built."""
    made = make_remote(bench)
    git(bench.remote, "update-ref", f"refs/heads/{BRANCH}", made["old"])   # the branch, one behind
    git(bench.remote, "tag", "reachable", made["tip"])
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", made["tip"]],
                     push_rules(made["tip"]))
    assert done.returncode == 1 and NOT_IN_THE_CLONE in done.stderr
    assert not bench.did("docker")
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", made["old"]],
                     push_rules(made["old"]))                              # the partner
    assert done.returncode == 0


def _a_link(work: Path) -> None:
    os.symlink("test_x.py", work / "tests" / "linked.py")


def _an_export_ignore(work: Path) -> None:
    (work / ".gitattributes").write_text("")                             # not exported: not an image path
    (work / "tests" / ".gitattributes").write_text("test_x.py export-ignore\n")


def _an_export_subst(work: Path) -> None:
    (work / "src" / ".gitattributes").write_text("app.py export-subst\n")
    (work / "src" / "app.py").write_text("x = '$Format:%H$'\n")


def _another_spelling(work: Path) -> None:
    # Taken out of the index first: on a volume that ignores case git would otherwise
    # keep the name it already has.
    git(work, "rm", "-r", "--quiet", "--cached", "evals/runs")
    shutil.rmtree(work / "evals" / "runs")
    (work / "evals" / "Runs").mkdir()
    (work / "evals" / "Runs" / "saved.json").write_text("{}\n")


def _a_name_that_is_not_ascii(work: Path) -> None:
    (work / "evals" / "runſ.py").write_text("z = 1\n")


@pytest.mark.parametrize("change, says", [
    (_a_link, "holds a link or an unusual file"),
    (_an_export_ignore, "the export's file names are not the commit's, byte for byte"),
    (_an_export_subst, "the export's bytes are not the commit's"),
    (_another_spelling, "a protected folder under another spelling"),
    (_a_name_that_is_not_ascii, "is not plain ASCII")])
def test_an_export_that_is_not_the_commits_files_byte_for_byte_is_never_built(bench, change, says):
    """The commit label must be true of every copied file. Whatever makes the export
    differ from the commit (an attribute that drops or rewrites a file, a link, a
    name the Mac's volume would fold) stops the build. The partner is the plain commit."""
    c = make_remote(bench, change)["tip"]
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c))
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert not bench.did("docker") and not bench.did("aws", "ecr")
    assert bench.left_behind() == []


def test_an_export_that_holds_a_file_the_commit_does_not_name_is_never_built(bench):
    """The other direction: every file of the commit is there and right, and there is one
    more. `tar` is wrapped for this test only, to leave an extra file behind."""
    c = make_remote(bench)["tip"]
    wrapper = wrap_tar(bench, 'echo extra > "$last/src/not_in_the_commit.py"')
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c))
    assert done.returncode == 1, done.stdout
    assert "the export's file names are not the commit's, byte for byte" in done.stderr
    assert f"the export holds {len(IMAGE_FILES) + 1} files and the commit names {len(IMAGE_FILES)}" \
        in done.stderr
    assert "> src/not_in_the_commit.py" in done.stderr                 # and the name is shown
    assert not bench.did("docker") and bench.left_behind() == []
    wrapper.unlink()
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c))
    assert done.returncode == 0                                        # the partner


def wrap_tar(bench: Bench, after: str) -> Path:
    """`tar` wrapped for one test: the real tar unpacks, then `after` runs with "$last"
    naming the export folder."""
    wrapper = bench.bin / "tar"
    wrapper.write_text(f"#!/bin/bash\n{shutil.which('tar')} \"$@\" || exit 1\n"
                       f"for last; do :; done\n{after}\n")
    wrapper.chmod(0o755)
    return wrapper


NAMES_DIFFER = "the export's file names are not the commit's, byte for byte"


def test_an_export_that_spells_a_path_another_way_is_never_built(bench):
    """The author's ruling, 26 Nov 2026 (a follow-up from Codex's review of PR #11; built
    28 Nov). The class: a volume that ignores case answers for a path under another
    spelling. Here the export holds src/APP.py where the commit names src/app.py.

    On this Mac's volume "is src/app.py there?" is answered yes, its bytes hash to the
    commit's blob and the count is right: WITHOUT the name comparison the image is
    built. On a volume that keeps case the file is simply missing, and an older STOP
    would catch it; so this test asserts the name comparison's OWN message, which
    nothing else prints, and it fails on either kind of volume if that comparison is
    removed. The comparison runs before any file is opened by name."""
    c = make_remote(bench)["tip"]
    wrapper = wrap_tar(bench, 'mv "$last/src/app.py" "$last/src/app.tmp" && mv "$last/src/app.tmp" "$last/src/APP.py"')
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c))
    assert done.returncode == 1, done.stdout
    assert NAMES_DIFFER in done.stderr and "Nothing was pushed." in done.stderr
    assert "< src/app.py" in done.stderr and "> src/APP.py" in done.stderr     # both spellings shown
    assert "is not a plain file" not in done.stderr and "bytes are not the commit's" not in done.stderr
    assert not bench.did("docker") and not bench.did("aws", "ecr") and bench.left_behind() == []
    # No file of the export was hashed: the names are settled first.
    assert not [g for g in bench.did("git") if "hash-object" in g["args"]]
    script = (SCRIPTS / "push-image.sh").read_text()
    assert script.index("cmp -s") < script.index("hash-object --no-filters")
    wrapper.unlink()
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c))
    assert done.returncode == 0, done.stderr                           # the partner
    assert [g for g in bench.did("git") if "hash-object" in g["args"]]


def test_an_export_whose_file_is_a_link_is_never_built(bench):
    """Every name is right and one of them is a link to another file of the export, so
    its bytes would hash to a blob the commit does name. It is not a plain file."""
    c = make_remote(bench)["tip"]
    wrap_tar(bench, 'rm "$last/tests/test_x.py" && ln -s ../src/app.py "$last/tests/test_x.py"')
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c))
    assert done.returncode == 1 and "a file of the export is not a plain file: tests/test_x.py" in done.stderr
    assert not bench.did("docker") and bench.left_behind() == []


# Each check that must stop the push, by the answer that fails it.
REFUSALS = {
    "the build fails": ({"build": {"status": 1}}, "the build failed"),
    "no image id": ({"inspect_local": {"status": 1}}, "the built image's ID could not be read"),
    "an empty image id": ({"inspect_local": {"out": ""}}, "the built image's ID could not be read"),
    "an id that is not a digest": ({"inspect_local": {"out": "discharge-eval:latest\n"}},
                                   "is not a sha256 digest"),
    "a short digest": ({"inspect_local": {"out": "sha256:abcd\n"}}, "is not a sha256 digest"),
    "check 3 fails": ({"tests": {"status": 1, "out": "1 failed, 3 passed in 0.1s\n"}}, "check 3"),
    "check 3 skips a test": ({"tests": {"out": "3 passed, 1 skipped in 0.1s\n"}}, "check 3"),
    "check 3 prints no summary": ({"tests": {"out": ""}}, "check 3"),
    "check 3 collects nothing": ({"tests": {"out": "no tests ran in 0.01s\n"}}, "check 3"),
    "check 4 cannot read the commit": ({"printenv": {"status": 1}}, "check 4"),
    "check 4 reads an empty commit": ({"printenv": {"out": ""}}, "check 4"),
    "check 4 reads another commit": ({"printenv": {"out": "f" * 40 + "\n"}}, "check 4"),
    "check 6 exits 0": ({"usage": {"status": 0}}, "check 6"),
    "check 6 exits 1": ({"usage": {"status": 1}}, "check 6"),
    "check 8 fails": ({"identity": {"status": 1, "out": ""}}, "check 8"),
    "check 8 names another commit": ({"identity": {"out": "f" * 40 + "\n"}}, "check 8"),
    "check 9 another architecture": ({"arch": {"out": "amd64 linux app\n"}}, "check 9"),
    "check 9 runs as root": ({"arch": {"out": "arm64 linux \n"}}, "check 9"),
    "check 9 fails": ({"arch": {"status": 1}}, "check 9"),
    "check 10 a credential": ({"env": {"out": "AWS_ACCESS_KEY_ID=invented\nWS7_GIT_COMMIT=x\n"}},
                              "check 10"),
    "check 10 the digest baked in": ({"env": {"out": "WS7_GIT_COMMIT=x\nWS7_IMAGE_DIGEST=y\n"}},
                                     "check 10"),
    "check 10 the hash seed baked in": ({"env": {"out": "WS7_GIT_COMMIT=x\nPYTHONHASHSEED=0\n"}},
                                        "check 10"),
    "check 10 no commit": ({"env": {"out": "PATH=/bin\n"}}, "check 10"),
    "check 10 fails": ({"env": {"status": 1}}, "check 10"),
    "check 5 finds a protected folder": ({"check5": {"status": 1, "out": "PRESENT evals/Runs\n"}},
                                         "check 5 did not pass"),
    "check 5 cannot run": ({"check5": {"status": 125, "out": ""}}, "check 5 did not pass"),
    "check 5 has no image": ({"check5_id": {"status": 1}}, "check 5 did not pass"),
}


@pytest.mark.parametrize("case", list(REFUSALS))
def test_no_image_is_pushed_unless_every_check_and_then_check_5_passed_on_it(bench, case):
    """THE RULE. Each check that fails stops the script: nothing is tagged, no login is
    made and nothing is pushed. The partner is the push test above."""
    change, says = REFUSALS[case]
    c = make_remote(bench)["tip"]
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c, **change))
    assert done.returncode == 1, done.stdout
    assert says in done.stderr and "Nothing was pushed." in done.stderr
    assert "PUSHED" not in done.stdout
    nothing_reached_the_registry(bench)
    assert bench.left_behind() == []


def test_check_5_is_judged_by_its_status_and_not_by_what_it_printed(bench):
    """Part 6's note for this script. Lines that look like a pass, with a status that is
    not 0, push nothing; no lines at all, with status 0, is a pass."""
    c = make_remote(bench)["tip"]
    looks_fine = "absent evals/runs\nabsent evals/calibration\nabsent docs\nabsent infra\n"
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c],
                     push_rules(c, check5={"status": 1, "out": looks_fine}))
    assert done.returncode == 1 and "check 5 did not pass" in done.stderr
    nothing_reached_the_registry(bench)
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c],
                     push_rules(c, check5={"status": 0, "out": ""}))
    assert done.returncode == 0 and bench.did("docker", "push")


@pytest.mark.parametrize("change, says, pushed", [
    ({"repository": {"status": 255, "out": ""}}, "the eval repository could not be read", False),
    ({"repository": {"out": f"111111111111.dkr.ecr.{REGION}.amazonaws.com/discharge-eval\n"}},
     "not where this script expects it", False),
    ({"password": {"status": 255, "out": ""}}, "the ECR login password could not be read", False),
    ({"login": {"status": 1}}, "the login to ECR failed", False),
    ({"tag": {"status": 1}}, "the image could not be tagged", False),
    ({"inspect_tag": {"out": OTHER_IMAGE + "\n"}}, "the tag does not name the image the checks ran on",
     False),
    ({"push": {"status": 1}}, "the push failed", True),
    ({"pushed": {"out": OTHER_IMAGE + "\n"}}, "DO NOT DEPLOY IT", True),
    ({"pushed": {"status": 255, "out": ""}}, "DO NOT DEPLOY IT", True),
    ({"pushed": {"out": "None\n"}}, "DO NOT DEPLOY IT", True)])
def test_what_is_pushed_is_the_image_the_checks_ran_on_or_no_digest_is_given(bench, change, says,
                                                                             pushed):
    """After the checks: a tag that no longer names the checked image is not pushed, and
    a digest ECR reports that is not the checked image's ID is never printed for a deploy."""
    c = make_remote(bench)["tip"]
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c, **change))
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert "PUSHED" not in done.stdout and "digest sha256" not in done.stdout
    assert bool(bench.did("docker", "push")) is pushed
    assert bench.left_behind() == []


@pytest.mark.parametrize("env, change, argv_account, says", [
    ({}, {"sts_account": {"out": "999999999999\n"}}, ACCOUNT, "another account"),
    ({}, {"sts_account": {"status": 255, "out": ""}}, ACCOUNT, "identity could not be read"),
    ({}, {"sts_account": {"out": ""}}, ACCOUNT, "identity could not be read"),
    ({"AWS_REGION": "us-east-1"}, {}, ACCOUNT, "set for region us-east-1"),
    ({"AWS_DEFAULT_REGION": "eu-west-1"}, {}, ACCOUNT, "set for region eu-west-1"),
    ({"AWS_ENDPOINT_URL": "http://127.0.0.1:9"}, {}, ACCOUNT, "AWS_ENDPOINT_URL... is set"),
    ({"AWS_ENDPOINT_URL_STS": "http://127.0.0.1:9"}, {}, ACCOUNT, "AWS_ENDPOINT_URL... is set"),
    ({"AWS_ENDPOINT_URL_ECR": "http://127.0.0.1:9"}, {}, ACCOUNT, "AWS_ENDPOINT_URL... is set"),
    ({"AWS_ENDPOINT_URL_CLOUDFORMATION": "x"}, {}, ACCOUNT, "AWS_ENDPOINT_URL... is set"),
    ({"AWS_ENDPOINT_URL_S3": ""}, {}, ACCOUNT, "AWS_ENDPOINT_URL... is set"),
    ({}, {}, "12345", "12-digit AWS account"),
    ({}, {}, "", "12-digit AWS account")])
def test_the_identity_and_region_check_comes_before_everything(bench, env, change, argv_account, says):
    c = make_remote(bench)["tip"]
    done = bench.run("push-image.sh", ["--account", argv_account, "--commit", c],
                     push_rules(c, **change), env=env)
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert not bench.did("git") and not bench.did("docker") and not bench.did("aws", "ecr")
    if any(name.startswith("AWS_ENDPOINT_URL") for name in env):
        assert not bench.did("aws")                 # refused before STS is asked anything
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c),
                     env={"AWS_REGION": REGION, "AWS_ENDPOINT": "not-a-name-the-guard-refuses"})
    assert done.returncode == 0                                        # the partner


def test_check_only_builds_and_checks_and_makes_no_aws_call(bench):
    c = make_remote(bench)["tip"]
    done = bench.run("push-image.sh", ["--check-only", "--commit", c], push_rules(c))
    assert done.returncode == 0, done.stderr
    assert bench.names()[-1] == "check5" and not bench.did("aws")
    nothing_reached_the_registry(bench)
    assert done.stdout.splitlines()[-1] == \
        f"check-only: built and checked {IMAGE} from commit {c}. Nothing was pushed."
    done = bench.run("push-image.sh", ["--check-only", "--account", ACCOUNT, "--commit", c], push_rules(c))
    assert done.returncode == 1 and not bench.calls


def test_the_temporary_folder_is_removed_when_the_script_is_killed(bench):
    c = make_remote(bench)["tip"]
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c],
                     push_rules(c, build={"do": "sigterm"}))
    assert done.returncode == 143 and bench.did("docker", "build")
    assert not bench.did("docker", "push") and bench.left_behind() == []


# ============================================================== the deploy ==

def cfn(*args: str) -> list:
    return ["cloudformation", "--region", REGION, *args]


GUARD_RULES = [r for r in push_rules("0" * 40) if r["name"] in ("sts_account", "sts_arn")]
NO_STACK = ("\nAn error occurred (ValidationError) when calling the DescribeStacks operation: "
            "Stack with id discharge-eval does not exist\n")
SET = ["--stack-name", "discharge-eval", "--change-set-name", ANY]
STATE_QUERY = "Parameters[?ParameterKey=='ScheduleState'].ParameterValue | [0]"
TARGET_QUERY = "Parameters[?ParameterKey=='Target'].ParameterValue | [0]"
DIGEST_QUERY = "Parameters[?ParameterKey=='ImageDigest'].ParameterValue | [0]"
DETAIL_QUERY = ("length(Changes[?ResourceChange.ResourceType=='AWS::Scheduler::Schedule']"
                ".ResourceChange.Details[] | [?Target.Name=='State'])")
# Every schedule the change set creates: an Add, or a Modify that replaces (or may replace) it.
CREATED_QUERY = ("length(Changes[?ResourceChange.ResourceType=='AWS::Scheduler::Schedule' && "
                 "ResourceChange.Action!='Remove' && (ResourceChange.Action!='Modify' || "
                 "ResourceChange.Replacement!='False')])")


def live_state(name: str) -> list:
    return ["scheduler", "get-schedule", "--region", REGION, "--group-name", "discharge-eval",
            "--name", name, "--query", "State", "--output", "text"]


def stack(query: str) -> list:
    return cfn("describe-stacks", "--stack-name", "discharge-eval", "--query", query, "--output", "text")


def deploy_rules(exists: bool, state: str = "DISABLED", target: str = "v1", digest: str = IMAGE,
                 /, **change) -> list:
    """What a deploy asks AWS. `state`, `target` and `digest` are the stack's own
    parameters as they stand; the live schedules are in `state` unless changed."""
    rules = [dict(r) for r in GUARD_RULES] + [
        rule("exists", "aws", stack("Stacks[0].StackStatus"),
             "UPDATE_COMPLETE" if exists else "", 0 if exists else 254,
             err="" if exists else NO_STACK),
        rule("state_now", "aws", stack("Stacks[0]." + STATE_QUERY), state),
        rule("target_now", "aws", stack("Stacks[0]." + TARGET_QUERY), target),
        rule("digest_now", "aws", stack("Stacks[0]." + DIGEST_QUERY), digest),
        rule("run_state", "aws", live_state("discharge-eval-ws7-run"), state),
        rule("check_state", "aws", live_state("discharge-eval-ws7-check"), state),
        rule("image", "aws", ["ecr", "describe-images", "--region", REGION, "--registry-id", ACCOUNT,
                              "--repository-name", "discharge-eval", "--image-ids",
                              f"imageDigest={IMAGE}", "--query", "imageDetails[0].imageDigest",
                              "--output", "text"], IMAGE),
        rule("create_set", "aws", cfn("create-change-set", REST)),
        rule("wait_set", "aws", cfn("wait", "change-set-create-complete", *SET)),
        rule("table", "aws", cfn("describe-change-set", *SET, "--query",
                                 "Changes[].ResourceChange.[Action,LogicalResourceId,ResourceType,Replacement]",
                                 "--output", "table"), "| Add | Bucket |"),
        rule("set_state", "aws", cfn("describe-change-set", *SET, "--query", STATE_QUERY, "--output",
                                     "text"), state),
        rule("set_details", "aws", cfn("describe-change-set", *SET, "--query", DETAIL_QUERY,
                                       "--output", "text"), "0"),
        rule("set_created", "aws", cfn("describe-change-set", *SET, "--query", CREATED_QUERY,
                                       "--output", "text"), "0"),
        rule("set_target", "aws", cfn("describe-change-set", *SET, "--query", TARGET_QUERY, "--output",
                                      "text"), target),
        rule("reason", "aws", cfn("describe-change-set", *SET, "--query", "StatusReason", "--output",
                                  "text"), "invented reason"),
        rule("discard", "aws", cfn("delete-change-set", *SET)),
        rule("execute", "aws", cfn("execute-change-set", *SET)),
        rule("wait_create", "aws", cfn("wait", "stack-create-complete", "--stack-name", "discharge-eval")),
        rule("wait_update", "aws", cfn("wait", "stack-update-complete", "--stack-name", "discharge-eval")),
        rule("protect", "aws", cfn("update-termination-protection", "--stack-name", "discharge-eval",
                                   "--enable-termination-protection")),
        rule("outputs", "aws", cfn("describe-stacks", "--stack-name", "discharge-eval", "--query",
                                   "Stacks[0].Outputs[].[OutputKey,OutputValue]", "--output", "table")),
    ]
    assert set(change) <= {r["name"] for r in rules}, change
    for r in rules:
        r.update(change.get(r["name"], {}))
    return rules


def parameters(bench: Bench) -> dict:
    """The parameters of the one change set a script asked for, key to what was passed."""
    made = bench.did("aws", *cfn("create-change-set"))
    assert len(made) == 1
    args = made[0]["args"]
    given = args[args.index("--parameters") + 1:]
    out = {}
    for item in given:
        key, _, rest = item.partition(",")
        out[key.removeprefix("ParameterKey=")] = rest
    return out


EMAIL = {"WS7_ALERT_EMAIL": "invented@example.invalid"}
FIRST = ["--account", ACCOUNT, "--target", "v1"]           # the first deploy
LATER = ["--account", ACCOUNT]                              # every later one
YES = "discharge-eval\n"


def test_the_first_deploy_creates_the_stack_with_no_image_and_the_schedules_disabled(bench):
    done = bench.run("deploy.sh", FIRST, deploy_rules(False), stdin=YES, env=EMAIL)
    assert done.returncode == 0, done.stderr
    assert parameters(bench) == {"Target": "ParameterValue=v1", "ImageDigest": "ParameterValue=",
                                 "ScheduleState": "ParameterValue=DISABLED",
                                 "AlertEmail": "ParameterValue=invented@example.invalid"}
    made = bench.did("aws", *cfn("create-change-set"))[0]["args"]
    assert made[made.index("--change-set-type") + 1] == "CREATE"
    assert made[made.index("--template-body") + 1] == \
        f"file://{bench.repo}/infra/eval/../eval-template.yaml"
    assert "--template-url" not in made and "--capabilities" in made
    assert bench.names() == ["sts_account", "sts_arn", "exists", "create_set", "wait_set", "table",
                             "set_state", "set_details", "set_created", "set_target", "execute",
                             "wait_create", "protect", "outputs"]
    assert done.stdout.endswith("There is no image yet, so there are no schedules.\n")
    assert "invented@example.invalid" not in done.stdout + done.stderr


@pytest.mark.parametrize("state", ["DISABLED", "ENABLED"])
@pytest.mark.parametrize("target", ["v1", "pipeline"])
def test_an_update_hands_the_schedules_state_and_the_target_back_unchanged(bench, state, target):
    """Otherwise every image release after slice 6 would switch both schedules off, and
    every one after W11 would switch the pipeline back to v1 (ruling H4, 26 Nov 2026)."""
    done = bench.run("deploy.sh", LATER + ["--image-digest", IMAGE],
                     deploy_rules(True, state, target), stdin=YES)
    assert done.returncode == 0, done.stderr
    assert parameters(bench) == {"Target": "UsePreviousValue=true",
                                 "ScheduleState": "UsePreviousValue=true",
                                 "ImageDigest": f"ParameterValue={IMAGE}",
                                 "AlertEmail": "UsePreviousValue=true"}
    assert bench.names() == ["sts_account", "sts_arn", "exists", "state_now", "target_now",
                             "digest_now", "run_state", "check_state", "image", "create_set",
                             "wait_set", "table", "set_state", "set_details", "set_created",
                             "set_target", "execute", "wait_update", "protect", "outputs", "run_state",
                             "check_state"]
    assert f"deploy: the target stays {target}\n" in done.stdout
    assert f"deploy: this change set's Target is {target}\n" in done.stdout
    # (The prompt has no line end, so the last line starts with it.)
    assert done.stdout.endswith(f"deploy: done. The target is {target}. Both live schedules are {state}.\n")


def tells_to_switch_on(text: str) -> list:
    """Every line that tells the operator to run `schedules.sh ... on`."""
    return [line for line in text.splitlines() if re.search(r"schedules\.sh\b.*\bon\b(?!-)", line)
            and "force-off" not in line]


def test_deploy_never_names_enabled_and_names_a_target_only_when_told_to():
    text = (SCRIPTS / "deploy.sh").read_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "ParameterKey=ScheduleState,ParameterValue=DISABLED" in code
    assert "ParameterKey=ScheduleState,UsePreviousValue=true" in code
    assert code.count("ParameterKey=ScheduleState") == 2 and "ParameterValue=ENABLED" not in code
    assert sorted(re.findall(r"ParameterKey=Target,(\S+?)\"", code)) == \
        ["ParameterValue=$NEW_TARGET", "ParameterValue=$TARGET", "UsePreviousValue=true"]


def test_only_change_target_changes_the_target_and_the_script_says_what_changes(bench):
    """W11. The one way the target changes after the first deploy, and it is said before
    the confirmation. Naming the target the stack already has changes nothing."""
    done = bench.run("deploy.sh", LATER + ["--change-target", "pipeline"],
                     deploy_rules(True, "ENABLED", "v1", set_target={"out": "pipeline\n"}), stdin=YES)
    assert done.returncode == 0, done.stderr
    assert parameters(bench)["Target"] == "ParameterValue=pipeline"
    assert parameters(bench)["ScheduleState"] == "UsePreviousValue=true"
    assert "deploy: THE TARGET CHANGES from v1 to pipeline" in done.stdout
    assert done.stdout.index("THE TARGET CHANGES") < done.stdout.index("Type the stack name")
    assert done.stdout.endswith("deploy: done. The target is pipeline. Both live schedules are ENABLED.\n")

    done = bench.run("deploy.sh", LATER + ["--change-target", "pipeline"],
                     deploy_rules(True, "ENABLED", "pipeline"), stdin=YES)
    assert done.returncode == 0 and parameters(bench)["Target"] == "UsePreviousValue=true"
    assert "deploy: the target stays pipeline\n" in done.stdout


@pytest.mark.parametrize("argv, exists, target, change, says", [
    # --target is the first deploy's. On a stack that exists it is refused, whatever it names.
    (LATER + ["--target", "v1"], True, "pipeline", {}, "leave --target out"),
    (LATER + ["--target", "pipeline"], True, "pipeline", {}, "leave --target out"),
    (LATER + ["--target", "v1", "--image-digest", IMAGE], True, "pipeline", {}, "leave --target out"),
    # --change-target is a later deploy's.
    (LATER + ["--change-target", "pipeline"], False, "v1", {}, "takes --target, not --change-target"),
    (LATER, False, "v1", {}, "the first deploy needs --target"),
    (LATER + ["--target", "v1", "--change-target", "pipeline"], True, "v1", {}, "not both"),
    (LATER + ["--change-target", "main"], True, "v1", {}, "--change-target must be v1 or pipeline"),
    (LATER + ["--target", "main"], False, "v1", {}, "--target must be v1 or pipeline"),
    (LATER, True, "v1", {"target_now": {"out": "None\n"}}, "neither v1 nor pipeline"),
    (LATER, True, "v1", {"target_now": {"status": 255, "out": ""}}, "Target could not be read")])
def test_the_target_is_never_changed_by_an_argument_that_does_not_say_so(bench, argv, exists, target,
                                                                        change, says):
    done = bench.run("deploy.sh", argv, deploy_rules(exists, "ENABLED", target, **change), stdin=YES,
                     env=EMAIL)
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert not bench.did("aws", *cfn("create-change-set"))


@pytest.mark.parametrize("target, change", [
    ("pipeline", {"set_target": {"out": "v1\n"}}),             # the change set would move it
    ("v1", {"set_target": {"out": "pipeline\n"}}),
    ("pipeline", {"set_target": {"status": 255, "out": ""}}),
    ("pipeline", {"set_target": {"out": ""}})])
def test_a_change_set_whose_target_is_not_the_one_meant_is_never_executed(bench, target, change):
    done = bench.run("deploy.sh", LATER, deploy_rules(True, "ENABLED", target, **change), stdin=YES)
    assert done.returncode == 1, done.stdout
    assert "would set Target to" in done.stderr or "Target could not be read" in done.stderr
    assert not bench.did("aws", *cfn("execute-change-set")) and bench.did("aws", *cfn("delete-change-set"))


@pytest.mark.parametrize("state, change, says", [
    ("DISABLED", {"run_state": {"out": "ENABLED\n"}}, "discharge-eval-ws7-run is ENABLED"),
    ("DISABLED", {"check_state": {"out": "ENABLED\n"}}, "discharge-eval-ws7-check is ENABLED"),
    ("ENABLED", {"run_state": {"out": "DISABLED\n"}}, "discharge-eval-ws7-run is DISABLED"),
    ("ENABLED", {"check_state": {"out": "DISABLED\n"}}, "discharge-eval-ws7-check is DISABLED"),
    ("ENABLED", {"run_state": {"status": 255, "out": ""}}, "discharge-eval-ws7-run could not be read"),
    ("ENABLED", {"check_state": {"out": ""}}, "discharge-eval-ws7-check could not be read"),
    ("ENABLED", {"digest_now": {"status": 255, "out": ""}}, "ImageDigest could not be read"),
    ("ENABLED", {"digest_now": {"out": "latest\n"}}, "ImageDigest could not be read")])
def test_deploy_stops_while_a_live_schedule_is_not_in_the_state_the_stack_says(bench, state, change,
                                                                               says):
    """Ruling H3 (26 Nov 2026). The class: success reported while a live schedule's state
    differs from the stack's. CloudFormation cannot see a schedule changed outside the
    stack, so the script reads both live states itself, before any change set."""
    done = bench.run("deploy.sh", LATER + ["--image-digest", IMAGE],
                     deploy_rules(True, state, **change), stdin=YES)
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert not bench.did("aws", *cfn("create-change-set"))
    if "is ENABLED" in says or "is DISABLED" in says:
        assert "changed outside the stack" in done.stderr
        assert f"infra/eval/schedules.sh --account {ACCOUNT} force-off" in done.stderr
        assert tells_to_switch_on(done.stderr) == []


def test_deploy_names_every_live_schedule_that_is_out_of_step_not_only_the_first(bench):
    """Codex's re-check 2 of PR #11, finding 3 (the author's ruling, 27 Nov 2026). The
    class: a loop that stops at its first finding. With both schedules drifted, the
    STOP before the change set and the one after the deploy each read BOTH and name
    BOTH; the partner, one drifted, names one."""
    both = {"run_state": {"out": "ENABLED\n"}, "check_state": {"out": "ENABLED\n"}}
    done = bench.run("deploy.sh", LATER + ["--image-digest", IMAGE], deploy_rules(True, "DISABLED", **both),
                     stdin=YES)
    assert done.returncode == 1 and not bench.did("aws", *cfn("create-change-set"))
    stop = one_line(done.stderr, "STOP: the stack's ScheduleState says DISABLED")
    assert "discharge-eval-ws7-run is ENABLED, discharge-eval-ws7-check is ENABLED." in stop
    assert bench.names().count("run_state") == 1 == bench.names().count("check_state")
    assert tells_to_switch_on(done.stderr) == []
    # After the deploy: both in step before it, both out of step when read again.
    later = {name: {"seq": [{"out": "DISABLED\n"}, {"out": "ENABLED\n"}]} for name in both}
    done = bench.run("deploy.sh", LATER + ["--image-digest", IMAGE], deploy_rules(True, "DISABLED", **later),
                     stdin=YES)
    assert done.returncode == 1 and bench.did("aws", *cfn("execute-change-set"))
    stop = one_line(done.stderr, "STOP: the stack is deployed, but the live schedule state")
    assert "discharge-eval-ws7-run is ENABLED, discharge-eval-ws7-check is ENABLED." in stop
    assert "schedule discharge-eval-ws7-run is ENABLED\nschedule discharge-eval-ws7-check is ENABLED\n" \
        in done.stdout
    # The partner: one drifted, one named.
    done = bench.run("deploy.sh", LATER + ["--image-digest", IMAGE],
                     deploy_rules(True, "DISABLED", check_state={"out": "ENABLED\n"}), stdin=YES)
    stop = one_line(done.stderr, "STOP: the stack's ScheduleState says DISABLED")
    assert "ws7-check is ENABLED" in stop and "ws7-run is" not in stop


@pytest.mark.parametrize("script, argv, rules, typed", [
    ("deploy.sh", LATER, lambda **c: deploy_rules(True, **c), "no\n"),
    ("schedules.sh", ["--account", ACCOUNT, "on"], lambda **c: schedule_rules("DISABLED", "ENABLED", **c), "no\n")])
def test_a_rejected_change_sets_deletion_is_said_to_be_tried_unless_it_was_made(bench, script, argv,
                                                                               rules, typed):
    """Codex's re-check 4 of PR #11. The class: saying a thing was done when only the
    attempt was made. A change set the operator does not confirm is never executed
    either way; the line says "deleted" only when the delete succeeded."""
    done = bench.run(script, argv, rules(), stdin=typed)
    assert done.returncode == 1 and "not confirmed" in done.stderr
    assert "The change set was not executed. It was deleted." in done.stderr
    assert "COULD NOT BE CONFIRMED" not in done.stderr
    done = bench.run(script, argv, rules(discard={"status": 255, "err": "AccessDenied\n"}), stdin=typed)
    assert done.returncode == 1 and "not confirmed" in done.stderr
    assert bench.did("aws", *cfn("delete-change-set")) and not bench.did("aws", *cfn("execute-change-set"))
    said = one_line(done.stderr, "The change set was not executed.")
    assert "ITS DELETION WAS TRIED AND COULD NOT BE CONFIRMED" in said and "It was deleted" not in said
    assert "may still be listed on discharge-eval" in said and "Delete it by hand" in said


@pytest.mark.parametrize("state, later, drifted", [
    ("DISABLED", {"run_state": "ENABLED"}, "discharge-eval-ws7-run is ENABLED"),
    ("DISABLED", {"check_state": "ENABLED"}, "discharge-eval-ws7-check is ENABLED"),
    ("ENABLED", {"check_state": "DISABLED"}, "discharge-eval-ws7-check is DISABLED")])
def test_deploys_last_line_is_about_the_live_schedules_read_again_after_the_change(bench, state,
                                                                                   later, drifted):
    """Ruling H7 (26 Nov 2026), the same class. A schedule that changes between the first
    read and the end of the deploy is not reported from the earlier read: both are
    read again, and a difference is a STOP that points to force-off."""
    change = {name: {"seq": [{"out": state + "\n"}, {"out": now + "\n"}]} for name, now in later.items()}
    done = bench.run("deploy.sh", LATER + ["--image-digest", IMAGE],
                     deploy_rules(True, state, **change), stdin=YES)
    assert done.returncode == 1 and "the stack is deployed, but the live schedule" in done.stderr
    assert drifted in done.stderr and "force-off" in done.stderr
    assert tells_to_switch_on(done.stderr) == []
    assert "deploy: done." not in done.stdout and bench.did("aws", *cfn("execute-change-set"))


@pytest.mark.parametrize("digest", ["", "None"])
def test_a_stack_with_no_image_has_no_schedules_to_read(bench, digest):
    """The ordinary phase 2: the change set adds both schedules, and the state it carries
    is DISABLED."""
    done = bench.run("deploy.sh", LATER + ["--image-digest", IMAGE],
                     deploy_rules(True, "DISABLED", "v1", digest, set_created={"out": "2\n"}), stdin=YES)
    assert done.returncode == 0, done.stderr
    assert done.stdout.endswith("deploy: done. The target is v1. Both live schedules are DISABLED.\n")
    # Not read before the change set (there were none); read once after it, for the banner.
    assert bench.names().count("run_state") == 1 == bench.names().count("check_state")
    assert bench.names().index("run_state") > bench.names().index("execute")


@pytest.mark.parametrize("digest", ["", "None"])
@pytest.mark.parametrize("argv", [LATER, LATER + ["--image-digest", IMAGE],
                                  LATER + ["--change-target", "pipeline"]])
def test_a_stack_with_no_image_whose_schedule_state_is_not_disabled_is_left_alone(bench, digest, argv):
    """Ruling F1 (27 Nov 2026). The class: a stored ScheduleState that no script set. A
    stack with no image has no schedules, deploy.sh created it DISABLED and schedules.sh
    refuses it, so ENABLED there was written by something else, and phase 2 would
    create both schedules ENABLED. It is a STOP before any change set, whatever the
    deploy was for."""
    done = bench.run("deploy.sh", argv, deploy_rules(True, "ENABLED", "v1", digest), stdin=YES)
    assert done.returncode == 1, done.stdout
    assert "its ScheduleState says ENABLED" in done.stderr
    assert "Something other than schedules.sh changed it. Nothing was changed." in done.stderr
    assert bench.names() == ["sts_account", "sts_arn", "exists", "state_now", "target_now", "digest_now"]
    assert tells_to_switch_on(done.stderr) == []


@pytest.mark.parametrize("state, created, code, says", [
    # A schedule created while the state the change set carries is ENABLED: never executed.
    ("ENABLED", "1\n", 1, "would create 1 schedule(s) with State ENABLED"),
    ("ENABLED", "2\n", 1, "would create 2 schedule(s) with State ENABLED"),
    # What cannot be read is not taken for none, in either state.
    ("ENABLED", "", 1, "new schedules could not be read"),
    ("ENABLED", "None\n", 1, "new schedules could not be read"),
    ("DISABLED", "None\n", 1, "new schedules could not be read"),
    ("DISABLED", {"status": 255, "out": ""}, 1, "new schedules could not be read"),
    # Created DISABLED, or nothing created: the deploy goes on.
    ("DISABLED", "1\n", 0, ""),
    ("DISABLED", "2\n", 0, ""),
    ("ENABLED", "0\n", 0, "")])
def test_a_change_set_that_creates_a_schedule_is_executed_only_if_it_is_created_disabled(
        bench, state, created, code, says):
    """Ruling F1 (27 Nov 2026). The class: a schedule created, rather than modified, in any
    state but DISABLED. The check on a schedule's State reads a Modify's details, and an
    Add has none; so every schedule a change set creates is counted, and the state the
    change set carries decides."""
    change = created if isinstance(created, dict) else {"out": created}
    done = bench.run("deploy.sh", LATER + ["--image-digest", IMAGE],
                     deploy_rules(True, state, set_created=change), stdin=YES)
    assert done.returncode == code, done.stderr
    if code == 0:
        assert bench.did("aws", *cfn("execute-change-set"))
        return
    assert says in done.stderr, done.stderr
    assert not bench.did("aws", *cfn("execute-change-set"))
    assert bench.did("aws", *cfn("delete-change-set"))
    assert tells_to_switch_on(done.stderr) == []


@pytest.mark.parametrize("exists, state, change, says", [
    (True, "ENABLED", {"set_state": {"out": "DISABLED\n"}}, "would set ScheduleState to DISABLED"),
    (True, "DISABLED", {"set_state": {"out": "ENABLED\n"}}, "would set ScheduleState to ENABLED"),
    (False, "DISABLED", {"set_state": {"out": "ENABLED\n"}}, "would set ScheduleState to ENABLED"),
    (True, "ENABLED", {"set_details": {"out": "1\n"}}, "would change a schedule's State"),
    (True, "ENABLED", {"set_details": {"out": "2\n"}}, "would change a schedule's State"),
    (True, "ENABLED", {"set_state": {"status": 255, "out": ""}}, "could not be read"),
    (True, "ENABLED", {"set_details": {"status": 255, "out": ""}}, "could not be read"),
    (True, "ENABLED", {"set_details": {"out": ""}}, "could not be read"),
    (True, "ENABLED", {"table": {"status": 255}}, "could not be read"),
    (True, "ENABLED", {"wait_set": {"status": 255}}, "the change set was not created")])
def test_a_change_set_that_would_change_a_schedules_state_is_never_executed(bench, exists, state,
                                                                            change, says):
    done = bench.run("deploy.sh", LATER if exists else FIRST, deploy_rules(exists, state, **change),
                     stdin=YES, env=EMAIL)
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert not bench.did("aws", *cfn("execute-change-set"))
    assert bench.did("aws", *cfn("delete-change-set"))                 # and it is not left behind


@pytest.mark.parametrize("typed", ["", "yes\n", "discharge-eval \n", "DISCHARGE-EVAL\n", "discharge-audit\n"])
def test_a_change_set_is_executed_only_when_the_stack_name_is_typed(bench, typed):
    done = bench.run("deploy.sh", LATER, deploy_rules(True), stdin=typed)
    assert done.returncode == 1 and "not confirmed" in done.stderr
    assert not bench.did("aws", *cfn("execute-change-set")) and bench.did("aws", *cfn("delete-change-set"))


@pytest.mark.parametrize("argv, env, change, says", [
    (LATER + ["--image-digest", "latest"], EMAIL, {}, "--image-digest must be sha256:"),
    (LATER + ["--image-digest", "sha256:abc"], EMAIL, {}, "--image-digest must be sha256:"),
    (LATER + ["--schedule-state", "ENABLED"], EMAIL, {}, "usage: deploy.sh"),
    (FIRST, {}, {"exists": {"status": 254, "err": NO_STACK, "out": ""}}, "set WS7_ALERT_EMAIL"),
    (LATER, EMAIL, {"exists": {"status": 254, "err": "AccessDenied\n", "out": ""}},
     "the stack's state could not be read"),
    (LATER, EMAIL, {"state_now": {"out": "None\n"}}, "neither DISABLED nor ENABLED"),
    (LATER, EMAIL, {"state_now": {"status": 255, "out": ""}}, "ScheduleState could not be read"),
    (LATER + ["--image-digest", IMAGE], EMAIL, {"image": {"status": 254, "out": ""}},
     "not an image in the eval repository"),
    (LATER + ["--image-digest", IMAGE], EMAIL, {"image": {"out": OTHER_IMAGE + "\n"}},
     "not an image in the eval repository")])
def test_deploy_stops_before_any_change_set_when_it_is_given_or_finds_something_wrong(
        bench, argv, env, change, says):
    done = bench.run("deploy.sh", argv, deploy_rules(True, **change), stdin=YES, env=env)
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert not bench.did("aws", *cfn("create-change-set"))


def test_a_template_over_the_inline_limit_stops_the_deploy_and_no_bucket_is_chosen(bench):
    template = bench.repo / "infra" / "eval-template.yaml"
    body = template.read_bytes()
    template.write_bytes(body + b"#" * (51_200 - len(body)))            # exactly at the limit
    done = bench.run("deploy.sh", LATER, deploy_rules(True), stdin=YES)
    assert done.returncode == 0, done.stderr
    template.write_bytes(body + b"#" * (51_201 - len(body)))            # one byte over
    done = bench.run("deploy.sh", LATER, deploy_rules(True), stdin=YES)
    assert done.returncode == 1 and "is 51201 bytes" in done.stderr and "no bucket is chosen" in done.stderr
    assert bench.calls == []                                            # before the guard, even
    text = (SCRIPTS / "deploy.sh").read_text()
    assert "--template-url" not in text and "s3://" not in text and " s3 " not in text


# =========================================================== the schedules ==

ALARMS = ["cloudwatch", "describe-alarms", "--region", REGION, "--alarm-name-prefix", "discharge-eval-",
          "--alarm-types", "MetricAlarm", "--query"]
# The stack's alarms, by name, read from the template itself: what AWS would list.
ALARM_NAMES = sorted(re.findall(r"^      AlarmName: (\S+)$",
                                (ROOT / "infra" / "eval-template.yaml").read_text(), re.M))
ADDRESS = "invented@example.invalid"
SUB = f"{TOPIC}:11111111-2222-3333-4444-555555555555"          # an invented subscription
EMAIL_QUERY = "Parameters[?ParameterKey=='AlertEmail'].ParameterValue | [0]"


def listed(names) -> str:
    """A list of names as the CLI's JSON output gives one: an array of whole names."""
    return json.dumps(list(names), indent=4) + "\n"


def named(query: str) -> list:
    return ALARMS + [f"MetricAlarms{query}.AlarmName", "--output", "json"]


def attribute(name: str) -> list:
    return ["sns", "get-subscription-attributes", "--region", REGION, "--subscription-arn", SUB,
            "--query", f"Attributes.{name}", "--output", "text"]
ONLY_SCHEDULES = ("length(Changes[?ResourceChange.ResourceType=='AWS::Scheduler::Schedule' && "
                  "ResourceChange.Action=='Modify' && (ResourceChange.LogicalResourceId=='RunSchedule' "
                  "|| ResourceChange.LogicalResourceId=='CheckSchedule')])")


def schedule_rules(now: str, after: str, /, **change) -> list:
    """`now` is the stack's ScheduleState; `after` is what both live schedules say."""
    state = live_state
    rules = [dict(r) for r in GUARD_RULES] + [
        rule("state_now", "aws", stack("Stacks[0]." + STATE_QUERY), now),
        rule("digest", "aws", stack("Stacks[0].Parameters[?ParameterKey=='ImageDigest'].ParameterValue | [0]"),
             IMAGE),
        rule("topic", "aws", stack("Stacks[0].Outputs[?OutputKey=='AlertsTopicArn'].OutputValue | [0]"),
             TOPIC),
        rule("alarms_named", "aws", named("[]"), listed(ALARM_NAMES)),
        rule("alarms_armed", "aws", named("[?ActionsEnabled==`true`]"), listed(ALARM_NAMES)),
        rule("alarms_wired", "aws", named(f"[?length(AlarmActions)==`1` && AlarmActions[0]=='{TOPIC}']"),
             listed(ALARM_NAMES)),
        rule("email", "aws", stack("Stacks[0]." + EMAIL_QUERY), ADDRESS),
        rule("subscribed", "aws", ["sns", "list-subscriptions-by-topic", "--region", REGION,
                                   "--topic-arn", TOPIC, "--query",
                                   "Subscriptions[?Protocol=='email'].[SubscriptionArn,Endpoint]",
                                   "--output", "text"], f"{SUB}\t{ADDRESS}"),
        rule("pending", "aws", attribute("PendingConfirmation"), "false"),
        rule("authenticated", "aws", attribute("ConfirmationWasAuthenticated"), "true"),
        rule("filter", "aws", attribute("FilterPolicy"), "None"),
        rule("create_set", "aws", cfn("create-change-set", REST)),
        rule("wait_set", "aws", cfn("wait", "change-set-create-complete", *SET)),
        rule("set_all", "aws", cfn("describe-change-set", *SET, "--query", "length(Changes)",
                                   "--output", "text"), "2"),
        rule("set_ours", "aws", cfn("describe-change-set", *SET, "--query", ONLY_SCHEDULES,
                                    "--output", "text"), "2"),
        rule("discard", "aws", cfn("delete-change-set", *SET)),
        rule("execute", "aws", cfn("execute-change-set", *SET)),
        rule("wait_update", "aws", cfn("wait", "stack-update-complete", "--stack-name", "discharge-eval")),
        rule("run_state", "aws", state("discharge-eval-ws7-run"), after),
        rule("check_state", "aws", state("discharge-eval-ws7-check"), after),
    ]
    assert set(change) <= {r["name"] for r in rules}, change
    for r in rules:
        r.update(change.get(r["name"], {}))
    return rules


ON, OFF = ["--account", ACCOUNT, "on"], ["--account", ACCOUNT, "off"]
ALARM_CHECKS = ["topic", "alarms_named", "alarms_armed", "alarms_wired", "email", "subscribed", "pending",
                "authenticated", "filter"]
ONE_ALARM = "discharge-eval-SpendGuardTrips"
BY_HAND = "discharge-eval-MadeByHand"


WHITE_SPACE = "has a name that holds white space or is not plain ASCII"


def without(*names: str) -> list:
    assert set(names) <= set(ALARM_NAMES)
    return [n for n in ALARM_NAMES if n not in names]


def test_switching_on_changes_one_parameter_after_every_alarm_is_shown_to_be_armed(bench):
    done = bench.run("schedules.sh", ON, schedule_rules("DISABLED", "ENABLED"), stdin="ENABLE\n")
    assert done.returncode == 0, done.stderr
    assert bench.names() == ["sts_account", "sts_arn", "state_now", "digest", *ALARM_CHECKS,
                             "create_set", "wait_set", "set_all", "set_ours", "execute", "wait_update",
                             "run_state", "check_state"]
    assert parameters(bench) == {"Target": "UsePreviousValue=true", "ImageDigest": "UsePreviousValue=true",
                                 "AlertEmail": "UsePreviousValue=true",
                                 "ScheduleState": "ParameterValue=ENABLED"}
    made = bench.did("aws", *cfn("create-change-set"))[0]["args"]
    assert "--use-previous-template" in made and "--template-body" not in made
    assert done.stdout.splitlines()[-1] == "schedules: done. Both are ENABLED."
    assert ("schedules: 26 alarms, each the template's by name, armed and wired to the eval topic; the "
            "configured address is subscribed, confirmed with authentication, and unfiltered\n") in done.stdout
    assert ADDRESS not in done.stdout + done.stderr                   # the address is never printed
    assert len(ALARM_NAMES) == 26 == len(set(ALARM_NAMES))


@pytest.mark.parametrize("change, says", [
    # THE ALARMS, BY NAME. The third case is the one a count cannot see: 26 alarms under
    # the prefix, one of the template's deleted and another made by hand.
    ({"alarms_named": {"out": listed(without(ONE_ALARM))}}, f"Missing: {ONE_ALARM}. Not the template's:."),
    ({"alarms_named": {"out": listed(ALARM_NAMES + [BY_HAND])}}, f"Missing:. Not the template's: {BY_HAND}."),
    ({"alarms_named": {"out": listed(without(ONE_ALARM) + [BY_HAND])}},
     f"Missing: {ONE_ALARM}. Not the template's: {BY_HAND}."),
    ({"alarms_named": {"out": "[]\n"}}, "the stack's alarms are not the 26 the template names"),
    ({"alarms_named": {"out": "null\n"}}, "the alarms could not be read"),
    ({"alarms_named": {"out": ""}}, "the alarms could not be read"),
    ({"alarms_named": {"out": "\t".join(ALARM_NAMES) + "\n"}}, "the alarms could not be read"),   # not JSON
    ({"alarms_named": {"status": 255, "out": ""}}, "the alarms could not be read"),
    # COMPLETE NAMES, NEVER WORDS (Codex, PR #12, finding 2). CloudWatch allows a space in a
    # name. ONE alarm named with two of the template's names, a space (or a newline, or a
    # tab) between them, and one of those two alarms missing: split into words it is all 26.
    ({"alarms_named": {"out": listed(without(ONE_ALARM, "discharge-eval-RunOk")
                                       + [f"discharge-eval-RunOk {ONE_ALARM}"])}}, WHITE_SPACE),
    ({"alarms_named": {"out": listed(without(ONE_ALARM, "discharge-eval-RunOk")
                                       + [f"discharge-eval-RunOk\n{ONE_ALARM}"])}}, WHITE_SPACE),
    ({"alarms_armed": {"out": listed(without(ONE_ALARM, "discharge-eval-RunOk")
                                       + [f"discharge-eval-RunOk\t{ONE_ALARM}"])}}, WHITE_SPACE),
    ({"alarms_wired": {"out": listed(without(ONE_ALARM, "discharge-eval-RunOk")
                                       + [f"discharge-eval-RunOk {ONE_ALARM}"])}}, WHITE_SPACE),
    ({"alarms_named": {"out": listed(without(ONE_ALARM) + ["discharge-eval-Spénd"])}}, WHITE_SPACE),
    ({"alarms_named": {"out": json.dumps(without(ONE_ALARM) + [26]) + "\n"}}, WHITE_SPACE),
    ({"alarms_armed": {"out": listed(without(ONE_ALARM))}},
     f"these alarms do not have their actions on: {ONE_ALARM}. Run:"),
    ({"alarms_armed": {"out": listed(without("discharge-eval-RunOk"))}},
     "these alarms do not have their actions on: discharge-eval-RunOk. Run:"),
    ({"alarms_armed": {"out": "[]\n"}}, "these alarms do not have their actions on: discharge-eval-RunOk "),
    ({"alarms_armed": {"status": 255, "out": ""}}, "the alarms could not be read"),
    ({"alarms_wired": {"out": listed(without(ONE_ALARM))}},
     f"these alarms do not have the eval topic as their one action: {ONE_ALARM}."),
    ({"alarms_wired": {"out": "[]\n"}}, "do not have the eval topic as their one action: discharge-eval-"),
    ({"alarms_wired": {"status": 255, "out": ""}}, "the alarms could not be read"),
    # SOMEONE IS LISTENING: the configured recipient, confirmed with authentication, unfiltered.
    ({"email": {"out": "None\n"}}, "the stack has no AlertEmail"),
    ({"email": {"out": "\n"}}, "the stack has no AlertEmail"),
    ({"email": {"status": 255, "out": ""}}, "the stack's AlertEmail could not be read"),
    ({"subscribed": {"out": "None\n"}}, "has 0 email subscription(s) for the stack's AlertEmail"),
    # A confirmed subscription, for somebody else: the old check passed on this.
    ({"subscribed": {"out": f"{SUB}\tsomeone-else@example.invalid\n"}}, "has 0 email subscription(s)"),
    ({"subscribed": {"out": f"{SUB}\t{ADDRESS}\n{TOPIC}:6666\t{ADDRESS}\n"}}, "has 2 email subscription(s)"),
    ({"subscribed": {"out": f"PendingConfirmation\t{ADDRESS}\n"}}, "is not confirmed"),
    ({"subscribed": {"out": f"arn:aws:sns:{REGION}:{ACCOUNT}:another-topic:1111\t{ADDRESS}\n"}},
     "is not confirmed"),
    ({"subscribed": {"status": 255, "out": ""}}, "subscriptions could not be read"),
    ({"pending": {"out": "true\n"}}, "is not confirmed"),
    ({"pending": {"out": ""}}, "the subscription's attributes could not be read"),
    ({"pending": {"status": 255, "out": ""}}, "the subscription's attributes could not be read"),
    # Confirmed through the email's link: anyone holding an alert email can remove it.
    ({"authenticated": {"out": "false\n"}}, "was not confirmed with authentication"),
    ({"authenticated": {"out": "None\n"}}, "was not confirmed with authentication"),
    ({"authenticated": {"out": ""}}, "the subscription's attributes could not be read"),
    ({"authenticated": {"status": 255, "out": ""}}, "the subscription's attributes could not be read"),
    ({"filter": {"out": '{"severity":["high"]}\n'}}, "has a filter policy"),
    ({"filter": {"out": "{}\n"}}, "has a filter policy"),
    ({"filter": {"status": 255, "out": ""}}, "the subscription's attributes could not be read"),
    ({"topic": {"out": f"arn:aws:sns:{REGION}:{ACCOUNT}:discharge-audit-alerts\n"}},
     "not the one this script expects"),
    ({"topic": {"status": 255, "out": ""}}, "the eval topic's ARN could not be read"),
    ({"digest": {"out": "\n"}}, "the stack has no image yet"),
    ({"digest": {"out": "None\n"}}, "the stack has no image yet")])
def test_the_schedules_are_not_switched_on_while_any_alarm_is_silent_or_nobody_is_listening(
        bench, change, says):
    """Ruling 3e, and the rulings of 26 and 28 Nov 2026. The stack's alarms are the
    template's 26 BY NAME, each with its actions on and the eval topic as its one
    action; and the subscription for the stack's own AlertEmail is confirmed, WITH
    AUTHENTICATION, and unfiltered. Otherwise no change set is even made. The address
    is in no line the script prints."""
    done = bench.run("schedules.sh", ON, schedule_rules("DISABLED", "ENABLED", **change), stdin="ENABLE\n")
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert ADDRESS not in done.stdout + done.stderr
    assert not bench.did("aws", *cfn("create-change-set")) and not bench.did("aws", *cfn("execute-change-set"))


@pytest.mark.parametrize("action, typed, change, says", [
    (ON, "ENABLE\n", {"set_all": {"out": "3\n"}}, "not the two schedules and nothing else"),
    (ON, "ENABLE\n", {"set_ours": {"out": "1\n"}}, "not the two schedules and nothing else"),
    (ON, "ENABLE\n", {"set_all": {"out": "1\n"}, "set_ours": {"out": "1\n"}},
     "not the two schedules and nothing else"),
    (ON, "ENABLE\n", {"set_all": {"status": 255, "out": ""}}, "the change set could not be read"),
    (ON, "ENABLE\n", {"set_ours": {"out": ""}}, "the change set could not be read"),
    (ON, "ENABLE\n", {"wait_set": {"status": 255}}, "the change set was not created"),
    (ON, "enable\n", {}, "not confirmed"), (ON, "\n", {}, "not confirmed"), (ON, "", {}, "not confirmed"),
    (ON, "DISABLE\n", {}, "not confirmed"), (OFF, "ENABLE\n", {}, "not confirmed")])
def test_a_schedule_change_set_is_executed_only_if_it_is_the_two_schedules_and_confirmed(
        bench, action, typed, change, says):
    now, after = ("DISABLED", "ENABLED") if action is ON else ("ENABLED", "DISABLED")
    done = bench.run("schedules.sh", action, schedule_rules(now, after, **change), stdin=typed)
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert not bench.did("aws", *cfn("execute-change-set")) and bench.did("aws", *cfn("delete-change-set"))


def test_switching_off_needs_no_alarm_check_and_is_confirmed_by_what_the_schedules_say(bench):
    done = bench.run("schedules.sh", OFF, schedule_rules("ENABLED", "DISABLED"), stdin="DISABLE\n")
    assert done.returncode == 0, done.stderr
    assert not set(bench.names()) & set(ALARM_CHECKS)
    assert parameters(bench)["ScheduleState"] == "ParameterValue=DISABLED"
    done = bench.run("schedules.sh", OFF, schedule_rules("ENABLED", "ENABLED"), stdin="DISABLE\n")
    assert done.returncode == 1 and "STOP: not DISABLED" in done.stderr          # believed only if seen
    assert tells_to_switch_on(done.stderr) == []


@pytest.mark.parametrize("argv, now", [(["--account", ACCOUNT, "status"], "DISABLED"),
                                       (ON, "ENABLED"), (OFF, "DISABLED")])
def test_status_and_a_switch_to_the_state_it_is_in_change_nothing(bench, argv, now):
    done = bench.run("schedules.sh", argv, schedule_rules(now, now))
    assert done.returncode == 0, done.stderr
    assert bench.names() == ["sts_account", "sts_arn", "state_now", "digest", "run_state", "check_state"]
    assert f"schedule discharge-eval-ws7-run is {now}" in done.stdout


LIVE = {"status": ["--account", ACCOUNT, "status"], "on": ON, "off": OFF}
FORCE = ["--account", ACCOUNT, "force-off"]
RUN, CHECK = "discharge-eval-ws7-run", "discharge-eval-ws7-check"


@pytest.mark.parametrize("action, now, change, drifted", [
    # The stack says DISABLED and a live schedule is ENABLED: the dangerous way round.
    # The second line is Codex's case: the Wednesday run off, the Thursday check on.
    ("status", "DISABLED", {"run_state": {"out": "ENABLED\n"}}, [f"{RUN}(ENABLED)"]),
    ("status", "DISABLED", {"check_state": {"out": "ENABLED\n"}}, [f"{CHECK}(ENABLED)"]),
    ("off", "DISABLED", {"run_state": {"out": "ENABLED\n"}}, [f"{RUN}(ENABLED)"]),
    ("off", "DISABLED", {"check_state": {"out": "ENABLED\n"}}, [f"{CHECK}(ENABLED)"]),
    ("status", "DISABLED", {"run_state": {"out": "ENABLED\n"}, "check_state": {"out": "ENABLED\n"}},
     [f"{RUN}(ENABLED)", f"{CHECK}(ENABLED)"]),
    # The stack says ENABLED and a live schedule is DISABLED: a run that will not start.
    ("status", "ENABLED", {"run_state": {"out": "DISABLED\n"}}, [f"{RUN}(DISABLED)"]),
    ("status", "ENABLED", {"check_state": {"out": "DISABLED\n"}}, [f"{CHECK}(DISABLED)"]),
    ("on", "ENABLED", {"run_state": {"out": "DISABLED\n"}}, [f"{RUN}(DISABLED)"]),
    ("on", "ENABLED", {"check_state": {"out": "DISABLED\n"}}, [f"{CHECK}(DISABLED)"])])
def test_no_success_is_reported_while_a_live_schedule_differs_from_the_stacks_state(
        bench, action, now, change, drifted):
    """Rulings H3 and H7 (26 Nov 2026). The class: exit 0 while a live schedule's state
    differs from the stack's parameter. `status`, and a switch to the state the stack
    already says, both read the two live schedules; either one out of step is a STOP
    that NAMES each drifted schedule and points to `force-off`. NO LINE OF IT TELLS THE
    OPERATOR TO SWITCH ANYTHING ON: a path to DISABLED never enables on the way. The
    partner is the same call with both live schedules in step."""
    done = bench.run("schedules.sh", LIVE[action], schedule_rules(now, now, **change))
    assert done.returncode == 1, done.stdout
    named = one_line(done.stderr, f"STOP: not {now}, which is what the stack's ScheduleState says:")
    assert named.split(":", 2)[2].split() == drifted
    assert "Changed outside the stack." in done.stderr
    hand = [line.strip() for line in done.stderr.splitlines() if line.startswith("  infra/eval/")]
    wanted = [f"infra/eval/schedules.sh --account {ACCOUNT} force-off"]
    if now == "ENABLED":                            # then the stack is brought down to them
        wanted.append(f"infra/eval/schedules.sh --account {ACCOUNT} off")
    assert hand == wanted and tells_to_switch_on(done.stderr) == []
    assert not bench.did("aws", *cfn("create-change-set"))             # it reports; it changes nothing
    assert not bench.did("aws", "scheduler", "update-schedule")
    done = bench.run("schedules.sh", LIVE[action], schedule_rules(now, now))
    assert done.returncode == 0, done.stderr


def one_line(text: str, start: str) -> str:
    found = [line for line in text.splitlines() if line.startswith(start)]
    assert len(found) == 1, text
    return found[0]


def test_the_check_for_an_instruction_to_switch_on_finds_one():
    """The control for `tells_to_switch_on`: the instruction this script used to print."""
    old = f"  infra/eval/schedules.sh --account {ACCOUNT} on     then\n  infra/eval/schedules.sh --account {ACCOUNT} off"
    assert len(tells_to_switch_on(old)) == 1
    assert tells_to_switch_on(f"  infra/eval/schedules.sh --account {ACCOUNT} force-off\n"
                              f"  infra/eval/schedules.sh --account {ACCOUNT} off") == []
    for script in ("schedules.sh", "deploy.sh"):       # and no script holds such a line to print
        said = [line for line in (SCRIPTS / script).read_text().splitlines() if "echo" in line or "stop " in line]
        assert tells_to_switch_on("\n".join(said)) == [], script


# ---------------------------------------------------------------- force-off

def definition(name: str, state: str = "ENABLED") -> dict:
    """A live schedule as `get-schedule` gives it (invented values)."""
    return {"Arn": f"arn:aws:scheduler:{REGION}:{ACCOUNT}:schedule/discharge-eval/{name}",
            "CreationDate": "2026-11-28T10:00:00+00:00", "LastModificationDate": "2026-12-01T09:00:00+00:00",
            "Name": name, "GroupName": "discharge-eval", "State": state,
            "Description": "WS7 weekly scheduled run (ADR-011 D7).", "ActionAfterCompletion": "NONE",
            "ScheduleExpression": "cron(0 4 ? * WED *)", "ScheduleExpressionTimezone": "Europe/London",
            "FlexibleTimeWindow": {"Mode": "OFF"}, "StartDate": None, "EndDate": None, "KmsKeyArn": None,
            "Target": {"Arn": f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/discharge-eval",
                       "RoleArn": f"arn:aws:iam::{ACCOUNT}:role/discharge-eval-scheduler-role",
                       "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 3600},
                       "EcsParameters": {"TaskDefinitionArn": "arn:invented:task-definition/discharge-eval-ws7:3",
                                         "LaunchType": "FARGATE", "TaskCount": 1},
                       "Input": '{"containerOverrides":[{"name":"ws7","command":["python","x","<aws.scheduler.scheduled-time>"]}]}'}}


def written_back(given: dict) -> dict:
    """A schedule as it reads once force-off's write has landed: `given`, DISABLED, and
    a later modification time."""
    return dict(given, State="DISABLED", LastModificationDate="2026-12-02T09:00:00+00:00")


def reads(name: str, before: dict | None = None, write: dict | None = None,
          after: dict | None = None) -> dict:
    """The three whole reads force-off makes of one schedule it writes, in order: before
    the operator is asked, just before the write, and after it."""
    before = before or definition(name)
    write = write or before
    after = after or written_back(write)
    return {"seq": [{"out": json.dumps(each) + "\n"} for each in (before, write, after)]}


def force_rules(stack_says: str, run: list, check: list, /, **change) -> list:
    """`run` and `check` are what each live schedule says, read by read."""
    def whole(name: str) -> list:
        return ["scheduler", "get-schedule", "--region", REGION, "--group-name", "discharge-eval",
                "--name", name, "--output", "json"]
    rules = [dict(r) for r in GUARD_RULES] + [
        rule("run_state", "aws", live_state(RUN), seq=[{"out": v + "\n"} for v in run]),
        rule("check_state", "aws", live_state(CHECK), seq=[{"out": v + "\n"} for v in check]),
        rule("get_run", "aws", whole(RUN), **reads(RUN)),
        rule("get_check", "aws", whole(CHECK), **reads(CHECK)),
        rule("update", "aws", ["scheduler", "update-schedule", "--region", REGION, "--cli-input-json", ANY],
             do="input"),
        rule("state_now", "aws", stack("Stacks[0]." + STATE_QUERY), stack_says),
    ]
    assert set(change) <= {r["name"] for r in rules}, change
    for r in rules:
        r.update(change.get(r["name"], {}))
    return rules


def as_written(name: str, given: dict | None = None) -> dict:
    """What force-off must write for `name`: the definition, the three fields the
    service sets and the empty ones left out, and State DISABLED. Nothing else differs."""
    want = {k: v for k, v in (given or definition(name)).items()
            if k not in ("Arn", "CreationDate", "LastModificationDate") and v is not None}
    return dict(want, State="DISABLED")


def test_force_off_disables_the_one_live_schedule_that_is_on_and_enables_nothing(bench):
    """Codex's case, to the end: the stack and the Wednesday run are DISABLED and the
    Thursday check is ENABLED. `status` stops and points here. force-off writes the
    check back with State DISABLED and its definition otherwise unchanged, does not
    touch the run or the stack, reads both again, and only then reports success."""
    done = bench.run("schedules.sh", FORCE,
                     force_rules("DISABLED", ["DISABLED", "DISABLED"], ["ENABLED", "DISABLED"]), stdin=YES)
    assert done.returncode == 0, done.stderr
    # Three whole reads of the one it writes: before the operator is asked, just before
    # the write, and after it.
    assert bench.names() == ["sts_account", "sts_arn", "run_state", "check_state", "get_check",
                             "get_check", "update", "get_check", "run_state", "check_state", "state_now"]
    assert "WARNING" not in done.stderr
    written = [c["input"] for c in bench.did("aws", "scheduler", "update-schedule")]
    assert written == [as_written(CHECK)]
    assert written[0]["Target"] == definition(CHECK)["Target"]          # the task, the role, the input
    assert not bench.did("aws", "cloudformation", "--region", REGION, "create-change-set")
    assert "force-off: both live eval schedules are DISABLED." in done.stdout
    assert done.stdout.splitlines()[-1] == "The stack's ScheduleState is DISABLED too: nothing more to do."
    assert tells_to_switch_on(done.stdout + done.stderr) == []
    assert list(bench.work.glob("ws7-force-off.*")) == []


def test_force_off_writes_both_when_both_are_on_and_says_to_bring_the_stack_into_line(bench):
    done = bench.run("schedules.sh", FORCE,
                     force_rules("ENABLED", ["ENABLED", "DISABLED"], ["ENABLED", "DISABLED"]), stdin=YES)
    assert done.returncode == 0, done.stderr
    assert [c["input"] for c in bench.did("aws", "scheduler", "update-schedule")] == \
        [as_written(RUN), as_written(CHECK)]
    assert all(c["input"]["State"] == "DISABLED" for c in bench.did("aws", "scheduler", "update-schedule"))
    assert done.stdout.splitlines()[-1] == f"  infra/eval/schedules.sh --account {ACCOUNT} off"
    assert tells_to_switch_on(done.stdout + done.stderr) == []


def test_force_off_with_nothing_on_writes_nothing_and_asks_nothing(bench):
    done = bench.run("schedules.sh", FORCE, force_rules("DISABLED", ["DISABLED"], ["DISABLED"]), stdin="")
    assert done.returncode == 0, done.stderr
    assert not bench.did("aws", "scheduler", "update-schedule") and "Type the stack name" not in done.stdout


@pytest.mark.parametrize("run, check, left", [
    (["ENABLED", "ENABLED"], ["DISABLED"], f"{RUN}(ENABLED)"),          # the write did not take
    (["DISABLED", "ENABLED"], ["ENABLED", "DISABLED"], f"{RUN}(ENABLED)"),   # switched on meanwhile
    (["ENABLED", "DISABLED"], ["ENABLED", "ENABLED"], f"{CHECK}(ENABLED)")])
def test_force_off_is_a_success_only_if_both_schedules_read_disabled_afterwards(bench, run, check, left):
    done = bench.run("schedules.sh", FORCE, force_rules("DISABLED", run, check), stdin=YES)
    assert done.returncode == 1 and f"STOP: still not DISABLED: {left}" in done.stderr, done.stderr
    assert "force-off: both live eval schedules are DISABLED." not in done.stdout


@pytest.mark.parametrize("typed", ["", "\n", "yes\n", "DISABLE\n", "discharge-eval \n", "discharge-audit\n"])
def test_force_off_writes_nothing_unless_the_stack_name_is_typed(bench, typed):
    done = bench.run("schedules.sh", FORCE, force_rules("DISABLED", ["ENABLED"], ["ENABLED"]), stdin=typed)
    assert done.returncode == 1 and "not confirmed. Nothing was changed." in done.stderr
    assert not bench.did("aws", "scheduler", "update-schedule")
    # Each was read whole once, before the question, and not again.
    assert bench.names().count("get_run") == 1 == bench.names().count("get_check")


@pytest.mark.parametrize("env, change, account", [
    ({}, {"sts_account": {"out": "999999999999\n"}}, ACCOUNT),
    ({"AWS_REGION": "us-east-1"}, {}, ACCOUNT),
    ({"AWS_ENDPOINT_URL_SCHEDULER": "http://127.0.0.1:9"}, {}, ACCOUNT),
    ({}, {}, "")])
def test_force_off_is_behind_the_guard(bench, env, change, account):
    done = bench.run("schedules.sh", ["--account", account, "force-off"],
                     force_rules("DISABLED", ["ENABLED"], ["ENABLED"], **change), stdin=YES, env=env)
    assert done.returncode == 1 and "the identity and region check failed" in done.stderr
    assert not bench.did("aws", "scheduler")


@pytest.mark.parametrize("change, says", [
    ({"run_state": {"seq": [{"status": 255, "out": ""}]}}, "could not be read. Nothing was changed."),
    ({"run_state": {"seq": [{"out": "PAUSED\n"}]}}, "neither ENABLED nor DISABLED. Nothing was changed."),
    # The whole read made before the operator is asked.
    ({"get_run": {"seq": [{"status": 255, "out": ""}]}}, "could not be read. Nothing was changed."),
    ({"get_run": {"seq": [{"out": "not json\n"}, {"out": json.dumps(definition(RUN))}]}},
     "could not be copied. It was not changed."),
    # The whole read made just before the write.
    ({"get_run": {"seq": [{"out": json.dumps(definition(RUN))}, {"status": 255, "out": ""}]}},
     "could not be read. It was not changed."),
    ({"get_run": {"seq": [{"out": json.dumps(definition(RUN))}, {"out": "not json\n"}]}},
     "could not be copied. It was not changed."),
    # The whole definition says something else than the state that was read: not written.
    ({"get_run": {"seq": [{"out": json.dumps(definition(RUN))},
                          {"out": json.dumps(definition(RUN, "DISABLED"))}]}},
     "could not be copied. It was not changed."),
    ({"get_run": {"seq": [{"out": json.dumps(definition(RUN))}, {"out": json.dumps(definition(CHECK))}]}},
     "could not be copied. It was not changed."),
    ({"update": {"status": 255}}, "could not be written")])
def test_force_off_stops_at_the_first_thing_it_cannot_read_or_write(bench, change, says):
    done = bench.run("schedules.sh", FORCE,
                     force_rules("DISABLED", ["ENABLED", "DISABLED"], ["DISABLED"], **change), stdin=YES)
    assert done.returncode == 1 and says in done.stderr, done.stderr
    if "update" not in change:
        assert not bench.did("aws", "scheduler", "update-schedule")


def moved_target(name: str, revision: int) -> dict:
    """The schedule with another task definition revision, as a stack update leaves it."""
    given = definition(name)
    target = dict(given["Target"], EcsParameters=dict(
        given["Target"]["EcsParameters"],
        TaskDefinitionArn=f"arn:invented:task-definition/discharge-eval-ws7:{revision}"))
    return dict(given, Target=target, LastModificationDate=f"2026-12-01T09:0{revision}:00+00:00")


def test_force_off_writes_from_the_read_made_just_before_the_write_and_says_if_it_moved(bench):
    """The author's rulings, 27 and 28 Nov 2026. The class: a read, then a write with no
    condition. A stack update that lands between force-off's first read and its write
    changes the schedule's target; a write built from the first read would undo it.
    So the write is built from a read made JUST BEFORE it, and a definition that
    differs between the two reads is said, with the schedule still switched off."""
    newer = moved_target(RUN, 4)
    done = bench.run("schedules.sh", FORCE,
                     force_rules("DISABLED", ["ENABLED", "DISABLED"], ["DISABLED"],
                                 get_run=reads(RUN, write=newer)), stdin=YES)
    assert done.returncode == 0, done.stderr
    written = [c["input"] for c in bench.did("aws", "scheduler", "update-schedule")]
    assert written == [as_written(RUN, newer)] and written != [as_written(RUN)]
    assert written[0]["Target"]["EcsParameters"]["TaskDefinitionArn"].endswith(":4")
    warned = one_line(done.stderr, "WARNING: a definition changed while this script ran:")
    assert warned.endswith(f": {RUN}(before-the-write).")
    assert "re-apply the" in done.stderr and "infra/eval/deploy.sh" in done.stderr
    assert "force-off: both live eval schedules are DISABLED." in done.stdout
    assert tells_to_switch_on(done.stdout + done.stderr) == []


@pytest.mark.parametrize("after, label", [
    (written_back(moved_target(RUN, 5)), "after-the-write"),
    ({"status": 255, "out": ""}, "could-not-be-read-after-the-write"),
    ({"out": "not json\n"}, "after-the-write")])
def test_force_off_says_when_what_is_there_after_its_write_is_not_what_it_wrote(bench, after, label):
    """The other side of the same gap: another writer after this one. The State is judged
    from its own read (both DISABLED here); the definition having moved is said."""
    seq = reads(RUN)["seq"][:2] + [after if "out" in after or "status" in after
                                   else {"out": json.dumps(after) + "\n"}]
    done = bench.run("schedules.sh", FORCE,
                     force_rules("DISABLED", ["ENABLED", "DISABLED"], ["DISABLED"], get_run={"seq": seq}),
                     stdin=YES)
    assert done.returncode == 0, done.stderr
    warned = one_line(done.stderr, "WARNING: a definition changed while this script ran:")
    assert warned.endswith(f": {RUN}({label}).")
    assert [c["input"] for c in bench.did("aws", "scheduler", "update-schedule")] == [as_written(RUN)]


def test_force_off_writes_the_name_and_the_group_it_asked_for_not_the_ones_a_reply_carried(bench):
    """The author's ruling, 27 Nov 2026. The class: writing back an identifier the service
    returned. A reply that carries another group is written to the group this script
    asked for; a reply that carries another NAME is not copied at all (above)."""
    elsewhere = dict(definition(RUN), GroupName="another-group")
    done = bench.run("schedules.sh", FORCE,
                     force_rules("DISABLED", ["ENABLED", "DISABLED"], ["DISABLED"],
                                 get_run=reads(RUN, before=elsewhere, after=written_back(definition(RUN)))),
                     stdin=YES)
    assert done.returncode == 0, done.stderr
    written = [c["input"] for c in bench.did("aws", "scheduler", "update-schedule")]
    assert written == [as_written(RUN)]
    assert written[0]["GroupName"] == "discharge-eval" and written[0]["Name"] == RUN
    script = (SCRIPTS / "schedules.sh").read_text()
    assert 'want["Name"], want["GroupName"] = sys.argv[3], sys.argv[4]\n' in script


@pytest.mark.parametrize("change", [{"run_state": {"status": 255, "out": ""}},
                                    {"check_state": {"out": ""}}])
def test_a_live_schedule_that_cannot_be_read_is_not_a_success(bench, change):
    done = bench.run("schedules.sh", LIVE["status"], schedule_rules("DISABLED", "DISABLED", **change))
    assert done.returncode == 1 and "could not be read" in done.stderr


def test_only_schedules_sh_can_set_the_schedules_state():
    setters = [s.name for s in sorted(SCRIPTS.glob("*.sh"))
               if "ParameterKey=ScheduleState,ParameterValue=$WANT" in s.read_text()]
    assert setters == ["schedules.sh"]
    for script in SCRIPTS.glob("*.sh"):
        text = script.read_text()
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        # The one direct write to a schedule is force-off's, and what it writes is DISABLED.
        assert code.count("update-schedule") == (1 if script.name == "schedules.sh" else 0), script.name
        # ONE create-schedule in the whole folder: set-up check C2's one-off schedule (the
        # author's ruling 6, 28 Nov 2026). tests/test_eval_checks.py holds what it may create.
        # That script alone may delete, and only the schedule it made.
        c2 = script.name == "setup-check-c2.sh"
        assert code.count("create-schedule") == (1 if c2 else 0), script.name
        # (one call, in its clean-up, and the same command printed for the author from ONE place,
        # behind the guard: Codex's review of PR #13, finding 2)
        assert code.count("aws scheduler delete-schedule") == (2 if c2 else 0), script.name
        assert code.count("ws7_guard \\${ACCOUNT} && aws scheduler delete-schedule") == (1 if c2 else 0)
        if not c2:
            assert "delete-schedule" not in code, script.name
        assert "disable-alarm-actions" not in text and "set-alarm-state" not in text, script.name
    force = (SCRIPTS / "schedules.sh").read_text()
    assert 'want["State"] = "DISABLED"' in force and '"ENABLED"' in force.split("python3 -c")[1].split("' \"$TMP")[0]
    assert force.count('want["State"]') == 1


# ========================================================= every guarded call ==

@pytest.mark.parametrize("script", ["push-image.sh", "deploy.sh", "schedules.sh"])
def test_every_aws_call_is_made_with_configured_endpoints_ignored(bench, script):
    """Ruling H2 (26 Nov 2026). The class: any configured endpoint. A variable is refused
    by the guard (the identity test above). An `endpoint_url` in a profile cannot be
    seen from a variable, so the guard tells the AWS CLI to ignore every configured
    endpoint BEFORE its first call, and that stays set for every call after it: here,
    for a whole run of each script, with the caller's own setting saying the opposite."""
    contrary = {"AWS_IGNORE_CONFIGURED_ENDPOINT_URLS": "false"}
    if script == "push-image.sh":
        c = make_remote(bench)["tip"]
        done = bench.run(script, ["--account", ACCOUNT, "--commit", c], push_rules(c), env=contrary)
    elif script == "deploy.sh":
        done = bench.run(script, LATER + ["--image-digest", IMAGE], deploy_rules(True), stdin=YES,
                         env=contrary)
    else:
        done = bench.run(script, ON, schedule_rules("DISABLED", "ENABLED"), stdin="ENABLE\n", env=contrary)
    assert done.returncode == 0, done.stderr
    calls = bench.did("aws")
    assert len(calls) >= 4 and calls[0]["args"][:2] == ["sts", "get-caller-identity"]
    assert [c["ignores_endpoints"] for c in calls] == ["true"] * len(calls)


# ===================================================== docker's own output ==

DOCKERS_DIGEST = "sha256:" + "ef" * 32


def test_what_docker_push_prints_is_never_shown_as_a_result(bench):
    """The author's ruling, 26 Nov 2026 (a follow-up from Codex's review of PR #11). The
    class: output that looks like a result before the script has given its verdict.
    `docker push` prints a digest, and the comparison with the image ID comes after.
    On a success none of Docker's lines is shown; when ECR's digest is not the image
    ID, none either; on a failure the last lines are shown, each marked."""
    c = make_remote(bench)["tip"]
    noise = f"The push refers to repository [{URI}]\nlatest: digest: {DOCKERS_DIGEST} size: 1234\n"
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c, push={"out": noise}))
    assert done.returncode == 0, done.stderr
    assert DOCKERS_DIGEST not in done.stdout + done.stderr and "The push refers" not in done.stdout
    assert [line for line in done.stdout.splitlines() if line.startswith("digest ")] == \
        [f"digest {IMAGE}   (the ImageDigest for infra/eval/deploy.sh)"]
    assert "NOTHING DOCKER PRINTS IS A RESULT" in done.stdout
    assert done.stdout.index("NOTHING DOCKER PRINTS IS A RESULT") < done.stdout.index("push: built image")

    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c],
                     push_rules(c, push={"out": noise}, pushed={"out": DOCKERS_DIGEST + "\n"}))
    assert done.returncode == 1 and "DO NOT DEPLOY IT" in done.stderr
    assert DOCKERS_DIGEST not in done.stdout + done.stderr           # not Docker's, and not ECR's

    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c],
                     push_rules(c, push={"out": noise, "status": 1}))
    assert done.returncode == 1 and "the push failed" in done.stderr and "PUSHED" not in done.stdout
    shown = [line for line in (done.stdout + done.stderr).splitlines() if DOCKERS_DIGEST in line]
    assert shown == [f"docker: latest: digest: {DOCKERS_DIGEST} size: 1234"]
    assert done.stderr.index("NOT A RESULT") < done.stderr.index(shown[0])
    script = (SCRIPTS / "push-image.sh").read_text()
    assert 'docker push "$URI:$TAG" >"$PUSH_OUT" 2>&1' in script and script.count('docker push "') == 1


# ============================================================ shell tracing ==

SENTINEL = "SENTINEL-" + "7" * 30
SECRETS = {"AWS_SECRET_ACCESS_KEY": SENTINEL, "AWS_SESSION_TOKEN": SENTINEL + "-token",
           "SOMETHING_ELSE_PRIVATE": "a first line\n" + SENTINEL + " on a second line"}


@pytest.mark.parametrize("script", ["push-image.sh", "deploy.sh", "schedules.sh"])
def test_no_value_of_the_environment_is_printed_when_the_shell_traces(bench, script):
    """Codex's re-check of PR #11 (26 Nov 2026). The class: a secret held in a shell
    variable. With tracing on, bash prints every assignment with its value, and the
    guard used to read `all=$(env)`: every exported value, credentials included. Now
    it reads the variables' NAMES, inside a pipe, and nothing of the environment is
    ever assigned. A whole run of each script, traced, with a sentinel in three
    variables (one of them on the second line of a value): it is in no line.

    The control is the old form, in the same shell and the same environment."""
    old = subprocess.run(["/bin/bash", "-x", "-c", "all=$(env); : read"], capture_output=True, text=True,
                         env=bench.environment(SECRETS))
    assert SENTINEL in old.stderr                                      # the control: it WAS printed
    if script == "push-image.sh":
        c = make_remote(bench)["tip"]
        done = bench.run(script, ["--account", ACCOUNT, "--commit", c], push_rules(c), env=SECRETS, trace=True)
    elif script == "deploy.sh":
        done = bench.run(script, LATER + ["--image-digest", IMAGE], deploy_rules(True), stdin=YES,
                         env=SECRETS, trace=True)
    else:
        done = bench.run(script, ON, schedule_rules("DISABLED", "ENABLED"), stdin="ENABLE\n",
                         env=SECRETS, trace=True)
    assert done.returncode == 0, done.stderr[-2000:]
    assert "+ env\n" in done.stderr and "++ aws sts get-caller-identity" in done.stderr   # it did trace
    assert SENTINEL not in done.stdout + done.stderr
    guard = (SCRIPTS / "guard.sh").read_text()
    code = "\n".join(line for line in guard.splitlines() if not line.lstrip().startswith("#"))
    assert "$(env)" not in code and "`env`" not in code and "printenv" not in code
    assert code.count("env |") == 1


@pytest.mark.parametrize("change, says", [
    ({"AWS_ENDPOINT_URL_STS": "x"}, "AWS_ENDPOINT_URL... is set"),
    # A line of a value that itself begins with the name: a STOP too. It fails closed.
    ({"NOTE": "first\nAWS_ENDPOINT_URL_looks_like_a_name"}, "AWS_ENDPOINT_URL... is set")])
def test_the_endpoint_check_reads_names_and_still_refuses(bench, change, says):
    done = bench.run("schedules.sh", ["--account", ACCOUNT, "status"],
                     schedule_rules("DISABLED", "DISABLED"), env=change)
    assert done.returncode == 1 and says in done.stderr and not bench.did("aws")
    # The environment cannot be listed (no `env` or `awk` to be found): a STOP, not a pass.
    empty = bench.tmp / "no-tools"
    empty.mkdir(exist_ok=True)
    for tool in ("dirname", "sort"):                  # what the script needs before the guard
        os.symlink(shutil.which(tool), empty / tool)
    done = bench.run("schedules.sh", ["--account", ACCOUNT, "status"],
                     schedule_rules("DISABLED", "DISABLED"), env={"PATH": f"{bench.bin}:{empty}"})
    assert done.returncode == 1 and "the environment could not be read. Nothing was done." in done.stderr
    assert not bench.did("aws")


# ================================================================ the locale ==
#
# THE CLASS (found on the deploy day, 28 Nov 2026): any pattern, length or tool whose
# answer depends on the caller's locale. In a UTF-8 locale, bash 3.2 (macOS's /bin/bash)
# compares a bracket range by collation order. Every other test in this file runs the
# scripts with LC_ALL=C, as CI does, so none of them could see it. The tests below run
# them in the operator's own kind of locale.

EXECUTABLES = ("deploy.sh", "push-image.sh", "schedules.sh", "setup-check-c2.sh", "setup-check.sh")
# The set-up check scripts (30 Nov 2026) check the `.` of locale.sh as well as the call.
CHECKS_THE_SOURCE = ("setup-check-c2.sh", "setup-check.sh")
SOURCED = ("check5.sh", "guard.sh", "locale.sh")
LOCALE_LINE = "LC_ALL=C; export LC_ALL"
SELFTEST_STOP = "STOP: this shell does not match patterns as this script needs"
# A range inside a pattern's brackets: `[0-9]`, `[!\ -~]`. Not a test's brackets, `[ a -eq b ]`.
A_RANGE = re.compile(r"\[(?! )!?[^\]\n\[]*[^\]\n\[!]-[^\]\n\[]+\]")
BARE_PATTERNS = """
plain() { case "$1" in *[!\\ -~]*) echo "not-plain" ;; *) echo "plain" ;; esac; }
hex() { case "$1" in ""|*[!0-9a-f]*) echo "not-hex" ;; *) echo "hex" ;; esac; }
plain "tests/test_eval_scripts.py"; plain 'a$1'; hex "ABCDE"; hex "abcdef0123456789"
"""
NOT_SHOWN_HERE = ("this /bin/bash compares a bracket range by code point in a UTF-8 locale, as bash 5 "
                  "does, so the hazard cannot be shown here. It is shown on macOS's /bin/bash 3.2, "
                  "which is where the scripts are run.")


def code_lines(text: str) -> list:
    return [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def utf8_locale() -> str | None:
    listed = subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split()
    return next((name for name in ("en_GB.UTF-8", "en_US.UTF-8", "C.UTF-8") if name in listed), None)


CALLERS = {"LANG alone": lambda name: {"LC_ALL": None, "LANG": name},
           "LC_ALL exported": lambda name: {"LC_ALL": name, "LANG": name}}


@pytest.fixture(params=list(CALLERS))
def utf8(request, bench) -> dict:
    """The caller's environment in a UTF-8 locale, set each of the two ways a shell sets
    one. THE CONTROL DECIDES THE SKIP: the bare patterns must first give the wrong
    answer in this shell and this locale. Where they do not, there is nothing to show."""
    name = utf8_locale()
    if name is None:
        pytest.skip("no UTF-8 locale is installed here")
    env = CALLERS[request.param](name)
    bare = subprocess.run(["/bin/bash", "-c", BARE_PATTERNS], capture_output=True, text=True,
                          env=bench.environment(env))
    if bare.stdout.split() != ["not-plain", "not-plain", "hex", "hex"]:
        pytest.skip(NOT_SHOWN_HERE)
    return env


def test_the_range_detector_finds_a_range_and_only_a_range():
    """The control for the static tests below."""
    for held in ("''|*[!0-9]*) x ;;", r"*[!\ -~]*|\"*)", "[0-9a-f]) return 1 ;;", "*[0-9]\\ passed*) ;;"):
        assert A_RANGE.search(held), held
    for free in ('[ "$found" -eq 3 ]', "''|*[!0123456789]*) x ;;", "[Rr][Uu][Nn][Ss])",
                 '"${PARAMS[@]}"', '[ -n "${3:-}" ]', "grep '^[<>]'"):
        assert not A_RANGE.search(free), free


def test_every_executable_script_sets_the_c_locale_before_anything_else():
    """The fix, held statically. In each executable script the first statement after
    `set -u` is the C locale, assigned AND exported; then the self-test is sourced
    and CALLED, with the call checked; and nothing but an assignment comes between.
    So no pattern of the script's own, and no tool it starts, runs in the caller's
    locale. No script sets any other locale variable."""
    scripts = sorted(SCRIPTS.glob("*.sh"))
    assert sorted(s.name for s in scripts if os.access(s, os.X_OK)) == sorted(EXECUTABLES)
    assert sorted(s.name for s in scripts if not os.access(s, os.X_OK)) == sorted(SOURCED)
    for name in EXECUTABLES:
        code = code_lines((SCRIPTS / name).read_text())
        assert code[:2] == ["set -u", LOCALE_LINE], (name, code[:3])
        called = [i for i, line in enumerate(code) if line.startswith("ws7_locale_selftest || {")]
        assert len(called) == 1 and code[called[0]].rstrip().endswith("exit 1; }"), name
        assert SELFTEST_STOP in code[called[0]] and ">&2" in code[called[0]]
        between = code[2:called[0]]
        if name in CHECKS_THE_SOURCE:
            assert between[-1].startswith('. "$HERE/locale.sh" 2>/dev/null || { echo "STOP: infra/eval/locale.sh could not be read.')
            assert between[-1].rstrip().endswith("exit 1; }")
        else:
            assert between[-1] == '. "$HERE/locale.sh"', (name, between)
        for line in between[:-1]:
            assert re.fullmatch(r"[A-Z_]+=\S.*", line) and not A_RANGE.search(line), (name, line)
        assert not any(A_RANGE.search(line) for line in code[:called[0]]), name
        assert "\n".join(code).count(LOCALE_LINE) == 1
        others = re.findall(r"\b(LANG|LANGUAGE|LC_[A-Z]+)=(\S*)", "\n".join(code))
        # push-image.sh gives git the same locale by name, inside `env -i`.
        assert others == [("LC_ALL", "C;")] + ([("LC_ALL", "C")] if name == "push-image.sh" else []), name


def test_a_sourced_file_runs_no_pattern_of_its_own_and_the_guard_has_no_range_at_all():
    """A sourced file is read before or after the locale line, and guard.sh is also
    sourced into the operator's zsh, whose locale it must not change. So: no sourced
    file does anything at its top level but assign and define; and guard.sh, which
    runs in a locale it did not choose, has NO RANGE in any pattern: its digits are
    written out. (locale.sh and check5.sh hold ranges inside functions that are
    called only after the C locale is set: check 5's own script sets it itself.)"""
    for name in SOURCED:
        text = (SCRIPTS / name).read_text()
        body = re.sub(r"^CHECK5_SCRIPT='[^']*'$", "CHECK5_SCRIPT=text", text, flags=re.M)
        body = re.sub(r'^([A-Z0-9_]+)="[^"]*"$', r"\1=text", body, flags=re.M)
        depth, top = 0, []
        for line in code_lines(body):
            if depth == 0 and re.fullmatch(r"[a-z0-9_]+\(\) \{.*", line):
                depth = 1
                continue
            if depth and line == "}":
                depth = 0
                continue
            if depth == 0:
                top.append(line)
        assert all(re.fullmatch(r"[A-Z0-9_]+=\S*", line) for line in top), (name, top)
        assert bool(top) is (name != "locale.sh"), (name, top)
    guard = "\n".join(code_lines((SCRIPTS / "guard.sh").read_text()))
    assert A_RANGE.findall(guard) == []
    assert "''|*[!0123456789]*) echo" in guard
    assert "LC_ALL=C awk" in guard and not re.search(r"^\s*(export )?(LC_ALL|LANG)=", guard, re.M)
    # Every range in the folder, by file: none where the locale is not the script's own.
    ranged = {s.name for s in SCRIPTS.glob("*.sh") if A_RANGE.search("\n".join(code_lines(s.read_text())))}
    assert ranged == {"check5.sh", "deploy.sh", "locale.sh", "push-image.sh", "setup-check.sh"}
    check5 = (SCRIPTS / "check5.sh").read_text()
    assert check5.index("LC_ALL=C; export LC_ALL") < check5.index("plain() {")


@pytest.mark.parametrize("script, argv", [
    ("push-image.sh", ["--check-only", "--commit", "0" * 40]),
    ("deploy.sh", LATER), ("schedules.sh", ["--account", ACCOUNT, "status"])])
def test_a_script_stops_at_once_when_the_self_test_cannot_be_run(bench, script, argv):
    """In bash a failed `.` does not stop a script. So it is the CALL that is checked:
    with locale.sh missing the function is not found, the call fails, and the script
    stops before its first pattern and before any call to anything."""
    (bench.repo / "infra" / "eval" / "locale.sh").unlink()
    done = bench.run(script, argv, [], allow_unplanned=True)
    assert done.returncode == 1 and SELFTEST_STOP in done.stderr, done.stderr
    assert "Nothing was done." in done.stderr and bench.calls == []


def test_what_bash_does_with_a_range_in_a_utf8_locale_and_what_the_scripts_line_changes(utf8, bench):
    """The control for the whole section, and the probe of the deploy day. In this shell
    and this locale the bare patterns are WRONG: a plain path "is not plain ASCII"
    (rehearsal 1's false STOP), and upper-case A to E "is lower-case hex". With the
    scripts' own first line in front, in the SAME shell, they are right. So the form
    chosen changes the shell's own matching. Setting LC_COLLATE or LANG instead does
    not, when the caller exports LC_ALL."""
    env = bench.environment(utf8)

    def answers(first_line: str) -> list:
        done = subprocess.run(["/bin/bash", "-c", first_line + BARE_PATTERNS], capture_output=True,
                              text=True, env=env)
        assert done.returncode == 0, done.stderr
        return done.stdout.split()
    assert answers("") == ["not-plain", "not-plain", "hex", "hex"]              # wrong, twice over
    assert answers(LOCALE_LINE) == ["plain", "plain", "not-hex", "hex"]         # right
    if utf8.get("LC_ALL"):                                                      # the caller exports LC_ALL
        assert answers("LC_COLLATE=C; LANG=C; export LC_COLLATE LANG") == ["not-plain", "not-plain", "hex", "hex"]
    # And every child gets the same locale.
    child = subprocess.run(["/bin/bash", "-c", LOCALE_LINE + "\nenv | grep '^LC_ALL='"], capture_output=True,
                           text=True, env=env)
    assert child.stdout.split() == ["LC_ALL=C"]
    selftest = (SCRIPTS / "locale.sh").read_text()
    for first_line, status in (("", 1), (LOCALE_LINE, 0)):
        done = subprocess.run(["/bin/bash", "-c", first_line + "\n" + selftest + "\nws7_locale_selftest"],
                              capture_output=True, text=True, env=env)
        assert done.returncode == status, (first_line, done.stderr)


def test_a_push_passes_in_a_utf8_locale(utf8, bench):
    """Rehearsal 1 of the deploy day, put right: the same push, in the operator's own
    kind of locale, with no LC_ALL=C in front. Every tracked path is exported."""
    c = make_remote(bench)["tip"]
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", c], push_rules(c), env=utf8)
    assert done.returncode == 0, done.stderr
    assert bench.did("docker", "build")[0]["context"] == IMAGE_FILES
    assert done.stdout.splitlines()[-1] == f"digest {IMAGE}   (the ImageDigest for infra/eval/deploy.sh)"
    # git is given the C locale by name, and so is every other child.
    assert all("LC_ALL" in call["environment"] for call in bench.did("git"))


PUSH_IN_UTF8 = {
    # line 75: an upper-case commit. Bare, the range takes A to E and the script goes on.
    "an upper-case commit": (lambda made: "ABCDE" * 8, {}, None, "--commit must be the full 40-character commit"),
    # line 157: a name that is not plain ASCII is still refused.
    "a path that is not ascii": (lambda made: made["tip"], {}, _a_name_that_is_not_ascii, "is not plain ASCII"),
    # line 224: an image ID in upper-case hex.
    "an upper-case image id": (lambda made: made["tip"],
                               {"inspect_local": {"out": "sha256:" + "ABCDE" * 12 + "ABCD\n"}}, None,
                               "is not a sha256 digest"),
    # line 246: a summary with no count of passes.
    "no count of passes": (lambda made: made["tip"], {"tests": {"out": "no tests ran in 0.01s\n"}}, None,
                           "check 3"),
}


@pytest.mark.parametrize("case", list(PUSH_IN_UTF8))
def test_each_pattern_of_the_push_script_refuses_in_a_utf8_locale_what_it_refuses_in_c(utf8, bench, case):
    commit, change, tree, says = PUSH_IN_UTF8[case]
    made = make_remote(bench, tree)
    done = bench.run("push-image.sh", ["--account", ACCOUNT, "--commit", commit(made)],
                     push_rules(made["tip"], **change), env=utf8)
    assert done.returncode == 1 and says in done.stderr, done.stderr
    nothing_reached_the_registry(bench)
    if case == "an upper-case commit":
        assert bench.calls == []                                      # refused before anything


def test_deploy_and_schedules_judge_their_values_in_a_utf8_locale_as_in_c(utf8, bench):
    """deploy.sh lines 81 and 258, the guard's line 29, and a whole switch on."""
    done = bench.run("deploy.sh", LATER + ["--image-digest", "sha256:" + "ABCDE" * 12 + "ABCD"],
                     deploy_rules(True), stdin=YES, env=utf8)
    assert done.returncode == 1 and "--image-digest must be sha256: and 64 hex characters" in done.stderr
    assert bench.calls == []
    done = bench.run("deploy.sh", LATER + ["--image-digest", IMAGE],
                     deploy_rules(True, set_created={"out": "٣\n"}), stdin=YES, env=utf8)
    assert done.returncode == 1 and "new schedules could not be read" in done.stderr
    done = bench.run("deploy.sh", LATER + ["--image-digest", IMAGE], deploy_rules(True), stdin=YES, env=utf8)
    assert done.returncode == 0, done.stderr
    for account in ("00000000000٣", "１２３４５６７８９０１２", "00000000000²"):
        done = bench.run("schedules.sh", ["--account", account, "status"],
                         schedule_rules("DISABLED", "DISABLED"), env=utf8)
        assert done.returncode == 1 and "give the 12-digit AWS account" in done.stderr and not bench.did("aws")
    done = bench.run("schedules.sh", ON, schedule_rules("DISABLED", "ENABLED"), stdin="ENABLE\n", env=utf8)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("script, argv", [
    ("push-image.sh", ["--check-only", "--commit", "0" * 40]),
    ("deploy.sh", LATER), ("schedules.sh", ["--account", ACCOUNT, "status"])])
def test_the_self_test_stops_a_script_whose_locale_did_not_take(utf8, bench, script, argv):
    """The self-test's own control. A copy of the script WITHOUT its locale line, in a
    UTF-8 locale: the self-test fails, and the script stops before its first pattern
    and before any call. With the line, the same script in the same locale goes on."""
    path = bench.repo / "infra" / "eval" / script
    whole = path.read_text()
    assert whole.count(LOCALE_LINE + "\n") == 1
    path.write_text(whole.replace(LOCALE_LINE + "\n", ""))
    done = bench.run(script, argv, [], env=utf8, allow_unplanned=True)
    assert done.returncode == 1 and SELFTEST_STOP in done.stderr and bench.calls == []
    path.write_text(whole)
    done = bench.run(script, argv, [], env=utf8, allow_unplanned=True)
    assert SELFTEST_STOP not in done.stderr and bench.calls                    # it went on, to its first call


# --------------------------------------------------------- the guard, in zsh

def zsh_guard(bench: Bench, account: str, env: dict | None = None, trace: bool = False):
    """`ws7_guard` as a runbook block calls it: sourced into zsh, with the stubs first
    on PATH. Prints the function's status, and the shell's locale variables after it."""
    zsh = shutil.which("zsh")
    if zsh is None:
        pytest.skip("zsh is not installed here; the runbook's blocks are for the author's Mac")
    bench.plan.write_text(json.dumps(GUARD_RULES))
    if bench.log.exists():
        bench.log.unlink()
    block = (f'source {bench.repo}/infra/eval/guard.sh; ws7_guard "$1"; print -r -- "status $?"; '
             'print -r -- "after: LC_ALL=[${LC_ALL-unset}] LANG=[${LANG-unset}]"')
    done = subprocess.run([zsh, "-f", *(["-x"] if trace else []), "-c", block, "zsh", account],
                          capture_output=True, text=True, timeout=RUN_LIMIT_S, env=bench.environment(env),
                          cwd=str(bench.tmp))
    bench.calls = [json.loads(line) for line in bench.log.read_text().splitlines()] if bench.log.exists() else []
    return done


def test_the_guard_in_zsh_in_a_utf8_locale_takes_twelve_ascii_digits_and_changes_no_locale(bench):
    """guard.sh is sourced into the operator's zsh by every runbook block. It runs in
    the locale that shell has, and leaves it as it found it."""
    name = utf8_locale()
    if name is None:
        pytest.skip("no UTF-8 locale is installed here")
    env = {"LC_ALL": None, "LANG": name}
    done = zsh_guard(bench, ACCOUNT, env)
    assert f"guard: account {ACCOUNT}, region {REGION}, as arn:aws:iam::{ACCOUNT}:user/invented" in done.stdout
    assert "status 0" in done.stdout and f"after: LC_ALL=[unset] LANG=[{name}]" in done.stdout
    assert [c["rule"] for c in bench.calls] == ["sts_account", "sts_arn"]
    for account in ("00000000000٣", "１２３４５６７８９０１２", "00000000000²", "0000000000000", "", "0000 0000000"):
        done = zsh_guard(bench, account, env)
        assert "status 1" in done.stdout and "give the 12-digit AWS account" in done.stderr, account
        assert bench.calls == []
    for extra in ({"AWS_ENDPOINT_URL_STS": "x"}, {"AWS_REGION": "us-east-1"}):
        done = zsh_guard(bench, ACCOUNT, {**env, **extra})
        assert "status 1" in done.stdout and "STOP:" in done.stderr and bench.calls == []


def test_the_guard_in_zsh_prints_no_value_of_the_environment_when_the_shell_traces(bench):
    done = zsh_guard(bench, ACCOUNT, SECRETS, trace=True)
    assert "status 0" in done.stdout and "ws7_guard" in done.stderr              # it did trace
    assert SENTINEL not in done.stdout + done.stderr


# ================================================================ the runbook ==

RUNBOOK = ROOT / "docs" / "WS7-RUNBOOK.md"


def zsh_blocks(text: str) -> list:
    return re.findall(r"^ *```zsh\n(.*?)^ *```", text, re.S | re.M)


def bare_before_a_colon(block: str) -> list:
    """Every `$NAME` written without braces and followed by a colon. In zsh that colon
    starts a modifier: `$ACCOUNT:role` is `$ACCOUNT` with `:r` applied, then `ole`."""
    return re.findall(r"\$[A-Za-z_][A-Za-z0-9_]*:", block)


def test_no_zsh_block_in_the_runbook_writes_a_bare_name_before_a_colon():
    """Ruling R2 (26 Nov 2026). The class: any `$NAME` followed by `:` in a zsh block
    (`:r`, `:t`, `:p`, `:h`, `:e` and the rest are all modifiers). The runbook writes
    `${NAME}` throughout, so the next block that is added cannot fall in."""
    assert bare_before_a_colon("arn:aws:iam::$ACCOUNT:role/x $B:t ${ACCOUNT}:role $1:x") == \
        ["$ACCOUNT:", "$B:"]                                            # the control
    blocks = zsh_blocks(RUNBOOK.read_text(encoding="utf-8"))
    assert len(blocks) >= 15
    for block in blocks:
        assert bare_before_a_colon(block) == [], block[:200]
        # Throughout: no bare name at all, so the rule does not depend on what follows it.
        assert re.findall(r"\$[A-Za-z_][A-Za-z0-9_]*", block) == [], block[:200]


def test_what_zsh_does_with_a_bare_name_before_a_colon():
    """The control for the rule above, in zsh itself, where zsh is installed."""
    zsh = shutil.which("zsh")
    if zsh is None:
        pytest.skip("zsh is not installed here; the runbook's blocks are for the author's Mac")
    done = subprocess.run([zsh, "-f", "-c", 'A=000000000000; print -r -- "x:$A:role" "x:${A}:role"'],
                          capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert done.stdout.split() == ["x:000000000000ole", "x:000000000000:role"]


def test_no_zsh_block_in_the_runbook_holds_a_value_to_fill_in_and_every_block_parses():
    """Found on the deploy day (28 Nov 2026). The class: a block that cannot be pasted as
    written. `ACCOUNT=<the 12-digit account>` inside a block is a parse error in zsh, so
    nothing in the block runs: it fails safe, and it cost two attempts. Every value the
    author supplies is now named in words above its block and typed on a line of its
    own; no block holds a placeholder; and zsh itself parses every block."""
    placeholder = re.compile(r"<[A-Za-z][^<>\n]*>")
    assert placeholder.findall("ACCOUNT=<the 12-digit account>\nD=<the pushed digest>") == \
        ["<the 12-digit account>", "<the pushed digest>"]                # the control
    assert placeholder.findall("python3 - \"${D}\" <<'PY'\ndiff <(print a) <(print b) 2>&1 >/dev/null") == []
    blocks = zsh_blocks(RUNBOOK.read_text(encoding="utf-8"))
    assert len(blocks) >= 25
    for block in blocks:
        assert placeholder.findall(block) == [], block[:200]
        assert "https://" not in block and "http://" not in block, block[:200]   # no link is ever pasted in
    zsh = shutil.which("zsh")
    if zsh is None:
        pytest.skip("zsh is not installed here: the blocks were read, and could not be parsed")

    def parses(source: str) -> bool:
        return subprocess.run([zsh, "-f", "-n", "-c", source], capture_output=True, text=True,
                              env={"PATH": "/usr/bin:/bin"}).returncode == 0
    assert not parses("ACCOUNT=<the 12-digit account>\nsource infra/eval/guard.sh\n")   # the control
    assert parses("source infra/eval/guard.sh\n")
    import textwrap
    for block in blocks:
        assert parses(textwrap.dedent(block)), block[:300]


LOCALE_TOOLS = ("sort", "tr", "grep", "sed", "awk", "uniq", "comm", "ls")


def test_no_zsh_block_in_the_runbook_depends_on_the_callers_locale():
    """The locale class, in the runbook's own blocks, which run in the operator's zsh and
    in the operator's locale. No block has a range in a pattern (zsh 5.9 compares one
    by code point, and the rule does not rest on that); and every tool whose order or
    classes follow the locale is started with LC_ALL=C on its own line."""
    started = re.compile(r"(?<![A-Za-z0-9_./=-])(" + "|".join(LOCALE_TOOLS) + r")\s+[-'\"]")

    def in_the_callers_locale(line: str) -> list:
        """Each such tool a line starts WITHOUT `LC_ALL=C` straight in front of it."""
        return [m.group(1) for m in started.finditer(line)
                if not line[:m.start()].rstrip().endswith("LC_ALL=C")]
    assert in_the_callers_locale("print -l -- a | sort -u") == ["sort"]        # the controls
    assert in_the_callers_locale("x | tr '\\t' '\\n' | LC_ALL=C grep -c 'y' | uniq -c") == ["tr", "uniq"]
    assert in_the_callers_locale("x | LC_ALL=C sort -u | LC_ALL=C grep -o -F 'y'") == []
    assert in_the_callers_locale("aws s3api list-objects-v2 --sort-by name") == []
    seen = 0
    for block in zsh_blocks(RUNBOOK.read_text(encoding="utf-8")):
        for line in block.splitlines():
            if line.lstrip().startswith("#"):
                continue
            # (`[?name==...]` is a JMESPath filter inside a quoted query, not a pattern.)
            assert [m for m in A_RANGE.findall(line) if not m.startswith("[?")] == [], line
            assert in_the_callers_locale(line) == [], line
            seen += len(started.findall(line))
    assert seen >= 6                                                 # it did find the tools


def one_block(text: str, holding: str) -> str:
    found = [block for block in zsh_blocks(text) if holding in block]
    assert len(found) == 1, (holding, len(found))
    return found[0]


def test_the_runbooks_own_checks_judge_by_name_and_end_in_a_verdict():
    """The same classes, where the operator reads them (the author's rulings, 26 and
    28 Nov 2026). A1 compares the alarms' NAMES with the list the scripts use, which a
    test holds to the template; A2 hashes the stored bytes and has no weaker fallback;
    and a block that deletes or copies ends in PASS or STOP, never in a number to judge."""
    text = RUNBOOK.read_text(encoding="utf-8")
    a1 = one_block(text, "describe-security-groups")
    assert "${=WS7_ALARM_NAMES}" in a1 and 'MetricAlarms${Q}.AlarmName' in a1
    assert "'[]' '[?ActionsEnabled==`true`]'" in a1 and "AlarmActions[0]=='${TOPIC}'" in a1
    assert 'echo "PASS: the 26 alarms are the template\'s by name' in a1
    # Complete names, never words: a JSON array, and no reply of names is split by the shell.
    assert '--query "MetricAlarms${Q}.AlarmName" --output json | python3 -c' in a1
    assert '" " not in n for n in names' in a1 and "n.isprintable()" in a1
    assert "${=GOT}" not in a1 and "AlarmName\" --output text" not in a1
    assert all("length(MetricAlarms" not in block for block in zsh_blocks(text))      # no count anywhere
    # The wall clock window: read both ways, and a --debug log never reaches a file.
    assert "EvaluationWindow.WallClockWindow.Timezone" in a1
    debug = [line for block in zsh_blocks(text) for line in block.splitlines() if "--debug" in line
             and not line.lstrip().startswith("#")]
    assert len(debug) == 1 and debug[0].rstrip().endswith("--debug 2>&1 >/dev/null \\")
    a2 = one_block(text, "batch-get-image --region eu-west-2 --registry-id ${ACCOUNT} --repository-name discharge-eval \\\n    --image-ids imageDigest=${D} --output json")
    assert "describe-images" not in a2 and 'hashlib.sha256(raw).hexdigest()' in a2
    assert 'sys.exit(0 if ok else 1)' in a2 and "the list (the OCI index)" in a2
    assert "There is no fallback" in text and "describe-images --image-ids imageDigest=$D` instead" not in text
    down = one_block(text, "batch-delete-image")
    assert '[ "${LEFT}" = 0 ] || { echo "STOP:' in down and 'echo "PASS: the repository holds no image"' in down
    kept = one_block(text, "copy-object")
    assert '[ "${N}" -gt 0 ] && [ "${M}" = "${N}" ]' in kept and 'echo "PASS: retained/' in kept
    poll = one_block(text, "start-lifecycle-policy-preview")
    assert "\n".join(code_lines(poll)).count("--no-paginate") == 1          # the status query only
    assert "--repository-name discharge-eval --no-paginate --query status --output text" in poll


def test_a1_reads_whole_names_and_refuses_one_that_holds_white_space(tmp_path):
    """Codex's review of PR #12, finding 2, in the runbook's A1. The block's own python,
    taken from the block, given what AWS would send: the template's 26 pass and come
    back one a line; one alarm named with two of the names and a space, a newline or a
    tab between them is refused, where splitting into words would have made it both."""
    a1 = one_block(RUNBOOK.read_text(encoding="utf-8"), "describe-security-groups")
    code = a1[a1.index("python3 -c '") + len("python3 -c '"):]
    code = code[:code.index("\n') ||")]

    def judge(names) -> tuple:
        done = subprocess.run([sys.executable, "-c", code], input=json.dumps(names), capture_output=True,
                              text=True)
        return done.returncode, done.stdout.split("\n")[:-1]
    assert judge(list(reversed(ALARM_NAMES))) == (0, ALARM_NAMES)
    for between in (" ", "\n", "\t"):
        merged = without(ONE_ALARM, "discharge-eval-RunOk") + [f"discharge-eval-RunOk{between}{ONE_ALARM}"]
        assert sorted(" ".join(merged).split()) == ALARM_NAMES          # as words, it is all 26
        assert judge(merged) == (1, [])
    for bad in (None, {"a": 1}, ALARM_NAMES + [7], ALARM_NAMES + [""], ALARM_NAMES + ["discharge-eval-é"]):
        assert judge(bad)[0] == 1, bad


def test_the_runbook_confirms_the_subscription_from_the_command_line_and_reads_it_back():
    """The author's ruling 5, 28 Nov 2026. The link's address is read from the keyboard,
    never put on a command line; the token's shape is checked before it is used; the
    confirmation asks for authentication; and PASS needs all three attributes."""
    text = RUNBOOK.read_text(encoding="utf-8")
    block = one_block(text, "confirm-subscription")
    assert "IFS= read -r LINK" in block and "TOKEN=${LINK##*[?&]Token=}" in block
    assert block.index("*[^0123456789abcdefABCDEF]*") < block.index("aws sns confirm-subscription")
    assert "--authenticate-on-unsubscribe true" in block
    for name in ("PendingConfirmation", "ConfirmationWasAuthenticated", "FilterPolicy"):
        assert f"--query Attributes.{name} --output text" in block
    assert ('[ "${PENDING}" = false ] && [ "${AUTHENTICATED}" = true ] && [ "${FILTER}" = None ]'
            in block)
    assert block.rstrip().splitlines()[-2].strip().startswith('echo "PASS:')
    assert "**Do not choose the link in it.**" in text and "Replace it again" in text
    assert "Send one ordinary email to it first" in text and "Check A3 again" in text


def test_the_slice_6_conditions_are_directly_above_the_command_that_switches_on():
    """Codex's re-check 4 of PR #11. The three conditions are where the operator reads
    them: straight above `schedules.sh ... on`, which is a block of its own, so pasting
    another command cannot run it."""
    text = RUNBOOK.read_text(encoding="utf-8")
    on = "```zsh\ninfra/eval/schedules.sh --account ${ACCOUNT} on      # type ENABLE to confirm\n```\n"
    assert text.count(on) == 1
    above = text[:text.index(on)]
    said = above[above.rindex("**Switching on is slice 6."):]
    assert "```" not in said                                       # nothing between them and the command
    for needed in ("the CSO has approved", "a baseline is frozen", "the author says yes",
                   "the three conditions for slice 6 are met", "1. **The CI-role pull request",
                   "2. **`schedules.sh off` can no longer roll back", "3. **A deploy and a recovery are serialised"):
        assert needed in said, needed
    assert tells_to_switch_on("\n".join(zsh_blocks(text))) == \
        ["infra/eval/schedules.sh --account ${ACCOUNT} on      # type ENABLE to confirm"]


def local_imports(path: Path) -> set:
    """The modules in tests/ that a file imports, by name."""
    import ast
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [(node.module or "").split(".")[0]] + [alias.name for alias in node.names]
        found |= {name for name in names if name and (ROOT / "tests" / f"{name}.py").is_file()}
    return found


def test_the_release_rule_names_exactly_the_test_files_the_image_runs():
    """The author's ruling 2, 28 Nov 2026. The runbook's release rule (section 9) names the
    files a change to which needs a new image. Of tests/, those are the nine WS7 test
    files, conftest.py, and each helper the nine import, BY NAME. This holds the named
    files to what is on disk and to what the nine actually import, both ways: a new
    helper that is not in the rule fails here."""
    text = RUNBOOK.read_text(encoding="utf-8")
    rule_text = text[text.index("**A new image is needed whenever"):text.index("When one is needed:")]
    nine_line = one(r"- the nine WS7 test files.*?;\n", rule_text)
    helper_line = one(r"- each helper the nine import, by name: .*?\.\n", rule_text)
    nine = sorted(p.name for p in (ROOT / "tests").glob("test_ws7_*.py"))
    assert len(nine) == 9
    assert sorted(re.findall(r"`tests/(test_ws7_\w+\.py)`", nine_line)) == nine
    todo, helpers = [ROOT / "tests" / name for name in nine] + [ROOT / "tests" / "conftest.py"], set()
    while todo:
        for name in local_imports(todo.pop()):
            if name not in helpers and not name.startswith("test_") and name != "conftest":
                helpers.add(name)
                todo.append(ROOT / "tests" / f"{name}.py")
    assert helpers and sorted(re.findall(r"`tests/(\w+)\.py`", helper_line)) == sorted(helpers)
    assert "- `tests/conftest.py`, which pytest loads for them;\n" in rule_text
    for whole in ("`src/`", "`prompts/`", "`evals/`", "`requirements-eval.txt`", "the `Dockerfile`",
                  "`.dockerignore`"):
        assert whole in rule_text, whole
    assert "`tests/`," not in rule_text                              # never the whole folder
    # The image's own command is those nine and nothing else (tests/test_image_files.py pins it).
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert sorted(re.findall(r'"tests/(test_\w+\.py)"', dockerfile)) == nine
    # And the files this pull request and the next change under tests/ are not among them.
    for ours in ("test_eval_scripts.py", "test_eval_template.py", "test_eval_checks.py"):
        assert ours not in nine and ours.removesuffix(".py") not in helpers


def one(pattern: str, text: str) -> str:
    found = re.findall(pattern, text, re.S)
    assert len(found) == 1, (pattern, len(found))
    return found[0]


# ------------------------------------------- the blocks, at an interactive prompt
#
# THE CLASS (Codex's review of PR #12, finding 1; the author's ruling, 28 Nov 2026): a
# runbook block that behaves differently when pasted into the author's interactive zsh
# than when `zsh -n` parses it or a script runs it. `zsh -n` parsed the subscription
# block, and at a prompt its `[!0123456789…]` stopped with "no such event" before the
# token was asked for. So every block is fed to an interactive zsh here.

# EVERY WORD of both lines is written with a backslash (Codex's review of PR #13, finding 6):
# the command, each option, and the path.
OPTION_NAMES = ("interactive_comments", "no_bang_hist", "no_aliases", "no_correct", "no_correct_all", "no_xtrace")
OPTIONS = "\\setopt " + " ".join("\\" + name for name in OPTION_NAMES) + "\n"
SOURCE = "\\source \\infra/eval/guard.sh\n"
SET_UP = OPTIONS + SOURCE
# The set-up as it was at 09b3fd3: only the first word of each line escaped.
SET_UP_AS_IT_WAS = "\\setopt " + " ".join(OPTION_NAMES) + "\n" + "\\source infra/eval/guard.sh\n"
NOT_AT_A_PROMPT = ("no such event", "event not found", "command not found", "parse error", "bad pattern",
                   "bad substitution", "unmatched", "no matches found", "correct '")
# A `!` that history expansion would take: one not followed by a space, `=`, `(` or the line's end.
A_BANG = re.compile(r"!(?![ =(\n]|$)", re.M)
ALIASES = ("alias ws7_guard='print -r -- ALIAS-TOOK'\nalias source='print -r -- ALIAS-TOOK'\n"
           "alias setopt='print -r -- ALIAS-TOOK'\n")
# A GLOBAL alias is taken wherever its word stands on a line, not only first: one on every
# option word of the first set-up line, and one on the path of the second.
GLOBAL_ALIASES = "".join(f"alias -g {word}='ALIAS-TOOK-GLOBAL'\n" for word in (*OPTION_NAMES, "infra/eval/guard.sh"))


class Prompt:
    """An interactive zsh in a folder of stand-ins. `infra/eval/guard.sh` defines a
    ws7_guard that says it was called and returns 1, so a guarded block is READ whole by
    the interactive shell (which is where history expansion, comments and aliases
    act) and its body is never run. The scripts say what they were given."""

    def __init__(self, tmp_path: Path):
        self.zsh = shutil.which("zsh")
        self.cwd = tmp_path / "at-a-prompt"
        scripts = self.cwd / "infra" / "eval"
        scripts.mkdir(parents=True)
        (scripts / "guard.sh").write_text(
            'WS7_ALARM_NAMES="discharge-eval-RunOk"\n'
            'ws7_guard() { print -r -- "GUARD-CALLED $*"; return 1 }\n')
        for name in EXECUTABLES:
            stub = scripts / name
            stub.write_text('#!/bin/sh\necho "SCRIPT-CALLED $(basename "$0") $# [$*]"\n')
            stub.chmod(0o755)
        self.bin = tmp_path / "prompt-bin"
        self.bin.mkdir()
        for tool in ("aws", "docker", "git", "gh", "python3"):
            stub = self.bin / tool
            stub.write_text(f'#!/bin/sh\necho "TOOL-CALLED {tool}"\n')
            stub.chmod(0o755)

    def paste(self, block: str, set_up: str = SET_UP, first: str = ALIASES):
        import textwrap
        said = first + set_up + "ACCOUNT=000000000000\nC=" + "0" * 40 + "\nD=sha256:" + "0" * 64 + "\nRUN=invented\n"
        said += textwrap.dedent(block) + '\nprint -r -- "END-OF-THE-BLOCK"\n'
        return subprocess.run([self.zsh, "-f", "-i"], input=said, capture_output=True, text=True,
                              timeout=RUN_LIMIT_S, cwd=str(self.cwd),
                              env={"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.cwd), "TERM": "dumb"})


def went_wrong(done) -> list:
    return [word for word in NOT_AT_A_PROMPT if word in done.stdout + done.stderr]


def runbook_blocks() -> list:
    return zsh_blocks(RUNBOOK.read_text(encoding="utf-8"))


def test_the_set_up_is_two_pastes_and_each_is_safe_before_any_option_takes():
    """The runbook's first two blocks: the options alone, then the source alone (Codex's
    re-check of PR #12: pasted together, an alias named `source` is taken before
    `no_aliases` can stop it). EVERY WORD of both starts with a backslash, which no
    alias can take, a global one included (Codex's review of PR #13, finding 6: the
    class is a word of the set-up lines that an alias can take, and only `setopt` and
    `source` were escaped). Neither holds a comment, a `!` or a variable."""
    text = RUNBOOK.read_text(encoding="utf-8")
    blocks = zsh_blocks(text)
    assert blocks[0] == OPTIONS and blocks[1] == SOURCE              # two pastes, in this order
    for line in blocks[0] + blocks[1]:
        assert line not in "#!$"
    words = (blocks[0] + blocks[1]).split()
    assert len(words) == 9 and all(word.startswith("\\") and not word.startswith("\\\\") for word in words)
    assert [word for word in SET_UP_AS_IT_WAS.split() if not word.startswith("\\")] == [
        *OPTION_NAMES, "infra/eval/guard.sh"]                         # the control: seven words were open
    for option in OPTION_NAMES:
        assert "\\" + option in blocks[0].split()
    assert text.index("```zsh\n" + OPTIONS) < text.index("ws7_guard ${ACCOUNT} && () {")
    # The control for the static half below.
    assert A_BANG.findall("''|*[!0123456789]*) x ;;\necho \"done!\"\nx=!$\n") == ["!", "!", "!"]
    assert A_BANG.findall('[ "${A}" != b ] || ! true\nif ! x; then (! y)\nif state != "STOPPED":\n') == []
    for block in blocks:
        assert A_BANG.findall(block) == [], block[:200]              # no `!` history expansion can take


@pytest.mark.parametrize("set_up, name", [
    (SET_UP, "as the runbook sets the shell up"),
    # History expansion left ON: the blocks hold no `!` it can take, so they do not rely on its being off.
    (OPTIONS.replace(" \\no_bang_hist", "") + SOURCE, "with history expansion left on")])
def test_every_runbook_block_can_be_pasted_at_an_interactive_prompt(tmp_path, set_up, name):
    """Every zsh block of the runbook, fed to an interactive zsh after the set-up lines,
    in a shell that already has aliases named ws7_guard, source and setopt, and a
    GLOBAL alias on every option word and on the guard's path. It is read to its end
    with no history expansion, no comment run as a command and no alias taken; a
    guarded block reaches the guard and nothing after it; and a script is handed its
    own arguments and not the words of a comment."""
    prompt = Prompt(tmp_path)
    if prompt.zsh is None:
        pytest.skip("zsh is not installed here; the runbook's blocks are for the author's Mac")
    assert "no_bang_hist" not in set_up or name.startswith("as the runbook")
    assert ("no_bang_hist" in set_up) is name.startswith("as the runbook")
    blocks = runbook_blocks()
    guarded = scripted = 0
    for block in blocks[2:]:
        done = prompt.paste(block, set_up, first=ALIASES + GLOBAL_ALIASES)
        out = done.stdout + done.stderr
        assert went_wrong(done) == [] and "END-OF-THE-BLOCK" in done.stdout, (block[:200], out[-600:])
        assert "ALIAS-TOOK" not in out and "TOOL-CALLED" not in out, (block[:200], out[-600:])
        calls = [line for line in done.stdout.splitlines() if "SCRIPT-CALLED" in line]
        if first_word(block) == "ws7_guard":
            assert out.count("GUARD-CALLED 000000000000") == 1 and calls == [], block[:200]
            guarded += 1
        else:
            assert len(calls) == 1 and "#" not in calls[0] and "GUARD-CALLED" not in out, (block[:200], calls)
            assert "--account 000000000000" in calls[0] or "--check-only" in calls[0]
            scripted += 1
    assert guarded >= 15 and scripted >= 8 and guarded + scripted == len(blocks) - 2


def first_word(block: str) -> str:
    lines = [line.strip() for line in block.splitlines() if line.strip() and not line.strip().startswith("#")]
    return lines[0].split()[0]


def test_what_an_interactive_zsh_does_with_a_bang_a_comment_and_an_alias(tmp_path):
    """The controls for the test above. With history expansion on, the token pattern as it
    was first written stops with "no such event" and the block never reaches its end;
    written with `^` it is read. Without `interactive_comments` a comment's words reach
    the command. And an alias: with the option and the `source` in ONE submission, an
    alias named `source` is what runs (Codex's re-check of PR #12); written with a
    backslash, in one submission or two, it is not."""
    prompt = Prompt(tmp_path)
    if prompt.zsh is None:
        pytest.skip("zsh is not installed here; the runbook's blocks are for the author's Mac")
    bang_on = "\\setopt interactive_comments\n" + SOURCE
    now = one_block(RUNBOOK.read_text(encoding="utf-8"), "confirm-subscription")
    old = now.replace("*[^0123456789abcdefABCDEF]*", "*[!0123456789abcdefABCDEF]*")
    assert old != now
    done = prompt.paste(old, bang_on, first="")
    assert "no such event" in done.stdout + done.stderr                          # round 1, finding 1
    assert "GUARD-CALLED" not in done.stdout                                     # the block never ran
    done = prompt.paste(now, bang_on, first="")
    assert went_wrong(done) == [] and "GUARD-CALLED 000000000000" in done.stdout
    # A comment, without the option: its words are the command's arguments.
    on = "infra/eval/schedules.sh --account ${ACCOUNT} on      # type ENABLE to confirm\n"
    done = prompt.paste(on, SOURCE, first="")
    assert "SCRIPT-CALLED schedules.sh 8 [--account 000000000000 on # type ENABLE to confirm]" in done.stdout
    done = prompt.paste(on)
    assert "SCRIPT-CALLED schedules.sh 3 [--account 000000000000 on]" in done.stdout
    # An alias named `source`, and the set-up as it was: the options and the source in ONE
    # submission. A submission is read whole before any of it runs, so the alias is taken.
    guarded = "ws7_guard ${ACCOUNT} && print never\n"
    together = "setopt interactive_comments no_aliases; source infra/eval/guard.sh\n"
    done = prompt.paste(guarded, together)
    assert "ALIAS-TOOK infra/eval/guard.sh" in done.stdout and "GUARD-CALLED" not in done.stdout
    # The same one submission, each word written with its backslash: no alias is taken.
    done = prompt.paste(guarded, OPTIONS.strip() + "; " + SOURCE)
    assert "GUARD-CALLED 000000000000" in done.stdout and "ALIAS-TOOK" not in done.stdout
    done = prompt.paste(guarded)                                                 # and as two pastes
    assert "GUARD-CALLED 000000000000" in done.stdout and "ALIAS-TOOK" not in done.stdout
    # A GLOBAL ALIAS (Codex's review of PR #13, finding 6). `alias -g` is taken wherever its word
    # stands. With the set-up as it was, only `setopt` and `source` escaped:
    # - one on an option's word is taken, and that option is never set;
    # - when that option is `no_aliases`, aliases stay on, and one on the PATH is then taken too:
    #   the guard is never sourced;
    # - one on the path ALONE is not taken, because the first line did set `no_aliases`. (So the
    #   path was open only through the option word. Both are written with a backslash now.)
    on_option = "alias -g no_aliases='ALIAS-TOOK-GLOBAL'\n"
    on_path = "alias -g infra/eval/guard.sh='ALIAS-TOOK-GLOBAL'\n"
    done = prompt.paste(guarded, SET_UP_AS_IT_WAS, first=on_option)
    assert "no such option: ALIAS-TOOK-GLOBAL" in done.stdout + done.stderr
    done = prompt.paste("[[ -o aliases ]] && print ALIASES-STILL-ON\n", SET_UP_AS_IT_WAS, first=on_option)
    assert "ALIASES-STILL-ON" in done.stdout
    done = prompt.paste(guarded, SET_UP_AS_IT_WAS, first=on_option + on_path)
    assert "no such file or directory: ALIAS-TOOK-GLOBAL" in done.stdout + done.stderr
    assert "GUARD-CALLED" not in done.stdout
    done = prompt.paste(guarded, SET_UP_AS_IT_WAS, first=ALIASES + GLOBAL_ALIASES)
    assert "ALIAS-TOOK-GLOBAL" in done.stdout + done.stderr and "GUARD-CALLED" not in done.stdout
    done = prompt.paste(guarded, SET_UP_AS_IT_WAS, first=on_path)
    assert "GUARD-CALLED 000000000000" in done.stdout and "ALIAS-TOOK" not in done.stdout + done.stderr
    # Every word written with its backslash: none is taken, whichever aliases the shell holds.
    for first in (on_option, on_path, GLOBAL_ALIASES, ALIASES + GLOBAL_ALIASES):
        done = prompt.paste(guarded, SET_UP, first=first)
        assert "GUARD-CALLED 000000000000" in done.stdout, first
        assert "ALIAS-TOOK" not in done.stdout + done.stderr and went_wrong(done) == [], first
    # And the options did take: aliases are off, comments are comments, tracing is off.
    asked = ("[[ -o aliases ]] && print ALIASES-ON\n[[ -o interactivecomments ]] || print COMMENTS-OFF\n"
             "[[ -o banghist ]] && print BANG-ON\n[[ -o xtrace ]] && print TRACE-ON\n"
             "[[ -o correct ]] && print CORRECT-ON\n[[ -o correctall ]] && print CORRECT-ALL-ON\nprint ASKED\n")
    done = prompt.paste(asked, SET_UP, first=ALIASES + GLOBAL_ALIASES)
    out = [line.split()[-1] for line in done.stdout.splitlines() if line.strip()]
    assert "ASKED" in out and not {"ALIASES-ON", "COMMENTS-OFF", "BANG-ON", "TRACE-ON", "CORRECT-ON",
                                   "CORRECT-ALL-ON"} & set(out), done.stdout


# -------------------------------------------------- what GitHub's rendering copies

def as_rendered(markdown: str) -> list:
    """A MODEL of what a Markdown rendering gives for each ```zsh block: a fenced block
    opened inside a list item ends at its closing fence, OR at the first line that is
    not blank and is indented less than the fence, because that line ends the list
    item and the block with it. It is a model, not GitHub: Codex checks the real
    clipboard text."""
    lines, out, i = markdown.split("\n"), [], 0
    while i < len(lines):
        opened = re.fullmatch(r"( *)```zsh", lines[i])
        i += 1
        if not opened:
            continue
        indent, body = len(opened.group(1)), []
        while i < len(lines):
            line = lines[i]
            if re.fullmatch(r" *```", line):
                break
            if line.strip() and len(line) - len(line.lstrip(" ")) < indent:
                break                                              # the list item ended here
            body.append(line[indent:] if line.strip() else "")
            i += 1
        out.append("\n".join(body) + "\n")
    return out


def test_every_block_is_copied_whole_from_a_rendering_of_the_runbook():
    """Codex's re-check of PR #12 (the author's ruling, 30 Nov 2026). The class: the text
    an operator copies from the rendered page is not the raw block. Inside a numbered
    step, a block whose code had an unindented line (the python handed to `python3 -c`)
    was cut off at that line by GitHub's rendering, and its copy button gave a block
    that did not parse. So every block starts at the left margin, outside any list."""
    import textwrap
    cut = ("2. A step:\n\n   ```zsh\n   ws7_guard ${ACCOUNT} && () {\n     X=$(aws x | python3 -c '\n"
           "import json\nprint(1)\n')\n   }\n   ```\n")
    assert as_rendered(cut) == ["ws7_guard ${ACCOUNT} && () {\n  X=$(aws x | python3 -c '\n"]   # the control
    assert [textwrap.dedent(b) for b in zsh_blocks(cut)] != as_rendered(cut)
    text = RUNBOOK.read_text(encoding="utf-8")
    assert not re.search(r"^ +```", text, re.M)                         # no fence inside a list's indentation
    raw, rendered = zsh_blocks(text), as_rendered(text)
    assert rendered == raw and len(raw) >= 30
    zsh = shutil.which("zsh")
    if zsh is not None:
        assert subprocess.run([zsh, "-f", "-n", "-c", as_rendered(cut)[0]], capture_output=True).returncode != 0
        for block in rendered:
            assert subprocess.run([zsh, "-f", "-n", "-c", block], capture_output=True).returncode == 0, block[:200]


# ------------------------------------------ Codex's review of PR #13: what the runbook says

def check_day(text: str) -> str:
    return text[text.index("### The check day: B0 to B6, C1 to C4 and R"):text.index("## 6. Switch the schedules on and off")]


def outside_blocks(text: str) -> str:
    return re.sub(r"```zsh\n.*?```", "", text, flags=re.S)


def unguarded_commands(text: str) -> list:
    """Every AWS command a text gives the reader to run that does not start with the guard:
    an inline code span that IS a command (`aws <service> <operation> --option …`), and a
    zsh block that calls `aws` and does not begin with `ws7_guard`. A span that only names an
    operation (`aws ecr describe-images`) is not a command to paste: it has no option."""
    spans = re.findall(r"`([^`\n]*\baws [a-z0-9-]+ [a-z0-9-]+ --[^`\n]*)`", outside_blocks(text))
    found = [span for span in spans if not span.startswith("ws7_guard ${ACCOUNT} && aws ")]
    return found + [block for block in zsh_blocks(text)
                    if re.search(r"(?:^|[\s(|])aws [a-z]", block) and first_word(block) != "ws7_guard"]


def test_the_runbook_gives_no_aws_command_to_run_by_hand_without_the_guard_first():
    """Codex's review of PR #13, finding 2 (hold (h)). The class: any AWS command the
    scripts print or the runbook gives without the guard first. The sweep, over the
    whole runbook: every zsh block that calls `aws` begins with `ws7_guard`, and every
    command written in a sentence starts `ws7_guard ${ACCOUNT} && aws`. The controls
    are the two forms as they would be without it."""
    assert unguarded_commands("Run `aws scheduler delete-schedule --region eu-west-2 --name x` now.") == [
        "aws scheduler delete-schedule --region eu-west-2 --name x"]
    assert len(unguarded_commands("```zsh\naws s3api delete-bucket --bucket x\n```\n")) == 1
    assert unguarded_commands("`ws7_guard ${ACCOUNT} && aws scheduler delete-schedule --region eu-west-2 …`") == []
    assert unguarded_commands("```zsh\nws7_guard ${ACCOUNT} && () {\n  aws s3api x\n}\n```\n") == []
    assert unguarded_commands("`aws ecr describe-images` would show that the digest exists") == []
    text = RUNBOOK.read_text(encoding="utf-8")
    assert unguarded_commands(text) == []
    day = check_day(text)
    assert "`ws7_guard ${ACCOUNT} && aws scheduler delete-schedule …`" in day
    assert "starts\n  with the identity and region check" in day
    # What the unsubscribe block prints is the form the C2 script prints (tests/test_eval_checks.py).
    assert 'print("  ws7_guard ${ACCOUNT} && aws sns unsubscribe --region eu-west-2 --subscription-arn " + old)' in text


CLAIMS_AS_THEY_WERE = {
    # (Codex's review of PR #13, finding 11.) Each of these said more than was true, or than was seen.
    "a pseudo-terminal paste test": "another pastes the set-up through a pseudo-terminal",
    "no task is running": "schedules are `DISABLED`, no task is running or stopping, and",
    "every check is an inline script": "2. It starts the task with an inline `python -c` command: the text of",
    "record whatever was printed": "Record what each one printed, with the date, in the pull request",
    "three minutes ahead": "the `at()` expression (three minutes ahead)",
    "only the first word escaped": "Both lines also start with a backslash",
}


def test_the_runbook_claims_only_what_was_run_and_what_a_read_can_show():
    """Codex's review of PR #13, finding 11. The class: a sentence of the runbook that
    claims more than was run or than a read can show. No pseudo-terminal paste test
    ran; ECS's lists are eventually consistent, so "no task is running" is "no task
    was listed"; C1 and C4 run the job's own `check` and no inline script; and for C1
    and C4 the script's PASS is half of the pass, because their logs are the same and
    the finding is in the email. Each old sentence is gone (the controls: each is one
    the checker finds in a text that holds it), and what replaced it is there."""
    text = RUNBOOK.read_text(encoding="utf-8")
    flat = " ".join(text.split())
    for name, was in CLAIMS_AS_THEY_WERE.items():
        assert " ".join(was.split()) not in flat, name
        assert " ".join(was.split()) in " ".join((text + "\n" + was).split())      # the control
    for now in ("**No test pastes anything through a pseudo-terminal**",
                "no task was listed as running or stopping when step 2 read ECS's lists (which are eventually "
                "consistent",
                "**C1 and C4 run no inline script**: their command is the job's own `check` subcommand",
                "record **the lines the script printed**",
                "**If anything else ever appears** on the terminal during a check",
                "**do not paste it into a pull request**",
                "**Every word of both lines starts with a backslash**",
                "**To run B5 again, wait until all 23 are back in `OK`**",
                "**It is deleted on any end, and a create that reported an error counts as made.**"):
        assert now in flat, now
    day = " ".join(check_day(text).split())
    # C1 and C4: the script's PASS and the email's own finding, each by its own words.
    both = "**A pass is two things: the script's `PASS`, and the email's own finding, which you read and record.**"
    assert day.count(both) == 2
    c1 = day[day.index("**C1. `check` on a day with no claim.**"):day.index("**C2. The scheduled time")]
    c4 = day[day.index("**C4. `check` after C3"):day.index("**R. A bucket in another region.**")]
    assert both in c1 and '"no claim: the run did not start, or stopped before its claim; see the task log"' in c1
    assert both in c4 and '"run … started and did not finish: no success record"' in c4
    assert "Any other finding is a FAIL of C1" in c1 and 'A "no claim" email here is a FAIL of C4' in c4
    # The two logs ARE the same, which is why the email is half of the pass.
    checks = SCRIPTS / "checks"
    assert (checks / "c1.expect").read_text().split("\n", 1)[1] == (checks / "c4.expect").read_text().split("\n", 1)[1]
    script = (SCRIPTS / "setup-check.sh").read_text()
    for check in ("c1", "c4"):
        assert f'echo "check {check}: THIS SCRIPT\'S PASS IS HALF OF THE PASS.' in script
    assert "C1 AND C4 RUN NO INLINE SCRIPT" in script
    guide = " ".join(GUIDE.read_text(encoding="utf-8").split())
    assert "C1 and C4 run no inline script" in guide


# ----------------------------------------------------- the replacement's blocks, run

def run_block_in_zsh(tmp_path: Path, block: str, aws_stub: str, before: str = "", stdin: str = "",
                     trace: bool = False):
    """One runbook block, RUN in zsh (not interactive) with a stand-in `aws` and a guard
    that passes. `aws_stub` is the body of a /bin/sh script that answers by its
    arguments. Returns the finished process."""
    import textwrap
    zsh = shutil.which("zsh")
    if zsh is None:
        pytest.skip("zsh is not installed here; the runbook's blocks are for the author's Mac")
    cwd = tmp_path / "run-a-block"
    (cwd / "infra" / "eval").mkdir(parents=True, exist_ok=True)
    (cwd / "infra" / "eval" / "schedules.sh").write_text(
        "#!/bin/sh\necho \"the stack's ScheduleState is DISABLED\"\n")
    (cwd / "infra" / "eval" / "schedules.sh").chmod(0o755)
    bin_ = tmp_path / "run-a-block-bin"
    bin_.mkdir(exist_ok=True)
    (bin_ / "aws").write_text("#!/bin/sh\n" + aws_stub)
    (bin_ / "aws").chmod(0o755)
    script = ("ws7_guard() { return 0 }\nACCOUNT=000000000000\n" + before + textwrap.dedent(block)
              + '\nprint -r -- "status $?"\n')
    return subprocess.run([zsh, "-f", *(["-x"] if trace else []), "-c", script], input=stdin,
                          capture_output=True, text=True, timeout=RUN_LIMIT_S, cwd=str(cwd),
                          env={"PATH": f"{bin_}:{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(cwd)})


TASK_A = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task/discharge-eval/aaaa"
TASK_B = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task/discharge-eval/bbbb"
OLD = f"{TOPIC}:00000000-aaaa-bbbb-cccc-000000000000"


def heredoc(value) -> str:
    return "cat <<'JSON'\n" + (value if isinstance(value, str) else json.dumps(value)) + "\nJSON\n"


def tasks_stub(running, stopping, states, subscriptions=None) -> str:
    """`aws` for the replacement's precheck: the whole reply list-tasks gives for each
    desired status, the whole reply of describe-tasks, and the topic's subscriptions."""
    def listing(arns):
        return heredoc(arns if isinstance(arns, (str, dict)) else {"taskArns": arns})
    described = states if isinstance(states, (str, dict)) else {"tasks": [{"lastStatus": s} for s in states]}
    subscriptions = [[OLD, "email"]] if subscriptions is None else subscriptions
    return ('case "$*" in\n'
            f'  *"list-tasks"*"--desired-status RUNNING"*) {listing(running)}  ;;\n'
            f'  *"list-tasks"*"--desired-status STOPPED"*) {listing(stopping)}  ;;\n'
            '  *"list-tasks"*) echo "list-tasks was asked with no desired status" >&2; exit 9 ;;\n'
            f'  *"describe-tasks"*) {heredoc(described)}  ;;\n'
            f'  *"list-subscriptions-by-topic"*) {heredoc(subscriptions)}  ;;\n'
            '  *) echo "unplanned: $*" >&2; exit 9 ;;\nesac\n')


@pytest.mark.parametrize("running, stopping, states, says", [
    ([], [], [], "PASS"),
    ([], [TASK_A], ["STOPPED"], "PASS"),                              # one that stopped in the last hour
    ([], [TASK_A, TASK_B], ["STOPPED", "STOPPED"], "PASS"),
    ([TASK_A], [], ["RUNNING"], "STOP: a task is RUNNING, not STOPPED"),
    ([TASK_A], [], ["PENDING"], "STOP: a task is PENDING, not STOPPED"),
    # Round 1's case: meant to stop, and not stopped yet. Unasked, list-tasks does not show it.
    ([], [TASK_A], ["RUNNING"], "STOP: a task is RUNNING, not STOPPED"),
    ([], [TASK_A], ["DEPROVISIONING"], "STOP: a task is DEPROVISIONING, not STOPPED"),
    ([], [TASK_A, TASK_B], ["STOPPED", "STOPPING"], "STOP: a task is STOPPING, not STOPPED"),
    ([], [TASK_A, TASK_B], ["STOPPED"], "STOP: 2 task(s) were listed and the state of 1 was read"),
    ([], [TASK_A], {"failures": []}, "STOP: 1 task(s) were listed and the state of 0 was read"),
    ([], [TASK_A], [None], "STOP: a task is unreadable, not STOPPED"),
    # The re-check's case: a reply with no list in it is not "no tasks". As text it read None.
    ({"taskArns": None}, [], [], "STOP: the tasks could not be listed"),
    ({}, [], [], "STOP: the tasks could not be listed"),
    ([], "None", [], "STOP: the tasks could not be listed"),
    ([], "", [], "STOP: the tasks could not be listed"),
    ([], ["not an arn"], [], "STOP: the tasks could not be listed")])
def test_the_replacements_precheck_passes_only_when_every_task_listed_has_stopped(tmp_path, running, stopping,
                                                                                 states, says):
    """Round 1's finding 4 and the re-check's change to it (the author's rulings, 28 and
    30 Nov 2026). The classes: "nothing is running" judged from the tasks whose DESIRED
    status is RUNNING; and a reply with no list read as an empty one. The block lists
    both desired statuses, reads each reply whole as JSON, and goes by each task's own
    last status. It is run here, in zsh, against a stand-in aws. Its PASS claims what
    was LISTED, and no more."""
    block = one_block(RUNBOOK.read_text(encoding="utf-8"), "--desired-status ${WANTED}")
    done = run_block_in_zsh(tmp_path, block, tasks_stub(running, stopping, states))
    out = done.stdout + done.stderr
    assert says in out and "unplanned" not in out and "no desired status" not in out, out
    assert ("status 0" in done.stdout) is (says == "PASS") and ("PASS:" in done.stdout) is (says == "PASS")
    if says == "PASS":
        assert "no task was listed as running or stopping" in done.stdout
    text = RUNBOOK.read_text(encoding="utf-8")
    assert "no task is running" not in block and "eventually consistent" in text


@pytest.mark.parametrize("found, says", [
    ([[OLD, "email"]], "the subscription to be replaced: " + OLD),
    ([], "STOP: the topic does not have exactly one subscription"),
    ([[OLD, "email"], [SUB, "email"]], "STOP: the topic does not have exactly one subscription"),
    # The re-check's class: another protocol is another recipient, and it is counted.
    ([[OLD, "email"], [f"{TOPIC}:7777", "email-json"]], "STOP: the topic does not have exactly one subscription"),
    ([[OLD, "email-json"]], "STOP: the topic does not have exactly one subscription"),
    ([["PendingConfirmation", "email"]], "STOP: the topic does not have exactly one subscription"),
    ("null", "STOP: the topic does not have exactly one subscription")])
def test_the_replacement_records_the_old_subscriptions_arn_before_the_deploy(tmp_path, found, says):
    block = one_block(RUNBOOK.read_text(encoding="utf-8"), "--desired-status ${WANTED}")
    done = run_block_in_zsh(tmp_path, block + '\nprint -r -- "OLD_SUB=[${OLD_SUB}]"\n',
                            tasks_stub([], [], [], found))
    out = done.stdout + done.stderr
    assert says in out and "unplanned" not in out, out
    assert f"OLD_SUB=[{OLD if found == [[OLD, 'email']] else ''}]" in done.stdout   # it stays set for step 5
    text = RUNBOOK.read_text(encoding="utf-8")
    assert text.index("the subscription to be replaced") < text.index("The change set must show")


def subs_stub(rows) -> str:
    return ('case "$*" in\n'
            f'  *"describe-stacks"*"AlertEmail"*) echo "{ADDRESS}" ;;\n'
            f'  *"list-subscriptions-by-topic"*) {heredoc(rows)}  ;;\n'
            '  *) echo "unplanned: $*" >&2; exit 9 ;;\nesac\n')


BOTH = f"OLD_SUB={OLD}\nSUB={SUB}\n"
NEW_ROW, OLD_ROW = [SUB, "email", ADDRESS], [OLD, "email", "old-address@example.invalid"]
STILL_THERE = "STOP: the old subscription is still there: " + OLD
UNSUBSCRIBE = "  ws7_guard ${ACCOUNT} && aws sns unsubscribe --region eu-west-2 --subscription-arn " + OLD


@pytest.mark.parametrize("rows, before, says, command", [
    ([NEW_ROW], BOTH, "PASS: the old subscription is gone", False),
    # Round 1's case: the update finished and the clean-up did not delete the old one. The new
    # one is there too, for the stack's address: the one command that removes the old one.
    ([OLD_ROW, NEW_ROW], BOTH, STILL_THERE, True),
    # THE RE-CHECK'S CASES: the old one is the ONLY confirmed recipient. No command is given.
    ([OLD_ROW], BOTH, STILL_THERE, False),
    ([OLD_ROW, [SUB, "email", "someone-else@example.invalid"]], BOTH, STILL_THERE, False),
    ([OLD_ROW, [SUB, "email-json", ADDRESS]], BOTH, STILL_THERE, False),
    ([OLD_ROW, ["PendingConfirmation", "email", ADDRESS]], BOTH, STILL_THERE, False),
    ([[OLD, "email", ADDRESS]], f"OLD_SUB={OLD}\nSUB={OLD}\n", STILL_THERE, False),
    # Gone, and what is left is not exactly the one just confirmed for the stack's address.
    ([], BOTH, "STOP: the topic has 0 subscription(s)", False),
    ([[SUB, "email", "someone-else@example.invalid"]], BOTH, "STOP: the topic has 1 subscription(s)", False),
    ([[f"{TOPIC}:9999", "email", ADDRESS]], BOTH, "STOP: the topic has 1 subscription(s)", False),
    ([NEW_ROW, [f"{TOPIC}:9999", "email", "third@example.invalid"]], BOTH, "STOP: the topic has 2", False),
    # The re-check's case: a second subscription of ANOTHER PROTOCOL. It was left out of the count.
    ([NEW_ROW, [f"{TOPIC}:9999", "email-json", "third@example.invalid"]], BOTH, "STOP: the topic has 2", False),
    ([NEW_ROW, [f"{TOPIC}:9999", "sqs", f"arn:aws:sqs:{REGION}:{ACCOUNT}:invented"]], BOTH,
     "STOP: the topic has 2", False),
    ([[SUB, "email-json", ADDRESS]], BOTH, "STOP: the topic has 1 subscription(s)", False),
    ({"not": "a list"}, BOTH, "STOP: the subscriptions could not be read", False),
    ([[SUB, ADDRESS]], BOTH, "STOP: the subscriptions could not be read", False),
    ([NEW_ROW], f"SUB={SUB}\n", "STOP: OLD_SUB is not set", False),
    ([NEW_ROW], f"OLD_SUB={OLD}\n", "STOP: SUB is not set", False),
    ([NEW_ROW], f"OLD_SUB=arn:aws:sns:{REGION}:{ACCOUNT}:another-topic:1\nSUB={SUB}\n",
     "STOP: OLD_SUB is not set", False)])
def test_the_replacement_shows_the_old_subscription_gone_and_one_left(tmp_path, rows, before, says, command):
    """Round 1's finding 5 and the re-check's two changes to it (the author's rulings, 28
    and 30 Nov 2026). The classes: a replacement believed because the new thing exists;
    a filter applied before the count (a subscription of another protocol left out);
    and a repair command offered without checking that it is safe to run. After the
    confirmation the old ARN must be gone and the topic must hold exactly one
    subscription of any protocol: the email one just confirmed, for the address the
    stack holds. THE ONE COMMAND THAT REMOVES THE OLD SUBSCRIPTION IS GIVEN ONLY WHEN THE
    NEW ONE IS THERE TOO. The address is never printed."""
    block = one_block(RUNBOOK.read_text(encoding="utf-8"), '"${OLD_SUB}" "${SUB}" "${EMAIL}"')
    done = run_block_in_zsh(tmp_path, block, subs_stub(rows), before)
    out = done.stdout + done.stderr
    assert says in out and "unplanned" not in out, out
    assert ("status 0" in done.stdout) is says.startswith("PASS") and out.count("PASS:") == says.startswith("PASS")
    assert ADDRESS not in out and "example.invalid" not in out                   # no address, ever
    assert (UNSUBSCRIBE in out) is command and ("unsubscribe" in out) is command
    if says == STILL_THERE and not command:
        assert "REMOVE NOTHING: the old subscription is the only confirmed recipient" in out


@pytest.mark.parametrize("holding", ["confirm-subscription", '"${OLD_SUB}" "${SUB}" "${EMAIL}"'])
def test_no_block_prints_the_address_or_the_token_when_the_shell_traces(tmp_path, holding):
    """Codex's re-check of PR #12 (the author's ruling, 30 Nov 2026). The class: an address
    or a token held in a shell variable, which shell tracing prints. The two blocks
    that hold one switch tracing off for themselves, whatever the shell was doing.
    Each is run here under `zsh -x`, to its PASS, with a sentinel address and token.
    The control is the same block without its own line."""
    token = "ab12" * 40
    link = f"https://sns.eu-west-2.amazonaws.com/?Action=ConfirmSubscription&TopicArn={TOPIC}&Token={token}&Endpoint={ADDRESS}"
    stub = ('case "$*" in\n'
            f'  *"confirm-subscription"*) echo "{SUB}" ;;\n'
            '  *"Attributes.PendingConfirmation"*) echo false ;;\n'
            '  *"Attributes.ConfirmationWasAuthenticated"*) echo true ;;\n'
            '  *"Attributes.FilterPolicy"*) echo None ;;\n'
            f'  *"describe-stacks"*"AlertEmail"*) echo "{ADDRESS}" ;;\n'
            f'  *"list-subscriptions-by-topic"*) {heredoc([NEW_ROW])}  ;;\n'
            '  *) echo "unplanned: $*" >&2; exit 9 ;;\nesac\n')
    block = one_block(RUNBOOK.read_text(encoding="utf-8"), holding)
    assert block.splitlines()[2].strip() == "setopt local_options no_xtrace"

    def run(text: str):
        return run_block_in_zsh(tmp_path, text, stub, BOTH, stdin=link + "\n", trace=True)
    done = run(block)
    assert "status 0" in done.stdout and "PASS:" in done.stdout, done.stderr[-800:]
    assert "+" in done.stderr and "ws7_guard" in done.stderr                    # the shell did trace
    for secret in (ADDRESS, token, "example.invalid"):
        assert secret not in done.stdout + done.stderr
    traced = run(block.replace("  setopt local_options no_xtrace\n", ""))        # the control
    assert "PASS:" in traced.stdout and (ADDRESS in traced.stderr or token in traced.stderr)
