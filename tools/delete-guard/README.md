# The delete guard

Decision 51 (20 Dec 2026), Backlog 7, with decisions 53, 54, 55, 57, 64, 67 and 70. The rule for deletes
failed three times as a written rule (decisions 43, 45 and 49), so the guard makes it mechanical for
ordinary commands: Claude Code refuses them before they run (decision 57). CLAUDE.md section (h3)
gives the rule itself.

This folder is the reviewed source. The copy that runs is installed outside every working tree, so
it applies on every branch from the first session after install.

Where it acts: in sessions whose project folder or working folder is inside
`~/Projects/ai-discharge-summary` or `~/Projects/ai-discharge-review`. A worktree inside them (such
as `.claude/worktrees/w1`) is covered. A worktree outside them (such as `../wt`) is not.

## What it is

- `bash_guard.py` is a `PreToolUse` hook on the Bash and Monitor tools.
  - Claude Code passes it the tool call as JSON on stdin. It exits 0 to let the command run, or 2
    to refuse it, and writes the reason to stderr for the session.
  - It opens no file. It reads stdin and its environment, and looks up folders' identity (stat)
    to decide the scope. No network, no state.
  - Some calls are refused wherever they come from: a call it cannot read, a command that is not
    text, and a call that names neither a project folder nor a working folder as an absolute path.
  - Otherwise it acts only inside the two folders, judged by file identity (device and inode). So
    another spelling of the same folder counts too: a mixed-case one on the Mac's volume, or a
    path through a link.
- `delete.py` is how a session deletes anything but a tracked file.
  - It deletes only what it finds inside Claude Code's temp folder, `/tmp/claude-<uid>` (on Shina's
    Mac, `/private/tmp/claude-501`), when it checks, and refuses the rest. It trusts that no other
    process changes that folder meanwhile. Its docstring lists each refusal.
  - The temp folder must be a real folder that Shina owns.
  - A path with a `..` part, or with a link anywhere in it, is refused. That includes a link given
    as the argument itself, which is stricter than a4b35fa: delete the folder that holds the link.
  - A path that ends in `/` or `/.` is refused unless it names a folder.
  - It checks every argument, then checks every entry again, before it removes any.
  - It removes each entry through the folder it held open from the check, never through the path
    again.
- `managed-settings.json` holds the hook and nothing else.
  - The hook has `"onFailure": "block"`, a 10 s timeout and `|| exit 2`, so a crash or a timeout
    refuses rather than lets through.
  - `onFailure` needs Claude Code v2.1.295 or later.
