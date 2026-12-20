"""The delete guard (decision 51, 20 Dec 2026): a PreToolUse hook for Claude
Code's Bash and Monitor tools, installed in managed settings (README.md).

Claude Code feeds it the tool call as JSON on stdin. It exits 0 to let the
command run, or 2 to refuse it, with the reason on stderr for the session to
read. A crash refuses too: the hook blocks on failure ("onFailure": "block"),
and its command ends in "|| exit 2".

It acts only when the session's project folder or working folder is inside
SCOPE, and lets everything through elsewhere.

What it refuses, in the order it checks (the refusal quotes the rule):
  R1  rm, rmdir, unlink, srm, shred, trash or rimraf as a command;
  R2  find's -delete;
  R3  git clean, and git worktree remove;
  R4  rsync's --delete options, and --remove-source-files or --remove-files
      (rsync, tar);
  R5  a deleting call written into the command (Python, Node, Perl, Ruby);
  RG  git rm beyond its plain form: -f, --force or any other option outside
      GIT_RM_OPTIONS, a protected folder, or a broad pathspec;
  R6  a git commit reached other than through && (option (b)).
It reads the whole text, heredocs and quoted strings included, so prose that
names a deleting call is refused too. It stops habits, not an adversary: a
disguised delete gets past it, and the sandbox's write rules hold then.

It reads stdin and its environment and nothing else: no file, no network, no
state.
"""

from __future__ import annotations

import json
import os
import re
import sys

SCOPE = ("~/Projects/ai-discharge-summary", "~/Projects/ai-discharge-review")
INSTALLED = "/Library/Application Support/ClaudeCode/discharge-guard"
DELETE_COMMAND = f"~/.venvs/discharge-313/bin/python -I -S '{INSTALLED}/delete.py' PATH..."
PROTECTED = ("evals/runs", "evals/calibration", "docs/_local")

# R1 cuts the text into pieces at every shell separator and every quote, so a
# command inside quotes (sh -c 'rm x') starts a piece of its own, and looks at
# the first word of each piece.
PIECE_EDGES = re.compile(r"[;&|(){}\n`'\"!]")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
DELETERS = {"rm", "rmdir", "unlink", "srm", "shred", "trash", "rimraf"}
# Words that run what comes after them: a deleter anywhere after one is refused.
WRAPPERS = {
    "if", "then", "else", "elif", "do", "while", "until", "time", "exec", "command",
    "builtin", "nohup", "sudo", "doas", "env", "nice", "timeout", "caffeinate",
    "xargs", "find", "-exec", "-execdir", "-ok", "-okdir", "npx", "watch", "stdbuf",
}

FIND_DELETE = re.compile(r"(?<![\w-])-delete(?![\w-])")
# git, then any options, then the subcommand.
GIT = r"\bgit(?:\s+(?:-C|-c|--git-dir|--work-tree|--namespace)\s+\S+|\s+-[\w-]+(?:=\S*)?)*\s+"
GIT_CLEAN = re.compile(GIT + r"(?:clean|worktree\s+remove)\b")
RSYNC = re.compile(r"\brsync\b")
RSYNC_DELETING = re.compile(r"--(?:del\b|delete[\w-]*)")
REMOVE_FILES = re.compile(r"--remove-(?:source-)?files\b")
CALLS = re.compile(
    r"\b(?:unlink|unlinkSync|rmdir|rmdirSync|rmtree|removedirs|rmSync|rimraf)\b"
    r"|\bos\.remove\b|\bfs\.rm\b|\.rm\s*\(|\bpromises\.rm\b|\bFile\.delete\b|\bFileUtils\.rm"
    r"|\bfrom\s+os\s+import\b[^\n]*\bremove\b"
)
GIT_RM = re.compile(GIT + r"rm\b([^;&|\n)]*)")
GIT_RM_OPTIONS = {"-r", "-q", "-n", "--cached", "--quiet", "--dry-run", "--ignore-unmatch", "--sparse", "--"}
GIT_COMMIT = re.compile(GIT + r"commit\b")


def name(word: str) -> str:
    """A command word as the shell finds it: no leading backslash, no folder."""
    return word.lstrip("\\").rsplit("/", 1)[-1]


def r1(text: str) -> str | None:
    for piece in PIECE_EDGES.split(text):
        words = piece.split()
        while words and ASSIGNMENT.match(words[0]):
            words.pop(0)
        if not words:
            continue
        first = name(words[0])
        if first in DELETERS:
            return first
        if first in WRAPPERS:
            for word in words[1:]:
                if name(word) in DELETERS:
                    return f"{name(word)} after {first}"
    return None


def broad(path: str) -> bool:
    return (not path or path in (".", "..") or path.startswith((":", "/", "~"))
            or any(c in path for c in "*?[$`") or ".." in path.split("/"))


def protected(path: str) -> bool:
    p = path.removeprefix("./").rstrip("/")
    return any(p == f or p.startswith(f + "/") or f.startswith(p + "/") for f in PROTECTED)


