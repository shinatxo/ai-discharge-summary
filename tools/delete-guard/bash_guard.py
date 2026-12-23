"""The delete guard (decisions 51, 54, 57, 64 and 70, Dec 2026): a PreToolUse hook
for Claude Code's Bash and Monitor tools, installed in managed settings (README.md).

Claude Code feeds it the tool call as JSON on stdin. It exits 0 to let the
command run, or 2 to refuse it, with the reason on stderr for the session to
read. A crash refuses too: the hook blocks on failure ("onFailure": "block"),
and its command ends in "|| exit 2".

It checks the input first, wherever the call comes from: a call it cannot
read, a command that is not text, or a call that names neither a project folder
nor a working folder as an absolute path is refused. Then it acts only when the
project folder or the working folder is inside SCOPE, judged by file identity:
the place, or one of its ancestors, is the same folder (device and inode) as a
scope folder, so another spelling of the same folder is inside too. Elsewhere
it lets everything through.

What it refuses, in the order it checks (the refusal quotes the rule):
  input  a line that holds a comment and ends in an odd number of backslashes.
      The shell runs the next line, but the guard joins the two before it
      reads them, so it would take that line for more of the comment;
  R1  the word rm, rmdir, unlink, srm, shred, trash or rimraf anywhere in the
      text once continued lines are joined, and as a shell word the guard
      reads, once quotes and escapes are removed. A word has no letter, digit,
      underscore, dot or hyphen beside it. The one exception is the rm of a
      plain git rm, which RG checks;
  R2  find's -delete;
  R3  git clean, and git worktree remove;
  R4  rsync's --delete options, and --remove-source-files, --remove-sent-files
      or --remove-files (rsync, tar);
  R5  one of the deleting calls in CALLS (Python, Node, Perl, Ruby);
  RG  git rm beyond its plain form (plain_git_rm says what that is);
  R6  a git commit reached other than through && (option (b)), in the command
      or a shell text layers() finds.
R1, R2, R4, R5 and R3's first check read the whole text, heredocs, comments and
quoted strings included, so prose that names a deleting call is refused too.
R3's second check, RG and R6 read shell words (layers() says how). A command it
cannot split into shell words is refused. It stops habits, not an adversary: it
is there for ordinary commands (decision 57). A disguised delete, and the forms
README.md lists, get past it, and the sandbox's write rules hold then.

It reads stdin and its environment, and looks up folders' identity (stat) to
decide the scope. It opens no file, and has no network and no state.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys

SCOPE = ("~/Projects/ai-discharge-summary", "~/Projects/ai-discharge-review")
INSTALLED = "/Library/Application Support/ClaudeCode/discharge-guard"
DELETE_COMMAND = f"~/.venvs/discharge-313/bin/python -I -S '{INSTALLED}/delete.py' PATH..."
PROTECTED = (("evals", "runs"), ("evals", "calibration"), ("docs", "_local"))
HOLDERS = ("evals", "docs")             # a folder by one of these names holds a protected folder

DELETERS = ("rm", "rmdir", "unlink", "srm", "shred", "trash", "rimraf")
DELETER = re.compile(r"(?<![\w.-])(?:" + "|".join(DELETERS) + r")(?![\w.-])")
# The rm of a plain git rm, written as such at the start of a top-level command.
PLAIN_RM = re.compile(r"(?:(?!GIT_)[A-Za-z_]\w*=[^\s;&|]*[ \t]+)*(?:command[ \t]+)?git[ \t]+(rm)(?![\w.-])")
CONTINUATION = re.compile(r"(?<!\\)((?:\\\\)*)\\\n")
# Where a comment starts on a line: where a shell word starts, or at the start of a string in
# single quotes that is still open at the line's end (sh -c '# ...).
COMMENT = re.compile(r"(?:^|[ \t;&|()])#|'#[^']*$")

FIND_DELETE = re.compile(r"(?<![\w-])-delete(?![\w-])")
# git, then any options, then the subcommand, read from the raw text.
GIT = r"\bgit(?:\s+(?:-C|-c|--git-dir|--work-tree|--namespace)\s+\S+|\s+-[\w-]+(?:=\S*)?)*\s+"
GIT_CLEAN = re.compile(GIT + r"(?:clean|worktree\s+remove)\b")
RSYNC = re.compile(r"\brsync\b")
RSYNC_DELETING = re.compile(r"--(?:del\b|delete[\w-]*)")
REMOVE_FILES = re.compile(r"--remove-(?:source-|sent-)?files\b")
CALLS = re.compile(
    r"\b(?:unlink|unlinkSync|rmdir|rmdirSync|rmtree|removedirs|rmSync|rimraf|remove_tree)\b"
    r"|\bos\.remove\b|\bfs\.rm\b|\.rm\s*\(|\bpromises\.rm\b|\b(?:File|Dir)(?:\.|::)delete\b"
    r"|\bFileUtils(?:\.|::)(?:rm|remove)"
    r"|\bfrom\s+os\s+import\b[^\n]*\bremove\b"
    r"|\bfrom\s+os\s+import\s*\([^)]*\bremove\b"
)

SHELLS = ("sh", "bash", "zsh", "dash", "ksh")
CHANGES_FOLDER = ("cd", "pushd", "popd")
OPERATORS = ("&&", "||", "|&", ";;", "|", ";", "&", "(", ")")
# The separators that let a command run whether or not what came before it passed.
BAD = {";": ";", "|": "|", "||": "||", "&": "&", "|&": "|&", ";;": ";;", "\n": "a line break"}
HEREDOC = re.compile(r"<<(-?)[ \t]*((?:'[^'\n]*'|\"[^\"\n]*\"|\\.|[^\s;&|<>()'\"\\])+)")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
SUB = "$__SUB__"                       # stands in for a command substitution among the words
LAYERS = 20                            # shell texts inside shell texts, at most

# git's own options before the subcommand.
GIT_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--attr-source"}
GIT_EQUALS = GIT_VALUE | {"--config-env", "--exec-path", "--list-cmds"}
GIT_FLAGS = {"-p", "-P", "--paginate", "--no-pager", "--bare", "--no-replace-objects",
             "--literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs",
             "--no-optional-locks", "--no-advice", "--exec-path", "--html-path", "--man-path",
             "--info-path", "--version", "-v", "--help", "-h"}
GIT_RM_OPTIONS = {"-r", "-q", "-n", "--cached", "--quiet", "--dry-run", "--ignore-unmatch", "--sparse"}


class Unreadable(Exception):
    """A command the guard cannot split into shell words."""


class Command:
    """One simple command: where it is in its text, the separators before it there,
    its words, and the texts it hands on (substitutions and heredoc bodies)."""

    def __init__(self, before):
        self.before = list(before)
        self.start = self.end = None
        self.flat = []                  # its text, each substitution replaced by SUB
        self.subs = []
        self.heredocs = []              # (body, quoted delimiter)
        self.words = []
        self.plain_rm = None            # the index of a plain git rm's rm among the words


class Layer:
    """A shell text that runs: the command itself, or a text it hands to a shell.
    `outer` is the first separator other than && before it in the texts around it."""

    def __init__(self, text, top, outer, commands):
        self.text, self.top, self.outer, self.commands = text, top, outer, commands


def name(word: str) -> str:
    """A command word as the shell finds it: no leading backslash, no folder."""
    return word.lstrip("\\").rsplit("/", 1)[-1]


def heredoc_body(text, i, delimiter, tabs):
    j = i
    while True:
        end = text.find("\n", j)
        line = text[j:] if end < 0 else text[j:end]
        if (line.lstrip("\t") if tabs else line).strip(" \t") == delimiter:
            return text[i:j], len(text) if end < 0 else end + 1
        if end < 0:
            raise Unreadable("a heredoc without its closing line")
        j = end + 1


def substitution(text, i, closer):
    """The text of a $( ) or ` ` that starts at i, and where it ends."""
    _, end = scan(text, i, closer)
    return text[i:end - 1], end


def scan(text, i=0, closer=None):
    """Split text, from i, into simple commands, up to closer (")" for $( ), "`" for
    backticks) or the end. Quotes, escapes, comments and heredocs are skipped over
    nearly as the shell reads them; README.md says where not. A heredoc's body goes
    to its command."""
    commands, seps, pending, depth, n = [], [], [], 0, len(text)
    cur = Command(seps)
    joined = -1         # where an escape or a substitution last ended: a # there is part of the word

    def add(piece, at):
        if cur.start is None and not piece.isspace():
            cur.start = at
        cur.flat.append(piece)

    def finish(at, sep):
        nonlocal cur
        if cur.start is not None:
            cur.end = at
            commands.append(cur)
        if sep is not None:
            seps.append(sep)
        cur = Command(seps)

    while i < n:
        c = text[i]
        if c == "\\":
            add(text[i:i + 2], i)
            joined = i = i + 2
        elif c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise Unreadable("an open quote")
            add(text[i:end + 1], i)
            i = end + 1
        elif text.startswith("$'", i):
            j = i + 2
            while j < n and text[j] != "'":
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                raise Unreadable("an open quote")
            add("'$ANSI'", i)
            i = j + 1
        elif c == '"':
            j, parts = i + 1, ['"']
            while j < n and text[j] != '"':
                if text[j] == "\\":
                    parts.append(text[j:j + 2])
                    j += 2
                elif text.startswith("$(", j) or text[j] == "`":
                    sub, j = substitution(text, j + (2 if text[j] == "$" else 1),
                                          ")" if text[j] == "$" else "`")
                    cur.subs.append(sub)
                    parts.append(SUB)
                else:
                    parts.append(text[j])
                    j += 1
            if j >= n:
                raise Unreadable("an open quote")
            add("".join(parts) + '"', i)
            i = j + 1
        elif closer == ")" and c == ")" and depth == 0 or closer == "`" and c == "`":
            if pending:
                raise Unreadable("a heredoc without its closing line")
            finish(i, None)
            return commands, i + 1
        elif text.startswith("$(", i) or c == "`":
            at = i
            sub, i = substitution(text, i + (2 if c == "$" else 1), ")" if c == "$" else "`")
            cur.subs.append(sub)
            add(SUB, at)
            joined = i
        elif c == "#" and i != joined and (i == 0 or text[i - 1] in " \t\n;&|()"):
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith("<<<", i):
            add("<<<", i)
            i += 3
        elif text.startswith("<<", i):
            m = HEREDOC.match(text, i)
            if not m:
                raise Unreadable("a heredoc without a delimiter")
            word = m.group(2)
            pending.append((re.sub(r"[\"'\\]", "", word), bool(re.search(r"[\"'\\]", word)),
                            m.group(1) == "-", cur))
            add("<< HEREDOC", i)
            i = m.end()
        elif c == "\n":
            if cur.start is not None:
                finish(i, "\n")
            i += 1
            for delimiter, quoted, tabs, owner in pending:
                body, i = heredoc_body(text, i, delimiter, tabs)
                owner.heredocs.append((body, quoted))
            pending = []
        else:
            op = next((o for o in OPERATORS if text.startswith(o, i)), None)
            if op == "&" and (i > 0 and text[i - 1] in "<>" or text.startswith("&>", i)):
                op = None                               # >&, <& and &>: a redirection
            if op == "|" and i > 0 and text[i - 1] == ">":
                op = None                               # >|
            if op:
                depth += {"(": 1, ")": -1}.get(op, 0)
                finish(i, op)
                i += len(op)
            else:
                add(c, i)
                i += 1
    if closer:
        raise Unreadable("an open $( or `")
    if pending:
        raise Unreadable("a heredoc without its closing line")
    finish(n, None)
    return commands, n


def split_words(flat: str) -> list[str]:
    """A simple command's shell words, without its redirections. A quoted redirection
    sign, or a number before one, is taken for part of a redirection."""
    lex = shlex.shlex(flat, posix=True, punctuation_chars=True)
    lex.whitespace_split, lex.commenters = True, ""
    try:
        tokens = list(lex)
    except ValueError as error:
        raise Unreadable(str(error)) from None
    words, skip = [], False
    for token in tokens:
        if skip:
            skip = False
        elif token and set(token) <= set("<>&|"):       # a redirection, its target and its descriptor
            if words and words[-1].isdigit():
                words.pop()
            skip = True
        else:
            words.append(token)
    return words


def expansions(body: str) -> list[str]:
    """The command substitutions in a heredoc body whose delimiter is not quoted."""
    found, j = [], 0
    while j < len(body):
        if body[j] == "\\":
            j += 2
        elif body.startswith("$(", j) or body[j] == "`":
            sub, j = substitution(body, j + (2 if body[j] == "$" else 1), ")" if body[j] == "$" else "`")
            found.append(sub)
        else:
            j += 1
    return found


def shell_strings(words: list[str]):
    """The texts it finds after sh -c, bash -c (and the like) and eval; not $'...',
    not after --, not <<<."""
    for k, word in enumerate(words):
        if name(word) == "eval" and k + 1 < len(words):
            yield " ".join(words[k + 1:])
        if name(word) in SHELLS:
            m = k + 1
            while m < len(words):
                option = words[m]
                if option in ("-o", "+o", "-O", "+O"):
                    m += 2
                elif re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", option):
                    if m + 1 < len(words):
                        yield words[m + 1]
                    break
                elif option.startswith(("-", "+")):
                    m += 1
                else:
                    break


def feeds_a_shell(commands: list[Command], index: int) -> bool:
    """Whether a heredoc's command, or the pipeline it starts, runs a shell."""
    group = [commands[index]]
    for later in commands[index + 1:]:
        if not later.before or later.before[-1] not in ("|", "|&"):
            break
        group.append(later)
    return any(name(w) in SHELLS for c in group for w in c.words)


