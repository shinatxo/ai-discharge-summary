# The delete guard

Decision 51 (20 Dec 2026), Backlog 7. The rule for deletes failed three times as a written rule
(decisions 43, 45 and 49), so the guard makes it mechanical: Claude Code refuses the command
before it runs. CLAUDE.md section (h3) gives the rule itself.

This folder is the reviewed source. The copy that runs is installed outside every working tree,
so it applies on every branch and in every worktree from the first session after install.

## What it is

- `bash_guard.py` is a `PreToolUse` hook on the Bash and Monitor tools. Claude Code passes it the
  tool call as JSON on stdin. It exits 0 to let the command run, or 2 to refuse it, and writes the
  reason to stderr for the session. It reads stdin and its environment, nothing else: no file, no
  network, no state. It acts only when the session's project folder or working folder is inside
  `~/Projects/ai-discharge-summary` or `~/Projects/ai-discharge-review`.
- `delete.py` is the one way a session deletes. It deletes only inside Claude Code's temp folder,
  `/tmp/claude-<uid>` (on Shina's Mac, `/private/tmp/claude-501`), and refuses everything else.
  Its docstring lists each refusal.
- `managed-settings.json` holds the hook and nothing else. The hook has `"onFailure": "block"`, a
  10 s timeout and `|| exit 2`, so a crash or a timeout refuses rather than lets through.
  `onFailure` needs Claude Code v2.1.295 or later.
- `policy-c.awk` is the policy change, applied to `~/.claude/discharge-policy.json`. It makes two
  additions:
  - option (c), G1's write block (its C1): `denyWrite` for the three protected folders;
  - decision 53's `Edit()` denies for the guard's interpreter. One covers the venv (G1's C7).
    The others cover the Homebrew Python 3.13 its link resolves into: the opt link and the
    Cellar folder.
- `install.sh` and `uninstall.sh` are the scripts Shina runs. A Claude session never runs them.

## Where it is installed, and why there

- The hook goes in `/Library/Application Support/ClaudeCode/managed-settings.json`, and the
  scripts in `/Library/Application Support/ClaudeCode/discharge-guard/`, all root-owned. No tool
  in a session can change them.
- Managed hooks run even though the policy keeps G1's `"disableAllHooks": true`. Only a managed
  `disableAllHooks` turns them off. Every other hook source (user, project, plugins) stays off.

## The interpreter

The guard runs as `~/.venvs/discharge-313/bin/python -I -S`, not under a root-owned interpreter.

Why the venv:

- It is the Python 3.13 the tests run on, so the installed guard runs on the interpreter it was
  tested with.
- Apple's `/usr/bin/python3` hands off to the Xcode or command line tools Python, 3.9 on Shina's
  Mac. Nothing here is tested on it.

The venv's `python` is a link to Homebrew's Python 3.13, under `/opt/homebrew`.

What stops a session from changing the venv or that interpreter:

- Decision 53's three `Edit()` deny rules in the policy:
  - `Edit(~/.venvs/discharge-313/**)`;
  - `Edit(//opt/homebrew/opt/python@3.13/**)`;
  - `Edit(//opt/homebrew/Cellar/python@3.13/**)`.

  In the permission syntax, `~/` is the home folder and `//` an absolute path; a single `/`
  would anchor at the policy's own folder. What these rules cover:
  - Edit rules cover every built-in tool that edits files.
  - Since v2.1.268 a deny applies at both a link's path and its real path.
  - The sandbox applies `Edit()` denies to Bash's writes too.
- Bash: the sandbox lets Bash write only inside the repository, the temp folder and a few tool
  folders. Neither `~/.venvs` nor `/opt/homebrew` is among them.
- `-I -S`: loads no site-packages, no `.pth` file and no `PYTHON*` variable. Only the interpreter
  and its standard library run.

What they do not stop:

- Shina's own commands, such as `brew upgrade`. These run outside a session. After a patch
  upgrade, the guard runs on a Python it was not tested with. After a removal, it fails closed.
- Programs outside Claude Code sessions.
- An edit to the policy itself. In a session, Bash cannot write the policy: the sandbox
  write-denies it. The Write and Edit tools reach it only through the permission check.

If the venv moves, every Bash command in the two folders is refused until it is back. That is
fail closed.

## What it refuses

See the docstring of `bash_guard.py` (rules R1 to R6 and RG). In short:

- deleting programs as commands;
- `find -delete`;
- `git clean` and `git worktree remove`;
- the deleting options of rsync and tar;
- deleting calls written into the command (Python, Node, Perl, Ruby), heredocs included;
- `git rm` beyond its plain form;
- a `git commit` reached other than through `&&`.

Plain `git rm` passes. Git removes only a file that matches HEAD with nothing staged, so the
content stays in history, and the removal shows in the diff.

A known false positive, accepted: prose that names a deleting call, or that puts `rm` where a
command would go, is refused. That covers a commit message or a grep pattern. Commit such a
message with `git commit -F` and a file written with the Write tool.

## What it cannot catch

It stops habits, not an adversary:

- a script written with the Write tool and then run;
- programs the session starts: test fixtures, npm scripts, and `npm run build`, which empties
  `ui-spa/dist`;
- a disguised delete: variables, base64, getattr;
- overwrites that are not deletes: `>`, `cp`, `mv`, `sed -i`, `git checkout --`, `git restore`,
  `git reset --hard`, `git stash drop`, and the Write and Edit tools;
- sessions outside the two folders, Codex, and Shina's own `!` commands.

The sandbox's write rules still hold in those cases. With option (c), they write-deny the three
protected folders as a sandbox rule of their own. The docs say the policy's `Edit()` deny rules
already reach Bash writes, so (c) duplicates that block at the sandbox level.

## Tests

`tests/test_delete_guard.py` feeds the guard a table of commands, as the harness feeds them. It
also checks the hook file, the sha256s the installers check, and option (c) on an invented
stand-in for the policy. `tests/test_delete_script.py` runs the delete script against a temp
folder of pytest's.

## Install, check and remove (Shina)

1. Install from the reviewed commit, with the one line in the PR body.
2. The live check, in a claude-discharge session: an `rm` of a throwaway scratch file must be
   refused. That refusal is the proof that the guard runs. `/hooks` may still say hooks are off,
   because of the policy. That is recorded, not counted as a failure.
3. To remove it:
   `sudo sh '/Library/Application Support/ClaudeCode/discharge-guard/uninstall.sh'`
   It takes away only what `install.sh` put there, and puts the old policy back.
