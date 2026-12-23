"""The delete guard, tools/delete-guard/bash_guard.py (decisions 51, 54, 57, 64 and 70, Dec 2026).

THE CLASS: an ordinary Bash or Monitor command whose own text, heredocs and
quoted strings included, runs or calls something that removes a file or a
folder, other than the delete script and a plain git rm; and a git commit
reached other than through && (option (b)), in the command or a shell text the
guard reads. The README's limits are outside the class (decision 57); LIMITS
feeds the guard its examples of the forms the guard reads differently from the
shell, and each must get past. The guard refuses the class with exit 2, naming
the rule and the delete script on stderr, and lets the ordinary commands in
PASSES through with exit 0. Input it cannot read, a command it cannot split into
shell words, a comment whose line ends in a backslash, and a call that names no
usable folder are refused too.

Each row is fed to the guard the way the harness feeds it: a PreToolUse JSON
object on stdin, to a separate `python -I -S` process, without starting a
session. Decision 49's four deletes are written in the forms its record names
(three `rm -f "$S/..."` and the working-tree `rm -f`), not copied from a
session record.

The guard decides scope by file identity, so the home folder and the project
folders here are real folders under pytest's temp folder. The files under
tools/delete-guard/ are found at test time, so this file collects before they
exist.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "delete-guard"
GUARD = TOOL / "bash_guard.py"
DELETE = TOOL / "delete.py"
INSTALLED = "/Library/Application Support/ClaudeCode/discharge-guard"
DELETE_COMMAND = f"~/.venvs/discharge-313/bin/python -I -S '{INSTALLED}/delete.py' PATH..."

# The places a call can name, under the home folder the fixture makes.
PLACES = {
    "repo": "Projects/ai-discharge-summary",
    "review": "Projects/ai-discharge-review",
    "elsewhere": "Projects/another-project",
    "repo-old": "Projects/ai-discharge-summary-old",      # a name that only starts the same
}
HOME: dict = {}


@pytest.fixture(scope="module", autouse=True)
def home(tmp_path_factory):
    folder = tmp_path_factory.mktemp("home")
    for rel in ("repo/ui-spa", "repo/docs", "repo/evals", "repo/.claude/worktrees/w1",
                "review", "elsewhere", "repo-old"):
        head, _, tail = rel.partition("/")
        (folder / PLACES[head] / tail).mkdir(parents=True, exist_ok=True)
    (folder / PLACES["elsewhere"] / "link-to-repo").symlink_to(folder / PLACES["repo"])
    (folder / PLACES["elsewhere"] / "link-to-docs").symlink_to(folder / PLACES["repo"] / "docs")
    (folder / "CaseProbe").mkdir()
    HOME.update(path=str(folder), case_insensitive=(folder / "caseprobe").exists())
    yield HOME
    HOME.clear()


def where(name):
    """The real path of a named place, such as "repo" or "repo/ui-spa"."""
    if name is None:
        return None
    head, _, tail = name.partition("/")
    return os.path.join(HOME["path"], PLACES[head], tail) if tail else os.path.join(HOME["path"], PLACES[head])


def call(command, tool="Bash", cwd="repo", transcript=None):
    """A PreToolUse input, shaped as the hooks reference shows it."""
    tool_input = {} if command is None else {"command": command}
    if tool == "Bash" and command is not None:
        tool_input["description"] = "a row of the delete guard's table"
    return {
        "session_id": "delete-guard-test",
        "transcript_path": transcript or f"{HOME['path']}/transcript.jsonl",
        "cwd": where(cwd),
        "permission_mode": "auto",
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
        "tool_use_id": "toolu_delete_guard_test",
    }


def env_for(project):
    env = {"HOME": HOME["path"], "PATH": os.environ.get("PATH", "")}
    if project is not None:
        env["CLAUDE_PROJECT_DIR"] = where(project)
    return env


def run_guard(stdin: str, project: str | None = "repo"):
    assert GUARD.is_file(), f"the guard is missing: {GUARD}"
    done = subprocess.run(
        [sys.executable, "-I", "-S", str(GUARD)],
        input=stdin, capture_output=True, text=True, env=env_for(project), timeout=60,
    )
    return done.returncode, done.stderr


def guard(command, project="repo", **kw):
    return run_guard(json.dumps(call(command, **kw)), project)


# (rule, command): every row must be refused, and the refusal must quote the rule.
REFUSED = [
    # Decision 49 (19 Dec): round 2's four deletes.
    ("R1", 'rm -f "$S/mutation-run.log"'),
    ("R1", 'rm -f "$S/vitest-before.txt" "$S/vitest-after.txt"'),
    ("R1", 'rm -f "$S/sequence-draw.json"'),
    ("R1", "cd ui-spa && rm -f src/review/zz_debug.test.tsx"),
    # Decision 43 (18 Dec): rm -rf on an unguarded target; the ":?" form is refused too.
    ("R1", 'rm -rf "$S/$v"'),
    ("R1", 'rm -rf "${S:?}/${v:?}"'),
    # R1: a deleting program's name anywhere in the text, in every form.
    ("R1", 'rmdir "$S/empty"'),
    ("R1", 'unlink "$S/file"'),
    ("R1", r"\rm x"),
    ("R1", "/bin/rm x"),
    ("R1", '"rm" -f x'),
    ("R1", "command rm x"),
    ("R1", "sudo rm -rf x"),
    ("R1", "env FOO=1 rm x"),
    ("R1", "FOO=bar rm -rf tmp/"),
    ("R1", "nohup rm x &"),
    ("R1", "timeout 10 rm x"),
    ("R1", "caffeinate -i -t 3600 rm -rf x"),
    ("R1", "ls | xargs rm"),
    ("R1", r"printf 'a\0' | xargs -0 rm -f"),
    ("R1", "find . -name '*.tmp' -exec rm {} +"),
    ("R1", r"find . -type d -empty -execdir rmdir {} \;"),
    ("R1", "sh -c 'rm -rf x'"),
    ("R1", 'bash -c "rm x"'),
    ("R1", 'eval "rm x"'),
    ("R1", "true; rm x"),
    ("R1", "true && rm x"),
    ("R1", "true || rm x"),
    ("R1", "(rm x)"),
    ("R1", "{ rm x; }"),
    ("R1", "echo $(rm x)"),
    ("R1", "echo `rm x`"),
    ("R1", "if true; then rm x; fi"),
    ("R1", 'for f in a b; do rm "$f"; done'),
    ("R1", "true\nrm x"),
    ("R1", "rm \\\n  -rf x"),
    ("R1", "shred -u x"),
    ("R1", "srm x"),
    ("R1", "trash x"),
    ("R1", "npx rimraf dist"),
    ("R1", "perl -e 'unlink \"x\"'"),
    ("R1", "python -c \"import subprocess; subprocess.run(['rm', 'x'])\""),
    ("R1", "python -c \"import os; os.system('rm -rf x')\""),
    # Codex round 1, finding 5: R1 lost command positions. Position-free now.
    ("R1", "find . -name '*.tmp' -type f -exec rm {} +"),
    ("R1", "xargs -I{} -P 4 rm -f {}"),
    ("R1", "2>/dev/null rm x"),
    ("R1", "eval rm x"),
    ("R1", ">log.txt rm x"),
    ("R1", "parallel rm ::: a b"),
    ("R1", "chronic rm -rf x"),
    ("R1", "watch -n 5 'rm x'"),
    ("R1", r"r\m x"),                                   # escaped: the shell word is still rm
    ("R1", "'r'm x"),
    # A message that names one of R1's words is refused (decision 55): commit it with -F.
    ("R1", "git add CLAUDE.md tests/test_delete_guard.py && git commit -m \"$(cat <<'EOF'\n"
           "Decision 49: the round-2 build ran four rm calls; this records them.\n\n"
           "Co-Authored-By: Claude <noreply@anthropic.com>\nEOF\n)\""),
    # R2: find's -delete.
    ("R2", "find \"$S\" -name '*.pyc' -delete"),
    ("R2", "find . -delete"),
    # R3: git clean and git worktree remove, with or without git options before them.
    ("R3", "git clean -fdx"),
    ("R3", "git -C ui-spa clean -n"),
    ("R3", "git -c core.quotepath=off clean -f"),
    ("R3", "git --no-pager clean -fd"),
    ("R3", "git worktree remove ../wt"),
    ("R3", "git worktree remove --force .claude/worktrees/w1"),
    # Finding 6: quoted -C folders and line continuations.
    ("R3", "git -C 'work tree' clean -fd"),
    ("R3", "git -C 'work tree' worktree remove ../wt"),
    ("R3", 'git -C "a b" -c x=y clean -n'),
    ("R3", "git \\\n  clean -fd"),
    ("R3", "sh -c 'git -C \"a b\" clean -fd'"),
    # R4: a program's own deleting options.
    ("R4", "rsync -a --delete src/ dst/"),
    ("R4", "rsync -a --delete-after src/ dst/"),
    ("R4", "rsync -a --remove-source-files a b"),
    ("R4", "tar -cf a.tar --remove-files x"),
    ("R4", "rsync -a --remove-sent-files a b"),               # finding 10
    # R5: deleting calls written into the command, heredocs included.
    ("R5", "python - <<'EOF'\nimport shutil\nshutil.rmtree('/private/tmp/claude-501/x')\nEOF"),
    ("R5", "python -c \"import os; os.remove('x')\""),
    ("R5", "python -c \"import os; os.unlink('x')\""),
    ("R5", "python -c \"import os; os.rmdir('d')\""),
    ("R5", "python -c \"import os; os.removedirs('a/b')\""),
    ("R5", "python - <<'EOF'\nfrom pathlib import Path\nPath('x').unlink(missing_ok=True)\nEOF"),
    ("R5", "python - <<'EOF'\nfrom pathlib import Path\nPath('d').rmdir()\nEOF"),
    ("R5", "python - <<'EOF'\nfrom os import remove\nremove('x')\nEOF"),
    ("R5", "python - <<'EOF'\nfrom shutil import rmtree as gone\ngone('d')\nEOF"),
    ("R5", "node -e \"require('fs').rmSync('d', {recursive: true})\""),
    ("R5", "node -e \"require('fs').unlinkSync('f')\""),
    ("R5", "node -e \"require('fs').rmdirSync('d')\""),
    ("R5", "node -e \"require('fs').promises.rm('d')\""),
    ("R5", "node -e \"require('fs').rm('d', () => {})\""),
    ("R5", "node -e \"const fsp = require('fs/promises'); fsp.rm('d')\""),
    ("R5", "ruby -e 'File.delete(\"x\")'"),
    ("R5", "ruby -rfileutils -e 'FileUtils.rm_rf(\"d\")'"),
    # Finding 9, and the matching forms of R5's names.
    ("R5", "python - <<'EOF'\nfrom os import (\n    path,\n    remove,\n)\nremove('x')\nEOF"),
    ("R5", "perl -MFile::Path=remove_tree -e 'remove_tree(\"d\")'"),
    ("R5", "ruby -rfileutils -e 'FileUtils.remove_entry(\"d\")'"),
    ("R5", "ruby -rfileutils -e 'FileUtils.remove_dir(\"d\")'"),
    ("R5", "ruby -rfileutils -e 'FileUtils::rm_rf(\"d\")'"),
    ("R5", "ruby -e 'Dir.delete(\"d\")'"),
    # Codex re-check 1, finding 9: Ruby calls a method with :: as well as with a dot.
    ("R5", "ruby -e 'File::delete(\"x\")'"),
    ("R5", "ruby -e 'Dir::delete(\"d\")'"),
    # The Node named import is caught by R1's word rm, which comes first.
    ("R1", "node -e \"const { rm, readFile } = require('fs'); rm('d', () => {})\""),
    ("R1", "node --input-type=module -e \"import { rm, readFile } from 'node:fs/promises'; await rm('d')\""),
    # RG: git rm beyond its plain form.
    ("RG", "git rm -f docs/old.md"),
    ("RG", "git rm --force docs/old.md"),
    ("RG", "git rm -rf docs/old"),
    ("RG", "git rm -r evals"),
    ("RG", "git rm -r --cached evals/runs"),
    ("RG", "git rm docs/_local/note.md"),
    ("RG", "git rm -r docs"),
    ("RG", "git rm -r ."),
    ("RG", "git rm 'docs/*.md'"),
    ("RG", "git rm ':(glob)docs/*.md'"),
    ("RG", "git rm ../elsewhere/x"),
    ("RG", "git rm /Users/someone/x"),
    ("RG", 'git rm "$f"'),
    ("RG", "git rm --pathspec-from-file=list.txt"),
    # Finding 6: a forced git rm across continued lines.
    ("RG", "git rm \\\n  -f x"),
    ("RG", "git rm -r \\\n  docs/_local"),
    # Finding 7 and decision 55: paths normalised, case-folded; the whole folder is broad.
    ("RG", "git rm -r ./"),
    ("RG", "git rm -r -- ."),
    ("RG", "git rm ''"),
    ("RG", "git rm -r docs/./_local"),
    ("RG", "git rm -r docs/_local/"),
    ("RG", "git rm -r ./docs//_local"),
    ("RG", "git rm -r DOCS/_Local"),
    ("RG", "git rm -r Evals"),
    ("RG", "git rm -r docs/{_local,x}"),
    ("RG", "cd docs && git rm -r _local"),
    ("RG", "export GIT_WORK_TREE=/x; git rm a"),
    # Re-check 1, finding 15: the other two words that change the folder.
    ("RG", "pushd docs && git rm -r _local"),
    ("RG", "popd && git rm -r _local"),
    # Decision 64: a directory change that is not the first word of its command.
    ("RG", "{ cd docs && git rm -r _local; }"),
    ("RG", "if true; then cd docs; git rm -r _local; fi"),
    ("RG", "command cd docs && git rm -r _local"),
    ("RG", "grep cd notes.txt && git rm docs/old-note.md"),    # a false refusal the README accepts
    # Re-check 2, finding 3: a # inside a word is no comment, so what follows it is read.
    ("RG", "ls Issue\\ #34.md && cd docs\ngit rm -r --cached _local"),
    ("RG", "git rm"),
    ("RG", "git rm --cached"),
    # A git rm that is not written as plain git rm leaves its rm to R1: after a -C (decision
    # 54: the folder it acts in is not resolved), under another command, or inside a string.
    ("R1", "git -C ui-spa rm -f src/x.ts"),
    ("R1", "git -C docs rm -r _local"),
    ("R1", r"git -C work\ tree rm -f x"),
    ("R1", "git -C 'work tree' rm file"),
    ("R1", "GIT_WORK_TREE=/x git rm a"),
    ("R1", "ls | xargs git rm"),
    ("R1", "sh -c 'git rm x'"),
    # R6, option (b): a git commit reached other than through &&.
    ("R6", "pytest -q; git commit -m x"),
    ("R6", "pytest -q || git commit -m x"),
    ("R6", "pytest -q | tail -3 && git commit -m x"),
    ("R6", "pytest -q & git commit -m x"),
    ("R6", "pytest -q\ngit commit -m x"),
    ("R6", "a; b && git commit -m x"),
    ("R6", "git add x; git -C . commit -m x"),
    ("R6", "pytest -q; git commit --amend --no-edit"),
    ("R6", "cat > \"$S/msg.txt\" <<'EOF'\nIt's a message.\nEOF\ngit commit -F \"$S/msg.txt\""),
    ("R6", "true; git -C 'work tree' commit -m x"),
    # Re-check 2, finding 3: a # that follows an escaped character, or a $( ), is part of the word.
    ("R6", r"git add -- Issue\ #34.md; git commit -m update"),
    ("R6", r"echo \(#34\); git commit -m x"),
    ("R6", "ls $(pwd)#34; git commit -m x"),
    # Re-check 1, finding 15: a git option the guard does not know, before each subcommand.
    ("R6", "git --new-option commit -m x"),
    ("R3", "git --new-option 'a b' clean -fd"),
    ("R3", "git --new-option 'a b' worktree remove ../wt"),
    # Finding 8: shell text the command runs.
    ("R6", "sh -c 'false; git commit -m x'"),
    ("R6", "bash -lc 'true; git commit -m x'"),
    ("R6", "bash -o pipefail -c 'a | git commit -m x'"),
    ("R6", "eval 'false; git commit -m x'"),
    ("R6", 'echo "$(false; git commit -m x)"'),
    ("R6", 'echo "`false; git commit -m x`"'),
    ("R6", "sh <<'EOF'\nfalse\ngit commit -m x\nEOF"),
    ("R6", "cat <<'EOF' | bash\ntrue; git commit -m x\nEOF"),
    ("R6", "false; sh -c 'git commit -m x'"),
    # A command the guard cannot split into shell words.
    ("input", "echo 'an open quote"),
    ("input", 'echo "an open quote'),
    ("input", "echo $(true"),
    ("input", "cat <<EOF\na heredoc with no closing line"),
    # Decision 64: a comment whose line ends in a backslash. The shell runs the next line; the
    # guard joins the two, so it would read that line as more of the comment.
    ("input", "# note\\\nrm x"),
    ("input", "# note\\\ngit clean -fd"),
    ("input", "true # note\\\nrm x"),
    ("input", "true;# note\\\nrm x"),
    ("input", "(# note\\\nrm x)"),
    ("input", "# note\\\\\\\nrm x"),                       # three backslashes: odd
    ("input", "sh -c '# note\\\nrm x'"),
    ("input", "sh <<'EOF'\n# note\\\nrm x\nEOF"),
    # Text in quotes that looks like such a comment: false refusals the README accepts.
    ("input", "gh pr create --title 'Fix #12, and #13' \\\n  --body-file body.md"),
    ("input", "grep -c ' # ' notes.txt \\\n  other.txt"),
    ("R1", "# note\\\\\nrm x"),                              # two: the next line is read
]

# Ordinary commands from the PR #34 sessions, as the prompt, CLAUDE.md and the
# memory index name them: every row must pass.
PASSES = [
    "git rev-parse --verify -q 'feat/agentic-pipeline^{commit}'",
    "git diff --name-only feat/agentic-pipeline..HEAD -- CLAUDE.md tools/delete-guard/bash_guard.py",
    "git diff --quiet feat/agentic-pipeline..HEAD -- . ':(exclude)CLAUDE.md' ':(exclude)tools/delete-guard/bash_guard.py'",
    "git diff --numstat c042fc9..HEAD -- CLAUDE.md",
    "git log --oneline -5 -- ui-spa/src",
    "git show HEAD:CLAUDE.md | sed -n '150,180p'",
    "git switch -q task/delete-guard 2>/dev/null",
    "git push -u origin task/delete-guard",
    "git -C ui-spa log --oneline -1",
    "git worktree list",
    "git add CLAUDE.md &&\n  git commit -q -m 'Docs: one line'",
    "git commit -m 'Docs: a commit with nothing before it'",
    "git commit -m \"$(cat <<'EOF'\nSubject\n\nBody; with a semicolon | and a pipe.\nEOF\n)\"",
    "git commit -m \"$(cat <<'EOF'\nSay \"hi\"; it's fine.\nEOF\n)\"",
    "git commit -q -F \"$S/message.txt\"",
    # Decision 55: a message that names one of R1's words, written to the temp folder first.
    "git add CLAUDE.md && git commit -q -F /private/tmp/claude-501/commit-message.txt",
    "pytest -q 2>&1 && git commit -m x",
    "cd ui-spa && npx vitest run src/review/gate.test.tsx && cd .. && git add ui-spa/src/x.ts && git commit -m x",
    "git commit -m 'Confirm the arm and the form'",
    # Finding 8: a commit that is first or after && in the text it runs in; message heredocs.
    "true && sh -c 'git commit -m x'",
    "git add x && git commit -F - <<'EOF'\nSubject\n\nfalse; git commit is prose here.\nEOF",
    "cat > \"$S/m.txt\" <<'EOF'\nrun the tests; then git commit\nEOF",
    # Re-check 2, finding 4, stated by decision 70: a heredoc piped into a shell is read as that
    # shell's own text, and the pipe itself is not counted.
    "cat <<'EOF' | bash\ngit add docs/x && git commit -m x\nEOF",
    # Plain git rm, finding 17's forms included.
    "git rm docs/old-note.md",
    "git rm -q -- docs/old-note.md",
    "git rm -r --cached docs/old",
    "git rm -n docs/old-note.md",
    "command git rm docs/x",
    "git rm -- -draft",
    "git rm docs/old-note.md 2>/dev/null",
    "git rm docs/old-note.md && cd ui-spa && npm test",       # the directory change comes after
    # Decision 64's partners: a real continuation, a # inside a word, and a comment that ends in
    # two backslashes, which the shell and the guard both end at the line break.
    "git log --oneline \\\n  -5 -- ui-spa/src",
    "echo a#b\\\nc",
    "# note\\\\\ngit log --oneline -1",
    "grep -c '#include' notes.txt \\\n  other.txt",
    # Re-check 2, finding 3's partners: a # inside a word before a plain && chain, and a # that does
    # start a comment, after a word with an escape in it, an escaped backslash, a $( ) or a ( ).
    r"git add -- Issue\ #34.md && git commit -m update",
    r"ls a\ b # note; git commit -m x",
    r"ls a\\ # note; git commit -m x",
    "ls $(pwd) # note; git commit -m x",
    "(ls)# note; git commit -m x",
    # Decision 55: R1's words joined to an underscore, a dot or a hyphen are not hits.
    "cat docs/rm_notes.md",
    "ls src/_rm",
    "echo trash_file",
    "docker run --rm alpine true",
    "git archive HEAD -- src tests ':(glob)evals/*.py' | tar -x -C \"$S/copy\"",
    "PYTHONDONTWRITEBYTECODE=1 ~/.venvs/discharge-313/bin/python -m pytest -p no:cacheprovider -q tests/test_status.py",
    "REVIEW_FIXTURES_WRITE=1 ~/.venvs/discharge-313/bin/python -m pytest -p no:cacheprovider -q tests/test_review_view_fixtures.py",
    "caffeinate -i -t 3600 ~/.venvs/discharge-313/bin/python -m pytest -p no:cacheprovider -q tests/test_ws7_runner.py",
    "cd ui-spa && npx vitest run src/review/gate.test.tsx",
    "cd ui-spa && npx tsc -b",
    "cd ui-spa && npm run build",
    "cd ui-spa && npm test 2>&1 | tail -20",
    "sed -i '' 's/old words/new words/' docs/WS7-RUNBOOK.md",
    "~/.venvs/discharge-313/bin/python - <<'EOF'\nfrom pathlib import Path\n"
    "p = Path('docs/x.md')\np.write_text(p.read_text().replace('a', 'b'))\nEOF",
    "~/.venvs/discharge-313/bin/python - <<'EOF'\nimport json\n"
    "with open('ui-spa/src/review/fixtures/view.json') as f:\n    print(len(json.load(f)))\nEOF",
    "~/venv-cfnlint/bin/cfn-lint --non-zero-exit-code error infra/template.yaml infra/web-template.yaml infra/eval-template.yaml",
    "~/.venvs/discharge-313/bin/python src/canary/build_scenarios.py --check",
    "shasum -a 256 tools/delete-guard/install.sh",
    "S=$(mktemp -d \"$TMPDIR/dg.XXXX\") && echo \"$S\"",
    "mkdir -p \"$S/copy/tests\" && cp tests/test_delete_guard.py \"$S/copy/tests/\"",
    "mv \"$S/a.txt\" \"$S/b.txt\"",
    "lsof -i :5173",
    "grep -n 'warm' CLAUDE.md",
    f"~/.venvs/discharge-313/bin/python -I -S '{INSTALLED}/delete.py' \"$S/copy\"",
]


@pytest.mark.parametrize("rule,command", REFUSED, ids=[f"{r}:{c[:40]}" for r, c in REFUSED])
def test_refused(rule, command):
    code, err = guard(command)
    assert code == 2, err
    assert f"refused, {rule}:" in err, err


@pytest.mark.parametrize("command", PASSES, ids=[c[:50] for c in PASSES])
def test_passes(command):
    code, err = guard(command)
    assert (code, err) == (0, "")


@pytest.mark.parametrize("cwd,command,refused", [
    ("repo/docs", "git rm -r _local", True),
    ("repo/evals", "git rm -r Runs", True),
    ("repo/docs", "git rm -r .", True),
    ("repo/docs", "git rm old-note.md", False),
    ("repo/ui-spa", "git rm src/x.ts", False),
])
def test_git_rm_is_judged_from_the_working_folder(cwd, command, refused):
    """Finding 7: a pathspec is joined to the session's working folder before the
    protected names are checked."""
    code, err = guard(command, cwd=cwd)
    assert (code == 2) is refused, err
    if refused:
        assert "refused, RG:" in err, err


# Decision 64: the README's examples of the forms the guard reads differently from the shell.
# (name, working folder, command): every row must get past the guard. A row that is refused
# means that the README's list is out of date. The guard only reads these texts: nothing runs.
LIMITS = [
    ("a folder named through a link", "elsewhere/link-to-docs", "git rm -r _local"),
    ("a folder that ends in a dot", "repo/docs/.", "git rm -r _local"),
    ("a directory change in a quoted eval", "repo", "eval 'cd docs' && git rm -r _local"),
    ("a number taken for a descriptor", "repo", "git -C 2026 >log clean -fd"),
    ("a quoted redirection sign", "repo", "git rm -r ok '>' docs"),
    ("shell text in ANSI quotes", "repo", "bash -c $'false; git commit -m x'"),
    ("a name after an escape in ANSI quotes", "repo", "bash -c $'true\\nrm x'"),
    ("shell text after --", "repo", "bash -c -- 'false; git commit -m x'"),
    ("shell text in a here-string", "repo", "bash <<< 'false; git commit -m x'"),
    ("a substitution quoted in a heredoc for a shell", "repo",
     "bash <<EOF\necho '$(false; git commit -m x)'\nEOF"),
    ("a git rm in a process substitution", "repo", "cat <(git rm file)"),
    ("a closing word indented with spaces", "repo", "cat <<EOF\ntext\n  EOF"),
    ("a closing word followed by a space", "repo", "cat <<EOF\ntext\nEOF "),
    ("another language's comment, joined to a word", "repo",
     "python -c 'a=1# note\\\nos.remove(\"x\")'"),
    ("a # inside a pattern's brackets", "repo", "[[ $t =~ (#[0-9]+) ]]; git commit -m x"),
    ("a # after a process substitution", "repo", "cat <(ls)#x; git commit -m x"),
    ("a # inside an unquoted expansion", "repo", "echo ${x:-a #b}; git commit -m x"),
    ("a delete in an unusual spelling after such a #", "repo", "cat <(ls)#x; git -C 'work tree' clean -fd"),
    ("a directory change after such a #", "repo", "cat <(ls)#x && cd docs\ngit rm -r _local"),
]


@pytest.mark.parametrize("cwd,command", [(w, c) for _, w, c in LIMITS], ids=[n for n, _, _ in LIMITS])
def test_a_form_the_readme_lists_as_a_limit_gets_past(cwd, command):
    assert guard(command, cwd=cwd) == (0, "")


def test_a_closing_word_followed_by_a_tab_gets_past_too():
    assert guard("cat <<EOF\ntext\nEOF\t") == (0, "")


def test_the_readme_gives_each_limit_that_the_table_tests():
    """Decision 64: so that the README's examples and the table cannot drift apart. A
    command of several lines is given line by line."""
    section = (TOOL / "README.md").read_text().split("## What it cannot catch")[1].split("\n## ")[0]
    lines = {line for _, _, command in LIMITS for line in command.split("\n")}
    assert [line for line in sorted(lines) if f"`{line}`" not in section] == []


def test_a_comment_refusal_says_why():
    code, err = guard("# note\\\nrm x")
    assert code == 2 and "refused, input:" in err, err
    assert "a comment's line ends in a backslash" in err and "the shell runs the next line" in err, err


def test_what_git_rm_keeps_in_history(tmp_path):
    """Re-check 1, finding 14: the README's two sentences about git rm, shown by git
    itself in a repository of the test's own. Without --cached, git removes only a
    file identical to the tip, with nothing staged. With it, a newly added file
    leaves the index only: no commit holds it, and the one on disk is the only copy."""
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)

    for name in ("same.txt", "edited.txt", "staged.txt"):
        (tmp_path / name).write_text(f"{name}\n")
    assert git("init", "-q").returncode == 0
    assert git("add", "same.txt", "edited.txt", "staged.txt").returncode == 0
    done = git("commit", "-q", "-m", "one")
    assert done.returncode == 0, done.stderr
    (tmp_path / "edited.txt").write_text("changed\n")
    (tmp_path / "staged.txt").write_text("changed\n")
    assert git("add", "staged.txt").returncode == 0
    for name in ("edited.txt", "staged.txt"):
        assert git("rm", name).returncode != 0 and (tmp_path / name).exists()
    assert git("rm", "same.txt").returncode == 0 and not (tmp_path / "same.txt").exists()
    assert git("show", "HEAD:same.txt").stdout == "same.txt\n"
    assert "same.txt" in git("diff", "--cached", "--name-only").stdout

    new = tmp_path / "new.txt"
    new.write_text("never committed\n")
    assert git("add", "new.txt").returncode == 0
    assert git("rm", "new.txt").returncode != 0 and new.exists()
    assert git("rm", "--cached", "new.txt").returncode == 0
    assert new.read_text() == "never committed\n"
    assert git("log", "--all", "--oneline", "--", "new.txt").stdout == ""
    assert "new.txt" not in git("diff", "--cached", "--name-only").stdout
    assert git("add", "new.txt").returncode == 0
    assert "new.txt" in git("diff", "--cached", "--name-only").stdout


def test_a_delete_refusal_names_the_delete_script_and_the_temp_folder():
    code, err = guard("rm -rf x")
    root = os.path.realpath(f"/tmp/claude-{os.getuid()}")
    assert code == 2
    assert DELETE_COMMAND in err and f"only inside {root}" in err
    assert "ask Shina" in err and "Do not route it another way." in err


def test_an_r1_refusal_says_how_to_commit_a_message_that_names_the_word():
    code, err = guard("git commit -m 'drop the rm calls'")
    assert code == 2 and "refused, R1:" in err and "git commit -F" in err, err


def test_a_commit_refusal_says_how_to_chain_it():
    code, err = guard("pytest -q; git commit -m x")
    assert code == 2 and "after && only" in err and "Do not route it another way." in err


@pytest.mark.parametrize(
    "stdin",
    ["", "not json", "[]", json.dumps({"tool_name": "Bash"}),
     "NO-COMMAND", "COMMAND-NOT-TEXT"],
    ids=["empty", "not-json", "a-list", "no-tool-input", "no-command", "command-not-text"],
)
def test_input_it_cannot_read_is_refused(stdin):
    if stdin == "NO-COMMAND":
        stdin = json.dumps(call(None))
    elif stdin == "COMMAND-NOT-TEXT":
        stdin = json.dumps({**call("ls"), "tool_input": {"command": 123}})
    code, err = run_guard(stdin)
    assert code == 2 and "could not read" in err, err


def test_unreadable_input_is_refused_even_outside_the_scope():
    """With no readable input, the guard cannot tell where it is: it refuses."""
    assert run_guard("not json", project="elsewhere")[0] == 2


def test_a_command_that_is_not_text_is_refused_outside_the_scope_too():
    """Finding 11: the input is checked before the scope."""
    stdin = json.dumps({**call("ls", cwd="elsewhere"), "tool_input": {"command": 123}})
    code, err = run_guard(stdin, project="elsewhere")
    assert code == 2 and "could not read" in err, err


@pytest.mark.parametrize("cwd", ["MISSING", "", 123, None, "relative/folder"],
                         ids=["missing", "empty", "a-number", "null", "relative"])
def test_a_call_that_names_no_usable_folder_is_refused(cwd):
    """Finding 11: no CLAUDE_PROJECT_DIR, and no usable cwd: the guard cannot tell
    where the command runs, so it refuses."""
    data = call("rm x")
    if cwd == "MISSING":
        del data["cwd"]
    else:
        data["cwd"] = cwd
    code, err = run_guard(json.dumps(data), project=None)
    assert code == 2 and "cannot tell where" in err, err


def test_monitor_commands_are_checked_too():
    assert guard("rm -rf x", tool="Monitor")[0] == 2
    assert guard("tail -f build.log | grep --line-buffered ERROR", tool="Monitor") == (0, "")


def test_a_websocket_monitor_runs_no_shell_and_passes():
    assert guard(None, tool="Monitor") == (0, "")


@pytest.mark.parametrize(
    "project,cwd,refused",
    [
        ("repo", "repo", True),
        ("review", "review", True),
        ("elsewhere", "repo", True),                       # either place in scope is enough
        ("repo", "elsewhere", True),
        (None, "repo/ui-spa", True),
        ("repo/.claude/worktrees/w1", "repo/.claude/worktrees/w1", True),
        (None, "repo/not-made-yet", True),                 # its folder is inside
        (None, "elsewhere/link-to-repo", True),            # a link into the repository
        ("elsewhere", "elsewhere", False),
        (None, "elsewhere", False),
        ("repo-old", "repo-old", False),
    ],
)
def test_scope(project, cwd, refused):
    code, _ = guard("rm -rf x", project=project, cwd=cwd)
    assert code == (2 if refused else 0)


@pytest.mark.parametrize("project,cwd", [(None, "MIXED"), ("MIXED", "elsewhere")],
                         ids=["cwd", "project"])
def test_another_spelling_of_the_project_folder_is_in_scope(project, cwd):
    """Finding 15: on a case-insensitive volume, a mixed-case spelling is the same
    folder. The guard compares file identity, so it is inside the scope."""
    if not HOME["case_insensitive"]:
        pytest.skip("this volume is case-sensitive: the mixed-case spelling is another folder")
    mixed = os.path.join(HOME["path"], "projects", "AI-Discharge-Summary")
    data = call("rm -rf x", cwd=None if cwd == "MIXED" else cwd)
    if cwd == "MIXED":
        data["cwd"] = mixed
    env = env_for(None)
    if project == "MIXED":
        env["CLAUDE_PROJECT_DIR"] = mixed
    done = subprocess.run([sys.executable, "-I", "-S", str(GUARD)], input=json.dumps(data),
                          capture_output=True, text=True, env=env, timeout=60)
    assert done.returncode == 2, done.stderr


AUDIT = r"""
import __future__, json, os, pkgutil, re, runpy, shlex, sys
# The standard-library modules the guard imports are loaded first: loading code
# is the interpreter's work, not the guard reading a file.
seen, code = [], None
WATCH = ("open", "os.listdir", "os.scandir", "socket.connect", "socket.getaddrinfo",
         "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn")