def first_bad(seps) -> str | None:
    return next((BAD[s] for s in seps if s in BAD), None)


def layers(text: str, top: bool = True, outer: str | None = None, depth: int = 0) -> list[Layer]:
    """The shell texts the guard reads: the command itself; each $( ) and ` `
    (in double quotes, and in a heredoc whose delimiter is not quoted, too); the
    strings it hands to sh -c, bash -c and the like, and to eval; and heredocs fed
    to a shell. Other quoted strings and heredocs (a message for git commit -F,
    or cat > file) are data."""
    if depth > LAYERS:
        raise Unreadable("too many shell texts inside one another")
    commands, _ = scan(text)
    for cmd in commands:
        cmd.words = split_words("".join(cmd.flat))
    found = [Layer(text, top, outer, commands)]
    for index, cmd in enumerate(commands):
        around = outer or first_bad(cmd.before)
        inner = list(cmd.subs) + list(shell_strings(cmd.words))
        for body, quoted in cmd.heredocs:
            if feeds_a_shell(commands, index):
                inner.append(body)
            elif not quoted:
                inner += expansions(body)
        for sub in inner:
            found += layers(sub, False, around, depth + 1)
    return found


def command_word(words: list[str]) -> int:
    k = 0
    while k < len(words) and ASSIGNMENT.match(words[k]):
        k += 1
    return k