def git_rm(text: str) -> str | None:
    for match in GIT_RM.finditer(text):
        for arg in match.group(1).split():
            arg = arg.strip("'\"")
            if arg in GIT_RM_OPTIONS or re.fullmatch(r"-[rqn]+", arg):
                continue
            if arg.startswith("-"):
                return f"git rm {arg}"
            if broad(arg):
                return f"git rm {arg}, a broad pathspec"
            if protected(arg):
                return f"git rm {arg}, a protected folder"
    return None


def separators(text: str) -> tuple[list[str], bool]:
    """The separators between commands in text, outside quotes and heredocs, and
    whether text ends inside a quote. A line break counts only after a command:
    a line break after && is still &&."""
    found, quote, i, start = [], None, 0, 0     # start: where the current command began
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c == "\\":                            # an escaped character, or a line continuation
            i += 2
            continue
        if c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|("):
            end = text.find("\n", i)             # a comment: up to the line break
            i = len(text) if end < 0 else end
            continue
        elif text.startswith("<<<", i):
            i += 3
            continue
        elif text.startswith("<<", i):
            heredoc = re.match(r"<<-?\s*(['\"]?)(\w+)\1", text[i:])
            if heredoc:                          # skip its body, up to the closing word
                body = text.find("\n", i)
                closing = re.compile(rf"^[ \t]*{heredoc.group(2)}[ \t]*$", re.M)
                done = closing.search(text, body + 1) if body >= 0 else None
                i = len(text) if done is None else done.end()
                continue
        elif text.startswith(("&&", "||"), i):
            found.append(text[i:i + 2])
            i += 2
            start = i
            continue
        elif c in ";|":
            found.append(c)
            start = i + 1
        elif c == "&":
            if not ((i > 0 and text[i - 1] in "<>") or text[i + 1:i + 2] == ">"):   # not 2>&1
                found.append(c)
                start = i + 1
        elif c == "\n" and text[start:i].strip():
            found.append("a line break")
            start = i + 1
        i += 1
    return found, quote is not None


def commit_chain(text: str) -> str | None:
    for match in GIT_COMMIT.finditer(text):
        found, quoted = separators(text[:match.start()])
        if quoted:
            continue                             # "git commit" inside a quoted string is prose
        other = [s for s in found if s != "&&"]
        if other:
            return f"{other[0]} before git commit"
    return None


def check(text: str) -> tuple[str, str] | None:
    """The rule a command breaks, and how, or None."""
    found = r1(text)
    if found:
        return "R1", found
    if FIND_DELETE.search(text):
        return "R2", "find -delete"
    found = GIT_CLEAN.search(text)
    if found:
        return "R3", " ".join(found.group(0).split())
    deleting = RSYNC_DELETING.search(text)
    if deleting and RSYNC.search(text):
        return "R4", f"rsync {deleting.group(0)}"
    deleting = REMOVE_FILES.search(text)
    if deleting:
        return "R4", deleting.group(0)
    call = CALLS.search(text)
    if call:
        return "R5", call.group(0).strip()
    found = git_rm(text)
    if found:
        return "RG", found
    found = commit_chain(text)
    if found:
        return "R6", found
    return None


def in_scope(call: dict, env) -> bool:
    roots = [os.path.realpath(os.path.expanduser(s)) for s in SCOPE]
    for place in (env.get("CLAUDE_PROJECT_DIR"), call.get("cwd")):
        if isinstance(place, str) and place:
            real = os.path.realpath(place)
            if any(real == r or real.startswith(r + os.sep) for r in roots):
                return True
    return False


def decide(call, env) -> tuple[str, str] | None:
    """The refusal for one tool call, or None to let it run."""
    if not isinstance(call, dict) or not isinstance(call.get("tool_input"), dict):
        return "input", "the guard could not read this tool call"
    if not in_scope(call, env):
        return None
    command = call["tool_input"].get("command")
    if command is None and call.get("tool_name") == "Monitor":
        return None                              # a WebSocket monitor: no shell runs
    if not isinstance(command, str):
        return "input", "the guard could not read this command"
    return check(command)


def refusal(rule: str, detail: str) -> str:
    head = f"Delete guard (decision 51): refused, {rule}: {detail}.\n"
    if rule == "R6":
        return head + ("A git commit comes first in its command, or after && only, so that it "
                       "runs only when everything before it passed. Do not route it another way.\n")
    root = os.path.realpath(f"/tmp/claude-{os.getuid()}")
    return head + (f"Deletes go only through the delete script, and only inside {root}:\n"
                   f"  {DELETE_COMMAND}\n"
                   "A tracked file goes with plain git rm. For anything else, ask Shina. "
                   "Do not route it another way.\n")


def main() -> int:
    try:
        found = decide(json.loads(sys.stdin.read()), os.environ)
    except Exception as error:                   # anything unexpected refuses: fail closed
        found = "input", f"the guard could not read this tool call ({type(error).__name__})"
    if found is None:
        return 0
    sys.stderr.write(refusal(*found))
    return 2


if __name__ == "__main__":
    sys.exit(main())