- `policy-c.awk` is the policy change, applied to `~/.claude/discharge-policy.json`. It makes two
  additions:
  - option (c), G1's write block (its C1): `denyWrite` for the three protected folders;
  - decision 53's `Edit()` denies for the guard's interpreter. One covers the venv (G1's C7).
    The others cover the Homebrew Python 3.13 its link resolves into: the opt link and the
    Cellar folder.
- `install.sh` and `uninstall.sh` are the scripts Shina runs. A Claude session never runs them.
  - Each makes its checks before it changes anything. install.sh also compares what it installed,
    and the policy, with their pins before it lets go of recovery.
  - Only one install.sh runs at a time. Its lock leaves no file and ends with the script.
  - Each reads and writes the policy's content as Shina (`sudo -u`), through a temp file beside it
    and a rename, and refuses a policy that is a link.
  - Both trust that no other program writes the policy while they run (decision 70), as the delete
    script trusts the temp folder. Shina runs them with every Claude Code session closed. If one does
    write it, its policy can be overwritten:
    - between install.sh's last look at the policy and its rename;
    - while recovery puts the old one back;
    - between uninstall.sh's checks and its rename.

    One put there just after the old policy is back stays, but leaves no copy of the old one.

    They trust the same of the names they use beside the policy (decision 74). A pipe or a device that
    another program makes at the kept copy's name, after install.sh's checks, is not refused: it takes
    the copy, or holds the run up. The policy is not touched until the copy's sha256 matches.
  - If a step fails after install.sh's changes began, or Ctrl-C ends it there, it puts the old
    policy back and removes what that run made (decision 67).
    - It goes by what the policy holds, not by a record that Ctrl-C can leave out of date. A policy
      that something else had put there before its last look is left as it is.
    - The kept copy is a file of its own, so writing into the policy never reaches it (decision 70).
      It goes only when the policy has the same sha256 as it. Otherwise it may be the last copy of
      the old policy: it stays, and install.sh says where.
  - Recovery and uninstall.sh remove the hook first, and its scripts only once it is gone (decision
    70). So stopping either part-way never leaves the hook without its script, which would refuse
    every Bash and Monitor call on the Mac. If the hook cannot be removed, its scripts stay, and
    the message says so.
  - Ctrl-C can leave some of install.sh's work behind. The old policy is safe each time: it is in
    place, or at the kept copy's path.
    - While install.sh is still checking: `discharge-policy.json.guard-new`.
    - Just after the kept copy or a folder is made, before install.sh has noted it: that copy or
      folder. A copy that stops part-way, on a full disk say, stays too. install.sh says where it is.
    - A second Ctrl-C, during recovery: what recovery had not yet undone, installed files included.

    The next run stops because they are there, until they are gone.
  - uninstall.sh needs the kept copy. It checks every file it removes against its pinned sha256,
    and reports success only after the restored policy's sha256 matches.
  - Ctrl-C can leave uninstall.sh's work half done, and its next run then stops at a check. The old
    policy is not lost: it is in place, or still at the kept copy's path. The last resort below
    takes the hook away.
  - A folder that holds other files is reported as left. Any other failure to remove one is an
    error, with a non-zero exit. By then uninstall.sh has removed itself, so the error says what
    holds and gives the command that removes the folder (decision 64).

## Where it is installed, and why there

- The hook goes in `/Library/Application Support/ClaudeCode/managed-settings.json`, and the
  scripts in `/Library/Application Support/ClaudeCode/discharge-guard/`, all root-owned. A session
  runs as Shina, who has no write permission there.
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
  - The permissions page says Edit rules cover every built-in tool that edits files.
  - Since v2.1.268 a deny applies at both a link's path and its real path.
  - The sandbox applies `Edit()` denies to Bash's writes too.
- Bash: the sandbox lets Bash write only inside the repository, the temp folder and a few tool
  folders. Neither `~/.venvs` nor `/opt/homebrew` is among them.
- `-I -S`: loads no site-packages, no `.pth` file and no `PYTHON*` variable. Only the interpreter
  and its standard library run.

What they do not stop:

- Shina's own commands, such as `brew upgrade`. These run outside a session. After a patch
  upgrade, the guard runs on a Python it was not tested with.
- Programs outside Claude Code sessions.
- An edit to the policy itself. In a session, Bash cannot write the policy: the sandbox
  write-denies it. The Write and Edit tools reach it only through the permission check.

### If the venv's Python is missing or broken (finding 18, accepted)

The hook starts the venv's Python before the guard can check the scope. So if that Python is
missing or broken, every Bash and Monitor call in every Claude Code session on the Mac is refused,
not only in the two folders. That lasts until the venv is rebuilt or uninstall.sh is run. Decision
54 documents and accepts this.

Recovery, for Shina, in a terminal outside Claude Code:

1. Rebuild the venv at the same path with Homebrew's Python 3.13:
   `python3.13 -m venv ~/.venvs/discharge-313`. The guard needs only the interpreter and its
   standard library; the test suite needs its packages installed again.
2. Or remove the guard:
   `sudo sh '/Library/Application Support/ClaudeCode/discharge-guard/uninstall.sh'`.
3. The last resort (decision 55), if uninstall.sh cannot run, for instance because the kept copy
   is lost too: `sudo rm '/Library/Application Support/ClaudeCode/managed-settings.json'`.
   - That takes the hook away.
   - The policy keeps the guard's additions, the `denyWrite` block and the three `Edit()` denies.
     They do no harm without the hook.
   - The old policy can be rebuilt from the new one (decision 70). Lines 28 to 32 and 47 to 49 are what
     `policy-c.awk` adds. This line takes them out, writes the rest to a new file beside the policy,
     and checks its sha256. `OK` means that the file it names is the old policy. Each run makes a file
     of its own, so a second run leaves the first one's alone (decision 74):
     `p=~/.claude/discharge-policy.json; n=$(mktemp "$p.rebuilt.XXXXXX") && sed -e 28,32d -e 47,49d "$p" > "$n" && echo "4c15108ca21ec09d749aff6843d2230537ad2283af42176d4cd2874a8007f242  $n" | shasum -a 256 -c`

## What it refuses

See the docstring of `bash_guard.py` (rules R1 to R6 and RG). In short:

- A comment whose line ends in an odd number of backslashes (decision 64). The shell runs the next
  line. The guard joins continued lines before it reads them, so it would take that line for more
  of the comment.
- R1: the name of a deleting program (`rm`, `rmdir`, `unlink`, `srm`, `shred`, `trash`, `rimraf`)
  as a word anywhere in the text once continued lines are joined, and as a shell word the guard
  reads, once quotes and escapes are removed.
  - A word here has no letter, digit, underscore, dot or hyphen beside it. So `rm_notes`, `_rm`,
    `trash_file`, `rm-notes.md`, `--rm` and `x.rm(` are not hits.
  - The one exception is the `rm` of a plain `git rm`, which RG checks.
  - A Node named import of `rm` is caught here too.
- R2: `find -delete`.
- R3: `git clean` and `git worktree remove`, with git's own options and quoted folders before them.
- R4: the deleting options of rsync and tar (`--delete*`, `--remove-source-files`,
  `--remove-sent-files`, `--remove-files`).
- R5: the deleting calls it knows, heredocs included: Python, Node, Perl (`remove_tree`) and Ruby
  (the `FileUtils` rm and remove family, `File.delete` and `Dir.delete`, each with a dot or `::`).
- RG: `git rm` beyond its plain form.
- R6: a `git commit` that is not first or after `&&` only. This holds in the command itself and in
  these shell texts: `sh -c` and `bash -c` strings, `eval` strings, `$( )` and backticks, and
  heredocs fed to a shell. A message heredoc (`git commit -F - <<EOF`, `cat <<EOF > file`) is data.
  - A heredoc piped into a shell (`cat <<'EOF' | bash`) is read as that shell's own text, as in
    `bash <<'EOF'`. So a commit that is first or after `&&` in it passes: the pipe itself is not
    counted.
- A command it cannot split into shell words: an open quote, an open `$(`, or a heredoc without
  its closing line (one whose closing word is indented with spaces, or followed by a space or a
  tab, passes).

Plain `git rm`:

- Without `--cached`, git removes a file only when it is identical to the tip of the branch, with
  nothing staged. So its content stays in history, and the removal shows in the diff.
- With `--cached`, git changes only the index and leaves the file on disk. For a newly added file
  that was never committed, that undoes the `git add`: history holds no copy, the diff no longer
  shows the file, and the one on disk is the only copy. `git add` stages it again.
- Plain means written as `git rm` at the start of a command, after plain assignments or `command`
  only, and run from the session's working folder:
  - no git option before `rm`, and no `GIT_` variable;
  - no `cd`, `pushd` or `popd` before it in the command;
  - only `-r`, `-q`, `-n`, `--cached`, `--quiet`, `--dry-run`, `--ignore-unmatch` and `--sparse`;
  - at least one path;
  - every path inside the working folder: no `..`, no absolute path or `~`, no glob, brace,
    `$`, pathspec magic or backslash, and not the whole folder (`.`, `./`, an empty path);
  - every path clear of the protected folders, joined to the working folder as the session gives
    it and case-folded, and not a folder named `docs` or `evals`.
- `git -C <folder> rm` is refused. Decision 54 treats the folder it acts in as unresolved
  (finding 17).
- A `git rm` inside `sh -c`, `eval` or `$( )` is refused too.

False positives, accepted (decisions 51, 53, 54 and 64):

- Prose that names a deleting program or call is refused, in a commit message or a grep pattern
  for instance.
- A commit message that names one of R1's words is refused in `git commit -m`. Write it with the
  Write tool to a file in Claude Code's temp folder, then run `git commit -F` with that file's path
  (decision 55).
- Text in quotes or a heredoc that looks like a comment whose line ends in a backslash is refused
  (decision 64). The likely case is a command continued over several lines with a ` #` in a quoted
  text on one of them: `gh pr create --title 'Fix #12, and #13' \`. Write it on one line, or give
  the text from a file.
- A `git rm` after an earlier command that has `cd`, `pushd` or `popd` as any word is refused:
  `grep cd notes.txt && git rm docs/old-note.md`. Run the `git rm` by itself.

## What it cannot catch

It is there to stop habit slips in ordinary commands (decision 57). It is not a wall against a
disguised delete:

- a script written with the Write tool and then run;
- programs the session starts: test fixtures, npm scripts, and `npm run build`, which empties
  `ui-spa/dist`;
- a disguised delete: variables, base64, getattr, a name split inside another language's string
  (Python's `'r' 'm'`), git aliases;
- overwrites that are not deletes: `>`, `cp`, `mv`, `sed -i`, `git checkout --`, `git restore`,
  `git reset --hard`, `git stash drop`, and the Write and Edit tools;
- other programs' move options (`zip -m`, `7z -sdel`) and gzip's default, which replace a file as
  `mv` does;
- a git commit in shell text handed to programs other than sh, bash, zsh, dash, ksh and eval
  (`watch`, `su -c`, `ssh`, a Python subprocess string);
- sessions outside the two folders, Codex, and Shina's own `!` commands.

Forms the guard reads differently from the shell (Codex re-checks, stated as limits by decisions 57,
70, 72 and 73). The guard splits a command nearly as a shell does, not exactly: these are the
differences known so far, not every one.
The tests feed the guard each example here, and each gets past:

- a `git rm` whose working folder is named through a link or ends in a dot (`docs/.`):
  `git rm -r _local` there. The same goes for a directory change in a quoted `eval`:
  `eval 'cd docs' && git rm -r _local`;
- a redirection in an unusual place. After a number among git's own options, the guard takes the
  number for a file descriptor: `git -C 2026 >log clean -fd`. A quoted redirection sign given as a
  path hides the path after it: `git rm -r ok '>' docs`;
- shell text given as `$'...'`, after `--` or by `<<<`:
  - `bash -c $'false; git commit -m x'`
  - `bash -c -- 'false; git commit -m x'`
  - `bash <<< 'false; git commit -m x'`

  A deleting program's name there is still refused, unless an escape stands right before it:
  `bash -c $'true\nrm x'`;
- a `$( )` in single quotes inside an unquoted heredoc fed to a shell. The outer shell runs it
  first: `bash <<EOF`, then `echo '$(false; git commit -m x)'`, then `EOF`;
- a `git rm` in a process substitution, which is judged as a plain one: `cat <(git rm file)`;
- a heredoc whose closing word is indented with spaces, or followed by a space or a tab. The shell
  reads on; the guard takes the heredoc as closed and does not refuse it: `cat <<EOF`, then `text`,
  then `  EOF` or `EOF `;
- another language's comment that starts right after a word and ends in a backslash. To the shell
  `a#b` is one word and not a comment, so the guard joins the lines: `python -c 'a=1# note\`, then
  `os.remove("x")'`;
- a `#` that the shell does not take for a comment. Outside quotes, the guard takes a `#` for one
  where it starts the text or follows a space, a tab, a line break or one of `;&|()`, unless an
  escaped character or a `$( )` ends there. It does not read the rest of that line as a command. A
  deleting word or call in its plain spelling is still refused there, and so is a line that ends in an
  odd number of backslashes. Nothing else on it is. The shell runs on in each of these:
  - `[[ $t =~ (#[0-9]+) ]]; git commit -m x`
  - `cat <(ls)#x; git commit -m x`
  - `echo ${x:-a #b}; git commit -m x`
  - `cat <(ls)#x; git -C 'work tree' clean -fd`
  - `cat <(ls)#x; cd docs`, then `git rm -r _local`.

The delete script trusts that no other process changes the temp folder while it runs (decision 57,
which partly reverses decision 54's ruling on finding 1):

1. a checked folder that is moved before the removal is followed: it checks `a/f.txt`, another
   process moves `a` into the repository, and it deletes `f.txt` there;
2. an entry replaced after its last check is deleted: it checks the folder `b`, another process puts
   a git checkout there under that name, and the checkout goes.

In a session, the sandbox's write rules still hold in those cases. With option (c), they write-deny
the three protected folders as a sandbox rule of their own. The docs say the policy's `Edit()` deny rules
already reach Bash writes, so (c) duplicates that block at the sandbox level. That block covers the
files, not git's index: a `git rm --cached` that got past the guard would still stage the removal,
with the files left on disk.

## Tests

- `tests/test_delete_guard.py` feeds the guard a table of commands, as the harness feeds them,
  under a real home folder in pytest's temp folder. It also checks the hook file, and option (c)
  on an invented stand-in for the policy that is valid JSON.
  - Its `LIMITS` table feeds the guard the examples above of the forms it reads differently from
    the shell. Each must get past, and each must be in this file, so the list cannot go out of date
    unnoticed.
- `tests/test_delete_script.py` runs the delete script against a temp folder of pytest's. Two of its
  tests show the script's two limits.
- `tests/test_delete_guard_installers.py` checks the sha256s the installers pin.
  - It also runs copies of install.sh and uninstall.sh without sudo, against a fixture home, with
    stubs for `id`, `sudo`, `dscl` and `install`. The stubs for `awk`, `cat`, `shasum`, `rmdir` and
    `ls` run the real program, and fail, wait or act only where a test asks. Those for `chmod`, `mv`,
    `mkdir`, `cp` and `rm`, and the one for `sudo` when it starts a shell, run it and then, after the
    one step a test names, interrupt or kill the script, or put another policy in place. Each copy
    differs from the real script in four lines only: the install folder and the two policy sha256s.
  - Five of its tests show what Ctrl-C during the checks leaves, and each way another program's
    policy can be lost or can leave no copy of the old one (decision 70).
  - One runs the line that rebuilds the old policy, as this file gives it, on the stand-in policy.
  - Those runs are for macOS only (dscl and BSD stat), so CI's Ubuntu runner skips them.

## Install, check and remove (Shina)

Before installing or removing, close every Claude Code session: the scripts trust that nothing else
writes the policy meanwhile (decision 70).

1. Install from the reviewed commit, with the one line in the PR body. Over an installed guard,
   remove it first (step 3).
2. The live check, in a claude-discharge session: an `rm` of a throwaway scratch file must be
   refused. That refusal is the proof that the guard runs. `/hooks` may still say hooks are off,
   because of the policy. That is recorded, not counted as a failure.
3. To remove it:
   `sudo sh '/Library/Application Support/ClaudeCode/discharge-guard/uninstall.sh'`
   It takes away only what `install.sh` put there, and puts the old policy back. It needs the kept
   copy, `~/.claude/discharge-policy.json.pre-guard`. Without it, see the last resort above.