def gits(words: list[str]):
    """Each git among the words: its place, its own options, the first option the
    guard does not know, and where its subcommand is."""
    for k, word in enumerate(words):
        if name(word) != "git":
            continue
        j, options, unknown = k + 1, [], None
        while j < len(words) and words[j].startswith("-") and words[j] != "-":
            option = words[j]
            options.append(option)
            if option in GIT_VALUE:
                j += 2
                continue
            if "=" in option and option.split("=", 1)[0] in GIT_EQUALS or option in GIT_FLAGS:
                j += 1
                continue
            unknown = unknown or option
            j += 1
        yield k, options, unknown, j


def r1(text: str, found: list[Layer] | None) -> str | None:
    exempt = []
    if found:
        for cmd in found[0].commands:
            m = PLAIN_RM.match(text, cmd.start, cmd.end)
            k = command_word(cmd.words)
            k += k < len(cmd.words) and cmd.words[k] == "command"
            if m and cmd.words[k:k + 2] == ["git", "rm"]:
                exempt.append(m.span(1))
                cmd.plain_rm = k + 1
    for m in DELETER.finditer(text):
        if not any(a <= m.start() < b for a, b in exempt):
            return m.group(0)
    for layer in found or ():
        for cmd in layer.commands:
            for index, word in enumerate(cmd.words):
                if name(word) in DELETERS and index != cmd.plain_rm:
                    return name(word)
    return None