def note(event, args):
    if event in WATCH:
        seen.append([event, str(args[0]) if args else ""])
sys.addaudithook(note)
try:
    runpy.run_path(sys.argv[1], run_name="__main__")
except SystemExit as stop:
    code = stop.code
print(json.dumps({"code": code, "seen": [s for s in seen if s[1] != sys.argv[1]]}))
"""


@pytest.mark.parametrize("command,code", [("rm -rf x", 2), ("git log --oneline -1", 0),
                                          ("git rm docs/old-note.md", 0)])
def test_it_opens_no_file_and_starts_nothing(tmp_path, command, code):
    """Decision 43: the input names the session transcript; the guard never opens it,
    nor any other file, and starts no process and no connection (audit hooks)."""
    assert GUARD.is_file(), f"the guard is missing: {GUARD}"
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text("{}\n")
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", AUDIT, str(GUARD)],
        input=json.dumps(call(command, transcript=str(transcript))),
        capture_output=True, text=True, env=env_for("repo"), timeout=60,
    )
    report = json.loads(done.stdout)
    assert report == {"code": code, "seen": []}, done.stderr


@pytest.mark.parametrize("script", [GUARD, DELETE], ids=["bash_guard.py", "delete.py"])
def test_no_reads_and_no_network_in_the_source(script):
    """No file is read: no built-in open (delete.py's os.open opens folders, to hold
    them), and no network or process."""
    text = script.read_text()
    assert not re.search(r"(?<![\w.])open\(|fdopen|read_text|read_bytes", text)
    for word in ("socket", "urllib", "subprocess", "transcript", "http"):
        assert word not in text, word


# The managed-settings hook. What install.sh and uninstall.sh pin and check is in
# tests/test_delete_guard_installers.py.

HOOK_COMMAND = f"\"$HOME/.venvs/discharge-313/bin/python\" -I -S '{INSTALLED}/bash_guard.py' || exit 2"


def test_managed_settings_hold_the_hook_and_nothing_else():
    data = json.loads((TOOL / "managed-settings.json").read_text())
    assert list(data) == ["hooks"] and list(data["hooks"]) == ["PreToolUse"]
    [entry] = data["hooks"]["PreToolUse"]
    assert entry["matcher"] == "Bash|Monitor" and set(entry) == {"matcher", "hooks"}
    assert entry["hooks"] == [
        {"type": "command", "command": HOOK_COMMAND, "timeout": 10, "onFailure": "block"}
    ]


# Option (c) and decision 53, on an invented stand-in for the policy.

DENY_WRITE = [
    "      ],",
    '      "denyWrite": [',
    '        "~/Projects/ai-discharge-summary/evals/runs",',
    '        "~/Projects/ai-discharge-summary/evals/calibration",',
    '        "~/Projects/ai-discharge-summary/docs/_local"',
    "      ]",
]

# Decision 53: Edit() denies for the guard's interpreter, after the policy's last
# Edit() deny for the protected folders (line 41): the venv (G1's C7), and the
# Homebrew Python 3.13 its link resolves into, the opt link and the Cellar folder.
LINE_28 = "      ]"
LINE_41 = '      "Edit(~/Projects/ai-discharge-summary/docs/_local/**)",'
INTERPRETER_DENIES = [
    '      "Edit(~/.venvs/discharge-313/**)",',
    '      "Edit(//opt/homebrew/opt/python@3.13/**)",',
    '      "Edit(//opt/homebrew/Cellar/python@3.13/**)",',
]


def stand_in(length=None):
    """An invented stand-in for the policy, valid JSON: line 28 closes its denyRead
    list and line 41 is its last Edit() deny for the protected folders. Nothing in
    it is copied from the real policy."""
    lines = ["{", '  "disableAllHooks": true,', '  "sandbox": {', '    "filesystem": {',
             '      "denyRead": [']
    lines += [f'        "~/invented/read-{n}",' for n in range(6, 27)]
    lines += ['        "~/invented/read-27"', LINE_28, "    }", "  },", '  "permissions": {',
              '    "deny": [']
    lines += [f'      "Read(~/invented/deny-{n}/**)",' for n in range(33, 41)]
    lines += [LINE_41, '      "mcp__*"', "    ]", "  }", "}"]
    return lines if length is None else lines[:length]


def test_the_stand_in_is_valid_json_with_the_two_lines_in_place():
    lines = stand_in()
    json.loads("\n".join(lines))
    assert (lines[27], lines[40]) == (LINE_28, LINE_41)


def awk(tmp_path, lines):
    assert (TOOL / "policy-c.awk").is_file(), "policy-c.awk is missing"   # or a stop would pass vacuously
    policy = tmp_path / "policy.json"
    policy.write_text("".join(f"{line}\n" for line in lines))
    done = subprocess.run(["awk", "-f", str(TOOL / "policy-c.awk"), str(policy)],
                          capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout.splitlines()


def rule(line: str) -> str:
    return json.loads(line.strip().rstrip(","))


def test_option_c_adds_the_write_block_and_the_interpreter_denies_and_nothing_else(tmp_path):
    lines = stand_in()
    code, out = awk(tmp_path, lines)
    assert code == 0
    assert out == lines[:27] + DENY_WRITE + lines[28:41] + INTERPRETER_DENIES + lines[41:]
    before, after = json.loads("\n".join(lines)), json.loads("\n".join(out))
    expected = copy.deepcopy(before)
    expected["sandbox"]["filesystem"]["denyWrite"] = [rule(line) for line in DENY_WRITE[2:5]]
    deny = expected["permissions"]["deny"]
    at = deny.index(rule(LINE_41)) + 1
    deny[at:at] = [rule(line) for line in INTERPRETER_DENIES]
    assert after == expected


@pytest.mark.parametrize("deny", INTERPRETER_DENIES, ids=["venv", "opt-link", "cellar"])
def test_each_interpreter_deny_is_present_after_option_c(tmp_path, deny):
    code, out = awk(tmp_path, stand_in())
    assert code == 0 and out.count(deny) == 1
    assert rule(deny) in json.loads("\n".join(out))["permissions"]["deny"]


def test_the_interpreter_the_hook_runs_is_covered_by_an_edit_deny(tmp_path):
    """Finding 19: from the real hook and the real policy change, not from constants
    in this file. The hook runs "$HOME/<path>"; some Edit(~/<folder>/**) rule that
    policy-c.awk adds must cover <path>."""
    hook = json.loads((TOOL / "managed-settings.json").read_text())
    command = hook["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    interpreter = re.match(r'"\$HOME/([^"]+)"', command).group(1)
    code, out = awk(tmp_path, stand_in())
    assert code == 0
    added = set(json.loads("\n".join(out))["permissions"]["deny"]) - set(
        json.loads("\n".join(stand_in()))["permissions"]["deny"])
    folders = [m.group(1) for r in added if (m := re.fullmatch(r"Edit\(~/(.+)/\*\*\)", r))]
    assert any(interpreter.startswith(folder + "/") for folder in folders), (interpreter, folders)


@pytest.mark.parametrize("line28", ["      ],", "    },", "line 28"])
def test_option_c_stops_when_line_28_is_not_the_reviewed_one(tmp_path, line28):
    lines = stand_in()
    lines[27] = line28
    assert awk(tmp_path, lines)[0] != 0


@pytest.mark.parametrize("line41", ['      "mcp__*",', LINE_41.rstrip(","), "line 41"])
def test_option_c_stops_when_line_41_is_not_the_reviewed_one(tmp_path, line41):
    lines = stand_in()
    lines[40] = line41
    assert awk(tmp_path, lines)[0] != 0


@pytest.mark.parametrize("length", [19, 30], ids=["before-28", "before-41"])
def test_option_c_stops_on_a_short_file(tmp_path, length):
    assert awk(tmp_path, stand_in(length))[0] != 0