def pathspec(path: str, cwd: str) -> str | None:
    """Why a git rm pathspec is not plain, or None."""
    if not path or path.startswith(("/", "~", ":")) or any(c in path for c in "*?[]{}$`\\!"):
        return "a broad pathspec"
    parts = path.split("/")
    if ".." in parts:
        return "a broad pathspec"
    parts = [p for p in parts if p not in ("", ".")]
    if not parts:
        return "a broad pathspec: the whole working folder"
    where = [p.casefold() for p in cwd.split("/") if p] + [p.casefold() for p in parts]
    if any(tuple(where[n:n + 2]) in PROTECTED for n in range(len(where) - 1)) or where[-1] in HOLDERS:
        return "a protected folder"
    return None


def plain_git_rm(layer: Layer, index: int, k: int, options: list[str], args: list[str],
                 cwd: str | None) -> str | None:
    """Why a git rm is not plain, or None. Plain: written at the start of a top-level
    command (after plain assignments or `command`), no git option before rm and no
    GIT_ variable, no cd, pushd or popd before it in the command, only the options
    in GIT_RM_OPTIONS, and at least one pathspec, each joined to the working folder
    as the session gives it, inside it and clear of the protected folders."""
    if not layer.top:
        return "git rm inside a text the command hands to a shell"
    words = layer.commands[index].words
    start = command_word(words)
    start += start < len(words) and words[start] == "command"
    if k != start:
        return "git rm run by another command"
    if any(re.match(r"GIT_\w*=", w) for c in layer.commands[:index + 1] for w in c.words):
        return "git rm with a GIT_ variable set"
    if options:
        return f"git {options[0]} before rm"
    for word in (w for earlier in layer.commands[:index] for w in earlier.words):
        if name(word) in CHANGES_FOLDER:        # any word: { cd docs, then cd docs, command cd docs
            return f"git rm after {name(word)}"
    paths, ended = [], False
    for arg in args:
        if not ended and arg == "--":
            ended = True
        elif not ended and arg.startswith("-") and arg != "-":
            if not (arg in GIT_RM_OPTIONS or re.fullmatch(r"-[rqn]+", arg)):
                return f"git rm {arg}"
        else:
            paths.append(arg)
    if not paths:
        return "git rm with no path: its paths would come from elsewhere"
    if cwd is None:
        return "git rm where the guard cannot tell the working folder"
    for path in paths:
        why = pathspec(path, cwd)
        if why:
            return f"git rm {path or repr(path)}, {why}"
    return None


def parsed(found: list[Layer], cwd: str | None) -> tuple[str, str] | None:
    """R3's second check, RG and R6, on the shell words of every layer."""
    for layer in found:
        for index, cmd in enumerate(layer.commands):
            for k, options, unknown, j in gits(cmd.words):
                rest = cmd.words[j:]
                sub = rest[0] if rest else None
                hit = next((w for w in rest if w in ("rm", "clean", "worktree", "commit")), None)
                if unknown and hit:
                    return ({"rm": "RG", "commit": "R6"}.get(hit, "R3"),
                            f"git {unknown}, an option the guard does not know, before {hit}")
                if sub == "clean" or sub == "worktree" and "remove" in rest[1:]:
                    return "R3", "git clean" if sub == "clean" else "git worktree remove"
                if sub == "rm":
                    why = plain_git_rm(layer, index, k, options, rest[1:], cwd)
                    if why:
                        return "RG", why
                if sub == "commit":
                    bad = layer.outer or first_bad(cmd.before)
                    if bad:
                        return "R6", f"{bad} before git commit"
    return None


def comment_continued(command: str) -> bool:
    """Whether a line that holds a comment ends in an odd number of backslashes. It
    is not parsed: quoted text or a heredoc that looks like one counts too."""
    return any((len(line) - len(line.rstrip("\\"))) % 2 and COMMENT.search(line)
               for line in command.split("\n"))


def check(command: str, cwd: str | None = None) -> tuple[str, str] | None:
    """The rule a command breaks, and how, or None."""
    if comment_continued(command):
        return "input", ("a comment's line ends in a backslash: the shell runs the next line, but the guard "
                         "would read it as more of the comment. Take the backslash out. Quoted text that "
                         "looks like such a comment is refused too")
    text = CONTINUATION.sub(r"\1", command)
    try:
        found, error = layers(text), None
    except Unreadable as problem:
        found, error = None, str(problem)
    word = r1(text, found)
    if word:
        return "R1", word
    if FIND_DELETE.search(text):
        return "R2", "find -delete"
    clean = GIT_CLEAN.search(text)
    if clean:
        return "R3", " ".join(clean.group(0).split())
    deleting = RSYNC_DELETING.search(text)
    if deleting and RSYNC.search(text):
        return "R4", f"rsync {deleting.group(0)}"
    deleting = REMOVE_FILES.search(text)
    if deleting:
        return "R4", deleting.group(0)
    call = CALLS.search(text)
    if call:
        return "R5", " ".join(call.group(0).split())[:60]
    if found is None:
        return "input", f"the guard could not split this command into shell words: {error}"
    return parsed(found, cwd)


def identity(path: str):
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return st.st_dev, st.st_ino


def in_scope(places: list[str]) -> bool:
    roots = {i for i in (identity(os.path.expanduser(s)) for s in SCOPE) if i}
    for place in places:
        for path in (place, os.path.realpath(place)):
            while True:
                if identity(path) in roots:
                    return True
                parent = os.path.dirname(path)
                if parent == path:
                    break
                path = parent
    return False


def usable(place) -> bool:
    return isinstance(place, str) and os.path.isabs(place)


def decide(call, env) -> tuple[str, str] | None:
    """The refusal for one tool call, or None to let it run."""
    if not isinstance(call, dict) or not isinstance(call.get("tool_input"), dict):
        return "input", "the guard could not read this tool call"
    command = call["tool_input"].get("command")
    if command is None and call.get("tool_name") == "Monitor":
        return None                              # a WebSocket monitor: no shell runs
    if not isinstance(command, str):
        return "input", "the guard could not read this command"
    places = [p for p in (env.get("CLAUDE_PROJECT_DIR"), call.get("cwd")) if usable(p)]
    if not places:
        return "input", "the guard cannot tell where this command runs"
    if not in_scope(places):
        return None
    return check(command, call["cwd"] if usable(call.get("cwd")) else None)


def refusal(rule: str, detail: str) -> str:
    head = f"Delete guard (decision 51): refused, {rule}: {detail}.\n"
    if rule == "R6":
        return head + ("A git commit comes first in its command, or after && only, so that it "
                       "runs only when everything before it passed. Do not route it another way.\n")
    root = os.path.realpath(f"/tmp/claude-{os.getuid()}")
    text = head + (f"Deletes go only through the delete script, and only inside {root}:\n"
                   f"  {DELETE_COMMAND}\n"
                   "A tracked file goes with plain git rm. For anything else, ask Shina. "
                   "Do not route it another way.\n")
    if rule == "R1":
        text += (f"A commit message that names {detail}: write it with the Write tool to a file "
                 f"in {root}, then run git commit -F with that file's path.\n")
    return text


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
