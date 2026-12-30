#!/usr/bin/env python3
"""🥾 watch-your-step — catch command traps BEFORE a tool call runs.

Usage:
  watch-your-step.py check                       PreToolUse hook mode: reads the hook JSON on stdin,
                                                 prints a deny (block rules) or additionalContext
                                                 (warn rules); prints nothing when the call is clean
  watch-your-step.py test [--tool T] [--shell S] COMMAND
                                                 try a command by hand and print every rule it trips
  watch-your-step.py rules                       list the rules and their severity
  watch-your-step.py primer                      SessionStart hook mode: print every enabled rule's
                                                 primer, one line each (nothing when disabled or "all")
  watch-your-step.py git-guard ensure|install|uninstall|status
                                                 the git-level branch guard: ensure (run at session
                                                 start) installs/refreshes it in the GLOBAL git config
                                                 unless uninstalled; uninstall disables it for good
  watch-your-step.py git-hook ref <phase> | push <remote> <url>
                                                 what git's reference-transaction / pre-push hooks run
  watch-your-step.py -h | --help                 this help

Override one rule on one command, visibly: end the command with  # wys:allow <rule-id>[,<rule-id>]
(only in a real comment — inside a commit message or a heredoc body the marker is plain text).

Environment:
  WATCH_YOUR_STEP_DISABLE   comma-separated rule ids to skip everywhere, or "all"
  WATCH_YOUR_STEP_SHELL     shell the rules assume (default: basename of $SHELL)
  WATCH_YOUR_STEP_USER      user name the home-path rule compares against (default: the login user)
  WATCH_YOUR_STEP_RULES     path to an alternative rules.json
  WYS_ALLOW_BRANCH_DELETE=1 a deliberate branch deletion: the git guard and the branch-delete rule
                            let it through (or: git -c hook.wys-branch-guard.enabled=false …)
  CLAUDECODE                the git guard acts only when this is set (Claude Code sets it)

The hook FAILS OPEN: any internal error lets the tool call through and is reported on stderr.
`test` does not: a check that crashes makes it exit 1, so a probe never vouches for an unjudged command.
"""
import getpass
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_RULES = os.path.join(ROOT, "rules", "rules.json")
MARK = "\U0001F97E watch-your-step"
CONTEXTS = ("bare", "squote", "dquote", "heredoc_quoted", "heredoc_unquoted", "raw", "lit", "comment")
LITERAL_WORD = re.compile(r"[\w./@:+=-]+")  # a quoted span this simple means exactly its text
PATH_KEYS = ("file_path", "notebook_path")

HEREDOC = re.compile(r"<<(-?)[ \t]*(['\"]?)([A-Za-z_][\w.-]*)\2")
ALLOW = re.compile(r"#\s*wys:allow\s+([\w/.,\- ]+)")


DOC = __doc__ or ""
USAGE = "usage: watch-your-step.py check | test [--tool T] [--shell S] COMMAND | rules | primer | --help\n"


def usage(stream):
    stream.write(USAGE)


def subshell_end(cmd, i):
    """Index of the ')' closing a $( ... ) whose body starts at i, honouring quotes, nested
    parentheses and heredoc bodies (a commit message in <<'EOF' may hold any character)."""
    depth, pending, n = 1, [], len(cmd)
    while i < n:
        c = cmd[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = cmd.find("'", i + 1)
            i = n if j < 0 else j + 1
            continue
        if c == '"':
            j = i + 1
            while j < n and cmd[j] != '"':
                if cmd[j] == "\\":
                    j += 2
                elif cmd.startswith("$(", j):
                    j = subshell_end(cmd, j + 2) + 1
                else:
                    j += 1
            i = j + 1
            continue
        if cmd.startswith("<<", i) and not cmd.startswith("<<<", i):
            m = HEREDOC.match(cmd, i)
            if m:
                pending.append((m.group(3), m.group(1) == "-"))
                i = m.end()
                continue
        if c == "\n" and pending:
            i += 1
            for delim, strip in pending:
                while i < n:
                    j = cmd.find("\n", i)
                    line = cmd[i:] if j < 0 else cmd[i:j]
                    i = n if j < 0 else j + 1
                    if (line.lstrip("\t") if strip else line) == delim:
                        break
            pending = []
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    return n


def split_command(cmd):
    """Split a shell command into quoting contexts.

    Returns (bare_view, parts): bare_view is the command with every quoted span replaced by Q and
    heredoc bodies and comments removed; parts maps each quoted context to its texts. Escaped
    characters are dropped from double-quoted text, since they are literal there.

    parts["lit"] is the same view except that a quoted span made only of LITERAL_WORD characters
    keeps its text ("feat/x" -> feat/x): it can name a branch, a variable or a space cannot.
    parts["comment"] holds the real comments, the only place a `# wys:allow` marker counts.
    """
    parts = {k: [] for k in CONTEXTS}
    bare, lit = [], []
    pending = []  # heredocs opened on the current line: (delimiter, quoted, strip_tabs)
    i, n = 0, len(cmd)
    at_word_start = True
    while i < n:
        c = cmd[i]
        if c == "\\" and i + 1 < n:
            bare.append("_")
            lit.append("_")
            i += 2
            at_word_start = False
            continue
        if c == "'" or (c == "$" and cmd.startswith("$'", i)):
            start = i + (2 if c == "$" else 1)
            j = start
            while j < n and cmd[j] != "'":
                j += 2 if (c == "$" and cmd[j] == "\\") else 1
            parts["squote"].append(cmd[start:j])
            bare.append("Q")
            lit.append(cmd[start:j] if c == "'" and LITERAL_WORD.fullmatch(cmd[start:j]) else "Q")
            i = j + 1
            at_word_start = False
            continue
        if c == '"':
            j, buf, plain = i + 1, [], True
            while j < n:
                d = cmd[j]
                if d == "\\" and j + 1 < n:
                    j += 2  # an escaped character is literal: never seen by a rule
                    plain = False
                    continue
                if cmd.startswith("$(", j):
                    # a subshell is its own command line: parse it on its own terms, so a quoted
                    # heredoc inside "$(cat <<'EOF' ...)" stays literal and its parentheses balance
                    end = subshell_end(cmd, j + 2)
                    _, sub = split_command(cmd[j + 2:end])
                    for k in CONTEXTS:
                        if k != "raw":
                            parts[k].extend(sub[k])
                    buf.append("S")
                    plain = False
                    j = end + 1
                    continue
                if d == '"':
                    break
                buf.append(d)
                j += 1
            parts["dquote"].append("".join(buf))
            bare.append("Q")
            text = "".join(buf)
            lit.append(text if plain and LITERAL_WORD.fullmatch(text) else "Q")
            i = j + 1
            at_word_start = False
            continue
        if c == "#" and at_word_start:
            j = cmd.find("\n", i)
            parts["comment"].append(cmd[i:] if j < 0 else cmd[i:j])
            i = n if j < 0 else j
            continue
        if c == "<" and cmd.startswith("<<", i) and not cmd.startswith("<<<", i):
            m = HEREDOC.match(cmd, i)
            if m:
                pending.append((m.group(3), bool(m.group(2)), m.group(1) == "-"))
                bare.append("<<H")
                lit.append("<<H")
                i = m.end()
                at_word_start = False
                continue
        if c == "\n" and pending:
            bare.append("\n")
            lit.append("\n")
            i += 1
            for delim, quoted, strip in pending:
                body = []
                while i < n:
                    j = cmd.find("\n", i)
                    line = cmd[i:] if j < 0 else cmd[i:j]
                    i = n if j < 0 else j + 1
                    if (line.lstrip("\t") if strip else line) == delim:
                        break
                    body.append(line)
                parts["heredoc_quoted" if quoted else "heredoc_unquoted"].append("\n".join(body))
            pending = []
            at_word_start = True
            continue
        if c == "$" and cmd.startswith("$(", i):
            # a top-level command substitution is its own command line too: rules with a bare
            # context also see the inner command in command position. The body itself still
            # streams into this view, so glob/redirect checks keep seeing everything they saw.
            end = subshell_end(cmd, i + 2)
            _, sub = split_command(cmd[i + 2:end])
            for k in CONTEXTS:
                if k != "raw":
                    parts[k].extend(sub[k])
            i += 2
            continue
        bare.append(c)
        lit.append(c)
        at_word_start = c in " \t\n;&|()"
        i += 1
    view = "".join(bare)
    parts["bare"].append(view)
    parts["lit"].append("".join(lit))   # last entry = this command line (subshells come first)
    parts["raw"].append(cmd)
    return view, parts


# ---- builtin checks: each returns True when the rule fires ------------------------------------

def check_home_typo(texts, user, **_):
    for text in texts:
        # both alternatives must exclude the same shell metacharacters: the -Users- form
        # names a project dir under ~/.claude/projects/, so a trailing $ (regex anchor in an
        # arg like --project "-Users-<user>$") used to be captured INTO the name and false-fired.
        # The slug form only counts where it is resolved as a path: under projects/, or as a
        # --project value. A bare "-Users-x" in a test fixture or prose used to false-fire too
        for m in re.finditer(r"/Users/([^/\s\"'`$;:)]+)"
                             r"|(?:(?<=projects/)|(?<=--project )|(?<=--project \")|(?<=--project=))"
                             r"-Users-([^-/\s\"'`$;:)]+)", text):
            name = m.group(1) or m.group(2)
            if name != user and not os.path.isdir("/Users/" + name):
                return True
    return False


REDIRECT = re.compile(r"(?<![>&\d])>(?![>&])[ \t]*([^\s;&|<>()]+)")
PY_TRUNCATE = re.compile(r"open\(\s*([\w.\[\]'\"]+)\s*,\s*['\"]w['\"]\s*\)\s*\.write\(\s*open\(\s*\1\s*\)\s*\.read")


NON_READERS = ("echo", "printf", "print")  # print their ARGUMENTS; they never open them as files


def check_truncate_before_read(texts, bare_view, **_):
    for chain in re.split(r"&&|\|\||[;\n]", bare_view):
        for m in REDIRECT.finditer(chain):
            target = m.group(1)
            if target in ("/dev/null", "Q"):
                continue
            before = chain[: m.start()]
            stages = before.split("|")
            if _cmd_word(stages[-1]) in NON_READERS:
                before = "|".join(stages[:-1])   # `echo a > a` reads nothing; earlier stages still can
            # ':' too: the X in a git object spec `HEAD:X` names a blob, not the file on disk
            if re.search(r"(?<![\w./:-])" + re.escape(target) + r"(?![\w./-])", before):
                return True
    return any(PY_TRUNCATE.search(t) for t in texts)


def check_equals_word(texts, **_):
    for text in texts:
        text = re.sub(r"\[\[.*?\]\]", " ", text, flags=re.S)
        if re.search(r"(?:^|(?<=[\s;&|(]))=[^\s;&|)]+", text):
            return True
    return False


PY_RUN = re.compile(r"^python3?(?:\.\d+)?$")
SHEBANG = re.compile(r"^#!\s*(\S+)")


def _shebang_interpreter(path, cwd):
    """The interpreter a file's shebang names, or '' when it has none or cannot be read.
    Fail open: a missing/unreadable file gets NO verdict, never a guess."""
    try:
        p = os.path.expanduser(path)
        if not os.path.isabs(p):
            p = os.path.join(cwd or os.getcwd(), p)
        if not os.path.isfile(p):
            return ""
        with open(p, "r", errors="replace") as f:
            first = f.readline()
    except OSError:
        return ""
    m = SHEBANG.match(first)
    if not m:
        return ""
    words = first.split()
    interp0 = os.path.basename(words[0].lstrip("#!"))
    if interp0 == "env":
        # `#!/usr/bin/env python3` names env, not python — take the token env runs
        rest = [w for w in words[1:] if not w.startswith("-")]
        return os.path.basename(rest[0]) if rest else ""
    return interp0


def check_python_shebang_mismatch(texts, bare_view, cwd=None, **_):
    """`python3 <file>` where the file's own shebang names a DIFFERENT interpreter: as typed
    the command cannot succeed (measured: a #!/bin/sh .py shim gave a misleading SyntaxError
    under python3). A file read is required — a pure pattern cannot see the first line."""
    for chain in re.split(r"&&|\|\||[;\n]", bare_view):
        words = chain.split()
        while words and (re.match(r"^\w+=", words[0]) or words[0] in ("sudo", "env")):
            words = words[1:]
        if not words or not PY_RUN.match(os.path.basename(words[0])):
            continue
        rest = words[1:]
        i = 0
        while i < len(rest) and rest[i].startswith("-"):
            i += 1  # flags (-c CODE, -m MOD) never name the script file
        if i >= len(rest) or rest[i].startswith("-"):
            continue
        interp = _shebang_interpreter(rest[i], cwd)
        if interp and not interp.startswith("python"):
            return True
    return False


XDIST_FLAG = re.compile(r"^(?:-n\S*|--numprocesses(?:=\S*)?)$")


def _lacks_xdist(interp, cwd):
    """True only when the named interpreter is found AND provably cannot import xdist.
    Fail open: unresolvable, unrunnable or slow (>5 s) probes give NO verdict, never a guess."""
    import shutil
    import subprocess
    if "/" in interp:
        p = os.path.expanduser(interp)
        if not os.path.isabs(p):
            p = os.path.join(cwd or os.getcwd(), p)
        path = p if os.path.isfile(p) and os.access(p, os.X_OK) else None
    else:
        path = shutil.which(interp)
    if not path:
        return False
    try:
        r = subprocess.run([path, "-c", "import xdist"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode != 0


def check_pytest_n_without_xdist(texts, bare_view, cwd=None, **_):
    """`<python> -m pytest … -n N` where THAT interpreter lacks pytest-xdist: pytest exits 4
    (usage error) before collecting anything, and the 4 reads like a test verdict. The PATH
    `pytest` is often a different venv that HAS xdist, so only a live probe of the named
    interpreter can tell — a pure pattern would block machines where the command is fine."""
    pos = 0
    for chain in re.split(r"&&|\|\||[;|\n]", bare_view):
        start, pos = pos, pos + len(chain) + 1
        words = chain.split()
        while words and (re.match(r"^\w+=", words[0]) or words[0] in ("sudo", "env")):
            words = words[1:]
        if not words or not PY_RUN.match(os.path.basename(words[0])):
            continue
        rest = words[1:]
        try:
            m = rest.index("-m")
        except ValueError:
            continue
        if m + 1 >= len(rest) or rest[m + 1] != "pytest":
            continue
        if any(XDIST_FLAG.match(w) for w in rest[m + 2:]) and _lacks_xdist(words[0], cwd):
            # obs 0200: an install of pytest-xdist earlier in the SAME command never counts
            # for this pre-run probe — do not block the fix itself; split it into its own call
            if re.search(r"(?i)(?:pip|uv\s+pip)\s+install[^;&|]*\bpytest-xdist\b", bare_view[:start]):
                continue
            return True
    return False


def check_presence_check_silent(texts, bare_view, **_):
    """obs 0179: `command -v X >/dev/null && X …` with no || anywhere prints nothing both when
    X is absent and when X is clean — the two meanings collapse into one silence."""
    if "||" in bare_view:
        return False
    return bool(re.search(r"command\s+-v\s+\S+\s*>\s*/dev/null\s*&&", bare_view))


# ---- state-aware git checks: they look at the repo itself, so they only fire when the trap is real --

MARKER = re.compile(r"^(?:<{7}|>{7})(?: |$)", re.M)
CACHE_DIRS = ("__pycache__/", ".pytest_cache/", ".ruff_cache/", ".mypy_cache/", ".venv/", "venv/",
              "node_modules/", "dist/", "build/", ".DS_Store")
CACHE_PARTS = {c[:-1] for c in CACHE_DIRS if c.endswith("/")}


def _is_cache_path(p, root=None):
    """True for cache noise only: a .pyc file, .DS_Store, or a path whose DIRECTORY components
    (never the file itself) are a known cache dir — 'venv/x' is cache, 'myvenv/plan.md' is not.

    `root` opts into INSPECTING a collapsed directory: a trailing slash means git judged the whole
    dir ignorable — 'sub/' when sub/ holds only a .DS_Store — so the name alone cannot tell a
    Finder-junk dir from a real one, and the dir must be looked at. Callers that pass no root keep
    the name-only judgement, which is what the stash rule's untracked-list filter needs.
    """
    if not p.endswith("/"):
        parts = p.split("/")
        return (".DS_Store" in parts or p.endswith(".pyc")
                or any(part in CACHE_PARTS for part in parts[:-1]))
    # 'venv/' — the last component IS the directory (git collapsed it), so unlike the file case
    # above it must not be skipped by parts[:-1]; 'myvenv/x' still is not cache.
    name = p[:-1].split("/")[-1]
    if root:
        return _dir_is_all_cache(os.path.join(root, p[:-1]))
    return name in CACHE_PARTS


def _dir_is_all_cache(d):
    """True when a directory holds nothing but cache noise (or is empty)."""
    try:
        entries = [e for e in os.listdir(d) if e not in (".", "..")]
    except OSError:
        return False
    for e in entries:
        full = os.path.join(d, e)
        if os.path.isdir(full):
            if not _dir_is_all_cache(full):
                return False
        elif not _is_cache_path(e):      # the FILE branch, not the dir branch
            return False
    return True


def git(args, cwd, timeout=3):
    import subprocess
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return p.stdout if p.returncode == 0 else None


def resolve_dir(before, git_c, cwd):
    """The directory a git invocation runs in: the payload cwd, moved by the last unquoted `cd X`
    before it, then by `git -C X`. None when a path is quoted or does not exist (then: no verdict).
    A cd inside ( ) or $( ) cannot outlive its subshell, so those spans are ignored."""
    d = cwd or os.getcwd()
    stripped, i, n = [], 0, len(before)
    while i < n:
        if before[i] == "(":
            i = subshell_end(before, i + 1) + 1
            stripped.append(" ")
            continue
        stripped.append(before[i])
        i += 1
    for step in [m.group(1) for m in re.finditer(r"(?:^|[\s;&|(])cd\s+([^\s;&|()]+)", "".join(stripped))][-1:] + ([git_c] if git_c else []):
        if "Q" == step or "$" in step:
            return None
        d = os.path.normpath(os.path.join(d, os.path.expanduser(step)))
    return d if os.path.isdir(d) else None


GIT_FINISH = re.compile(r"\bgit(\s+-C\s+(\S+))?\s+(?:rebase\s+--continue|merge\s+--continue|cherry-pick\s+--continue|commit)\b")


def check_staged_conflict_markers(texts, bare_view, cwd=None, **_):
    for m in GIT_FINISH.finditer(bare_view):
        d = resolve_dir(bare_view[: m.start()], m.group(2), cwd)
        if not d:
            continue
        staged = git(["diff", "--cached", "-U0", "--no-color"], d) or ""
        if MARKER.search("\n".join(line[1:] for line in staged.splitlines() if line.startswith("+"))):
            return True
        # `git add f && git rebase --continue` in ONE command: f is not staged yet when this runs
        for add in re.finditer(r"\bgit(?:\s+-C\s+\S+)?\s+add\s+([^;&|]+)", bare_view[: m.start()]):
            for path in add.group(1).split():
                full = os.path.join(d, path)
                if path.startswith("-") or not os.path.isfile(full):
                    continue
                try:
                    with open(full, encoding="utf-8", errors="replace") as f:
                        if MARKER.search(f.read()):
                            return True
                except OSError:
                    continue
    return False


WORKTREE_REMOVE = re.compile(r"\bgit(\s+-C\s+(\S+))?\s+worktree\s+remove\s+(?:(?:--force|-f)\s+)*([^\s;&|]+)")


def check_worktree_remove_ignored(texts, bare_view, cwd=None, **_):
    for m in WORKTREE_REMOVE.finditer(bare_view):
        d = resolve_dir(bare_view[: m.start()], m.group(2), cwd)
        if not d or m.group(3) == "Q":
            continue
        target = os.path.normpath(os.path.join(d, os.path.expanduser(m.group(3))))
        if not os.path.isdir(target):
            continue
        # Both '!! ' (ignored) and '?? ' (untracked) paths. The two matter for different reasons,
        # measured: with --untracked-files=all git names '?? sub/the-only-copy.md' directly, and
        # WITHOUT it the collapsed '?? sub/' still blocks — because a collapsed dir is judged by
        # INSPECTING it (_is_cache_path(root=…)). Two independent routes, both required: the
        # second is what carries this rule if -uall is ever dropped, and neither alone covers a
        # .DS_Store-only dir.
        out = git(["status", "--porcelain", "--untracked-files=all", "--ignored"], target) or ""
        # a symlink (git: '!! node_modules', no slash) loses only the link, never its target
        risky = [ln[3:] for ln in out.splitlines()
                 if ln.startswith(("!! ", "?? ")) and not _is_cache_path(ln[3:], root=target)
                 and not os.path.islink(os.path.join(target, ln[3:].rstrip("/")))]
        if risky:  # name them: an unnamed block got blamed on (exempt) .venv, 2026-12-10
            more = f" and {len(risky) - 5} more" if len(risky) > 5 else ""
            return "(not caches: " + ", ".join(f"`{p}`" for p in risky[:5]) + more + ")"
    return False


# --- git/branch-delete-unrecoverable: a deletion whose commits would be reachable from nowhere else
# Measured 2026-10-27 while porting run-to-completion's ship cleanup. `git branch -d` refuses an
# unmerged branch and `-D` overrides that refusal; `git push --delete` refuses only the branch the
# REMOTE's HEAD points at, and stops refusing the moment origin/HEAD points elsewhere — which is the
# shape of a repo that renamed its default after cloning (echoprism ships `master`). Neither case is
# reachable by the worktree rules above, which look at FILES, not at commit reachability.
# `git` followed by any number of global options: -C <dir> moves the repo, -c <k=v> sets config
# (an agent writes `git -c core.quotepath=off branch -D x` as often as the bare form).
GIT_PREFIX = r"\bgit((?:\s+-[Cc]\s+\S+)*)"
BRANCH_DELETE_LOCAL = re.compile(GIT_PREFIX + r"\s+branch\s+([^;&|\n]*)")
PUSH_DELETE = re.compile(GIT_PREFIX + r"\s+push\s+([^;&|\n]*)")
PUSH_FORCE = re.compile(GIT_PREFIX + r"\s+push\s+([^;&|\n]*)")
FORCE_FLAGS = ("--force", "-f", "--force-with-lease")
COMBINED_FORCE = re.compile(r"-[a-zA-Z]*f[a-zA-Z]*")   # a short cluster containing f: -qf, -fu
ALLOW_ENV_FORCE = re.compile(r"(?:^|[\s;&|(])(?:export\s+)?WYS_ALLOW_FORCE_PUSH=1\b")
BRANCH_DELETE_FLAGS = ("-d", "-D", "--delete")
# The git guard's own overrides (0.6.0) also count as a deliberate deletion here, so the two layers
# never disagree about what "I really mean it" looks like.
ALLOW_ENV = re.compile(r"(?:^|[\s;&|(])(?:export\s+)?WYS_ALLOW_BRANCH_DELETE=1\b")
GUARD_OFF = {"branch": "hook.wys-branch-guard.enabled=false", "push": "hook.wys-push-guard.enabled=false"}
# Conventional default-branch names, checked as a NAMED pair rather than resolved from the repo:
# deleting either from a remote breaks every consumer that resolves it, whatever origin/HEAD says.
# A remote branch that origin/HEAD itself points at is NOT flagged — git refuses that deletion, so
# nothing would be lost and a warning there is noise over a refusal.
DEFAULT_NAMES = ("main", "master")
LS_REMOTE_BUDGET = 4.0   # seconds for every ls-remote of one evaluation; the hook timeout is 10


def _git_opts(opts):
    """(the last -C dir or None, the set of -c values) from GIT_PREFIX's captured options."""
    toks = opts.split()
    cdir = next((toks[i + 1] for i in range(len(toks) - 2, -1, -1) if toks[i] == "-C"), None)
    return cdir, {toks[i + 1] for i in range(len(toks) - 1) if toks[i] == "-c"}


def _deliberate(view, m, kind, cfg):
    return GUARD_OFF[kind] in cfg or bool(ALLOW_ENV.search(view[: m.start()]))


def unrecoverable(d, tip, exclude, extra_holders=()):
    """True when the commit `tip` would be reachable from no ref outside `exclude` — the one
    predicate the command-line rule and both git hooks share.

    exclude: full ref names being deleted (refs/heads/x, refs/remotes/origin/x). extra_holders:
    commit ids a ref is being SET to in the same operation (a rename, a delete-and-recreate) —
    they hold `tip` when it is one of them or an ancestor. A commit absent from this repo is held
    by nothing here. False whenever git cannot answer: no verdict, never a guess."""
    if git(["cat-file", "-e", f"{tip}^{{commit}}"], d) is None:
        return True
    for oid in extra_holders:
        if oid == tip or git(["merge-base", "--is-ancestor", tip, oid], d) is not None:
            return False
    out = git(["for-each-ref", "--contains", tip, "--format=%(refname)"], d)
    if out is None:
        return False
    # a symbolic */HEAD only aliases another ref, so it never holds anything on its own
    return not [r for r in out.split() if r not in exclude and not r.endswith("/HEAD")]


def _remote_state(d, remote, name, deadline):
    """(the branch the remote's HEAD points at, the remote sha of `name`) from ONE ls-remote.
    Queried, not read from refs/remotes/<remote>/HEAD: that ref is absent in a `git init` +
    `git remote add` repo, and the remote's own answer is what decides git's refusal anyway."""
    import time
    left = deadline - time.monotonic()
    if left <= 0:
        return None, None
    out = git(["ls-remote", "--symref", remote, "HEAD", f"refs/heads/{name}"], d, timeout=left) or ""
    head = sha = None
    for ln in out.splitlines():
        if ln.startswith("ref:"):
            ref = ln[4:].split("\t")[0].strip()
            if ref.startswith("refs/heads/"):
                head = ref[len("refs/heads/"):]
        elif ln.endswith(f"\trefs/heads/{name}"):
            sha = ln.split("\t")[0]
    return head, sha


def _push_delete(args):
    """(remote, branch) when these `git push` args delete a remote branch, else None."""
    toks = [t for t in args.split() if t and not REDIRECT_TOK.match(t)]
    if not toks:
        return None
    colon = next((t for t in toks if t.startswith(":") and len(t) > 1), None)
    flagged = any(t in ("--delete", "-d") for t in toks)
    if not colon and not flagged:
        return None
    positional = [t for t in toks if not t.startswith("-") and not t.startswith(":")]
    if not positional:
        return None
    remote = positional[0]
    name = None
    for i, t in enumerate(toks[:-1]):
        if t in ("--delete", "-d") and not toks[i + 1].startswith("-"):
            name = toks[i + 1]
            break
    if name is None and colon:
        name = colon[1:]
    if name is None:
        rest = [t for t in positional if t != remote]
        name = rest[-1] if rest else None
    if not name or name.startswith("-"):
        return None
    return remote, (name.rsplit(":", 1)[-1] if ":" in name else name)


def _resolvable(word):
    return bool(word) and "Q" != word and "$" not in word and "`" not in word


def check_branch_delete_unrecoverable(texts, bare_view, cwd=None, lit_view=None, **_):
    import time
    view = lit_view if lit_view is not None else bare_view
    for m in BRANCH_DELETE_LOCAL.finditer(view):
        cdir, cfg = _git_opts(m.group(1))
        toks = [t for t in m.group(2).split() if not REDIRECT_TOK.match(t)]
        if not any(t in BRANCH_DELETE_FLAGS for t in toks):
            continue                      # `git branch -v`, `--show-current`: not a deletion
        if _deliberate(view, m, "branch", cfg):
            continue
        d = resolve_dir(view[: m.start()], cdir, cwd)
        if not d:
            continue
        # every name is judged; one the tokenizer cannot resolve ($var, a spaced string) gets no
        # verdict on its own, without hiding the names around it
        names = [t for t in toks if not t.startswith("-") and _resolvable(t)]
        exclude = {f"refs/heads/{n}" for n in names}
        for name in names:
            tip = git(["rev-parse", "--verify", "--quiet", f"refs/heads/{name}^{{commit}}"], d)
            if tip is None:
                continue                  # no such local branch: git errors, nothing is lost
            if name in DEFAULT_NAMES:
                return True               # the default branch itself: never delete it
            # No separate merged-into-the-default test: if a branch's tip is an ancestor of the
            # default branch, the default branch IS a holder — measured redundant in 0.4.2.
            if unrecoverable(d, tip.strip(), exclude):
                return True
    deadline = time.monotonic() + LS_REMOTE_BUDGET
    seen = set()
    for m in PUSH_DELETE.finditer(view):
        cdir, cfg = _git_opts(m.group(1))
        target = _push_delete(m.group(2))
        if not target or not all(_resolvable(t) for t in target):
            continue
        if _deliberate(view, m, "push", cfg):
            continue
        d = resolve_dir(view[: m.start()], cdir, cwd)
        if not d or (d, target) in seen:
            continue
        seen.add((d, target))
        remote, name = target
        head, sha = _remote_state(d, remote, name, deadline)
        if head is not None and name == head:
            continue                      # git refuses it: nothing would be lost, no verdict
        if sha is None:
            continue                      # not on the remote (or out of budget): no verdict
        if name in DEFAULT_NAMES:
            # A conventional default the remote's HEAD no longer points at: git permits it, and it
            # breaks every consumer that resolves that name even though the local copy survives.
            return True
        if unrecoverable(d, sha, {f"refs/remotes/{remote}/{name}"}):
            return True
    return False


# ---- git/force-push-published: a force-shaped push over a branch the remote already has --------

def _push_force_targets(args, d):
    """[(remote, src, dest), ...] for a force-shaped `git push` arg string; [] when not force-shaped
    or not resolvable. Force-shaped = a --force/-f/--force-with-lease flag, a short cluster
    containing f (-qf), or a leading-+ refspec. --delete/-d pushes belong to the delete rule.
    Every refspec is judged; a bare name pushes local -> remote of the same name; with no refspec
    at all, the current branch. The remote defaults to remote.pushDefault, else the current
    branch's upstream remote, else the only configured remote."""
    toks = [t for t in args.split() if t and not REDIRECT_TOK.match(t)]
    if any(t in ("--delete", "-d") for t in toks):
        return []                          # a deletion, forced or not: the delete rule owns it
    if not any(t in FORCE_FLAGS or t.startswith("--force-with-lease=")
               or COMBINED_FORCE.fullmatch(t) or (t.startswith("+") and len(t) > 1) for t in toks):
        return []
    positional = [t for t in toks if not t.startswith("-")]
    if not positional or not all(_resolvable(t) for t in positional):
        return []
    remotes = (git(["remote"], d) or "").split()
    if positional[0] in remotes:
        remote, rest = positional[0], positional[1:]
    else:
        remote = (git(["config", "remote.pushDefault"], d) or "").strip() or None
        if not remote:
            up = (git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"], d) or "").strip()
            if up.startswith("refs/remotes/"):
                remote = up.split("/")[2]
        if not remote and len(remotes) == 1:
            remote = remotes[0]
        if not remote:
            return []
        rest = positional
    pairs = []
    for t in rest:
        if ":" in t:
            a, _, b = t.partition(":")
            if not a.lstrip("+"):
                continue                   # `:dest` deletes — the delete rule owns it
            pairs.append((a.lstrip("+"), b))
        else:
            pairs.append((t.lstrip("+"), t.lstrip("+")))
    if not pairs:
        cur = git(["symbolic-ref", "--short", "-q", "HEAD"], d)
        if cur is None:
            return []
        pairs = [("HEAD", cur.strip())]
    return [(remote, src, dest) for src, dest in pairs]


def check_force_push_published(texts, bare_view, cwd=None, lit_view=None, **_):
    import time
    view = lit_view if lit_view is not None else bare_view
    deadline = time.monotonic() + LS_REMOTE_BUDGET
    seen = set()
    for m in PUSH_FORCE.finditer(view):
        cdir, cfg = _git_opts(m.group(1))
        d = resolve_dir(view[: m.start()], cdir, cwd)
        if not d:
            continue
        # the delete override (WYS_ALLOW_BRANCH_DELETE) must NOT suppress this rule — only the
        # force-push override and the guard's own switch do (review finding, 2026-11-26)
        if GUARD_OFF["push"] in cfg or ALLOW_ENV_FORCE.search(view[: m.start()]):
            continue
        for remote, src, dest in _push_force_targets(m.group(2), d):
            if (d, remote, dest) in seen:
                continue
            seen.add((d, remote, dest))
            name = dest[len("refs/heads/"):] if dest.startswith("refs/heads/") else dest
            _, sha = _remote_state(d, remote, name, deadline)
            if sha is None:
                continue                  # not on the remote yet: a creation, nothing to overwrite
            tip = git(["rev-parse", "--verify", "--quiet", f"{src}^{{commit}}"], d)
            if tip is None:
                continue                  # cannot resolve what is being pushed: no verdict
            if _non_ff(d, sha, tip.strip()):
                return True
    return False


# ---- stateful zsh check: a glob that matches nothing aborts the command (and its pipeline) ----

GLOB_WORD = re.compile(r"[^\s;&|<>()\[\]{}\"'`]+")
GLOB_QUALIFIED = re.compile(r"[^\s;&|<>()\[\]{}\"'`]*[*?][^\s;&|<>()\[\]{}\"'`]*\([A-Za-z,]+\)")
BRACE_WORD = re.compile(r"\S*\{[^{}]*\}\S*")

# Statements are separated by ; && || and newlines, NOT by a single | : pipeline stages start
# together, so an earlier stage of the same pipeline creates nothing before the glob expands.
STATEMENT_SEP = re.compile(r"&&|\|\||;|\n")
# Words that introduce a command without being one.
STATEMENT_LEAD = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "(", "time",
                  "nocorrect", "command", "builtin"}
# Words that open or close a block and run nothing themselves.
STATEMENT_BLOCK = {"for", "select", "done", "fi", "esac", "}", ")", "in"}
# Commands that create no files, so the filesystem the hook sees is the one the glob will see.
READ_ONLY_COMMANDS = {"cd", "ls", "echo", "printf", "cat", "grep", "egrep", "head", "tail", "wc",
                      "stat", "pwd", "true", "false", "test", "[", "sort", "uniq", "date", "which",
                      "type", "file", "du", "df", "diff", "cmp", "sleep", "pgrep", "export", "find",
                      "setopt", "unsetopt"}
FIND_WRITES = re.compile(r"(^|\s)-(exec|execdir|ok|okdir|delete|fprint|fprint0|fprintf|fls)\b")
WRITE_REDIRECT = re.compile(r">>?(?!&)(?!\s*/dev/null)")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _statement_may_write(stmt):
    """True unless the statement is provably read-only. An unknown command counts as a writer:
    a rule that cannot tell what ran earlier must give no verdict (the plugin fails open)."""
    if WRITE_REDIRECT.search(stmt):
        return True
    words = stmt.split()
    while words and (words[0] in STATEMENT_LEAD or ASSIGNMENT.match(words[0])):
        words.pop(0)
    if not words or words[0] in STATEMENT_BLOCK:
        return False                       # empty, `for x in list`, `done`: no command ran
    command = os.path.basename(words[0])
    if command not in READ_ONLY_COMMANDS:
        return True
    return command == "find" and bool(FIND_WRITES.search(stmt))


def _earlier_statements_may_write(prefix):
    """True when a statement BEFORE the one holding the glob could have created files by the
    time the glob expands. `prefix` is the command text up to the glob word."""
    pieces = STATEMENT_SEP.split(prefix)
    return any(_statement_may_write(p) for p in pieces[:-1])   # the last piece is the glob's own


def check_unmatched_glob(texts, bare_view, cwd=None, **_):
    """True when a bare glob would expand to nothing: zsh then refuses to run that command
    ('no matches found'), and with it every stage of the same pipeline. An earlier `;`-separated
    statement has already run (measured), so it can also have created the files a later glob
    needs: such a glob gets no verdict unless every earlier statement is provably read-only."""
    if not bare_view or ("*" not in bare_view and "?" not in bare_view):
        return False
    # zsh option names ignore case and underscores: NULL_GLOB, nullglob and null_glob are one option
    if re.search(r"(?i)\bsetopt\b[^\n;&|]*\bnull_?glob\b", bare_view) or re.match(r"\s*noglob\b", bare_view):
        return False
    view = re.sub(r"\[\[.*?\]\]", " ", bare_view, flags=re.S)  # a [[ ]] pattern matches a string, not the fs
    view = re.sub(r"\bcase\b.*?\besac\b", " ", view, flags=re.S)  # so does a case PATTERN
    if re.search(r"(?i)\bsetopt\b[^\n;&|]*\bbare_?glob_?qual\b", bare_view):
        view = GLOB_QUALIFIED.sub(" ", view)                    # *.log(N) really is a qualifier now
    else:
        # The Bash tool runs zsh with bareglobqual OFF (measured 2026-11-25), so `*.log(N)` is a
        # pattern with a group -- "ends in .logN" -- and aborts like any glob that matches nothing.
        view = GLOB_QUALIFIED.sub(lambda m: re.sub(r"[()]", "", m.group(0)), view)
    view = BRACE_WORD.sub(" ", view)                           # brace expansion cannot be resolved here
    words = [(m.group(0), m.start()) for m in GLOB_WORD.finditer(view)]
    # obs 0221: a glob embedded in a flag value (--include=*.py) aborts the same way, unwarned
    words += [(m.group(1), m.start(1)) for m in
              re.finditer(r"--(?:include|exclude|exclude-from|files-from)=(\S*[?*]\S*)", view)]
    for word, pos in words:
        if word.startswith("--"):
            continue  # obs 0221: a flag's embedded glob (--include=*.py) is collected separately below
        if ("*" not in word and "?" not in word) or re.search(r"[$Q`]", word):
            continue  # a quoted span or a variable inside the word makes the expansion unknowable
        if _earlier_statements_may_write(view[:pos]):
            continue  # an earlier statement may create these files before the glob expands
        d = resolve_dir(view[:pos], None, cwd)  # the command's own `cd X` moves the glob's base
        if d is None:
            continue
        pattern = os.path.expanduser(word)
        target = pattern if os.path.isabs(pattern) else os.path.join(d, pattern)
        # one match answers "exists": a full expand over ~/.claude/projects took 11.85 s (> hook timeout)
        if next(glob.iglob(target, recursive=True), None) is None:
            return f"glob {word!r} matches nothing"
    return False


# ---- stateful check: a glob whose matches start with '-' hands the command options ----

STAGE_SEP = re.compile(r"&&|\|\||;|\n|\|")    # a `--` ends option parsing for its own stage only
END_OF_OPTIONS = re.compile(r"(^|\s)--(\s|$)")


def check_dash_glob(texts, bare_view, cwd=None, **_):
    """A detail string when a bare relative glob expands to a word starting with '-': the command
    parses it as a flag and reads nothing (~/.claude/projects folders are all named -Users-…),
    and with 2>/dev/null the zero-hit result looks exactly like 'no match'."""
    if not bare_view or ("*" not in bare_view and "?" not in bare_view):
        return False
    view = re.sub(r"\[\[.*?\]\]", " ", bare_view, flags=re.S)  # a [[ ]] pattern matches a string
    view = re.sub(r"\bcase\b.*?\besac\b", " ", view, flags=re.S)
    view = BRACE_WORD.sub(" ", view)
    for m in GLOB_WORD.finditer(view):
        word = m.group(0)
        if ("*" not in word and "?" not in word) or re.search(r"[$Q`]", word):
            continue  # a quoted span or a variable makes the expansion unknowable
        if word.startswith(("/", "~", ".", "-")):
            continue  # ./x, /abs, ~/x cannot expand to a leading '-'; -x is already an option
        prefix = view[: m.start()]
        if END_OF_OPTIONS.search(STAGE_SEP.split(prefix)[-1]):
            continue
        if _earlier_statements_may_write(prefix):
            continue
        d = resolve_dir(prefix, None, cwd)
        if d is None:
            continue
        # lazy + stop at 2: a full expand+sort over ~/.claude/projects took 2.6-5.3 s (2026-12-13)
        # shortcut: a huge tree with NO '-' names is still walked in full; prefilter top-level
        # names by '-' if a non-projects tree ever shows up slow in a profile
        dash = []
        for p in glob.iglob(os.path.join(d, word)):
            if os.path.relpath(p, d).startswith("-"):
                dash.append(os.path.relpath(p, d))
                if len(dash) > 1:
                    break
        if dash:
            return f"(`{word}` expands to `{dash[0]}`{' and more' if len(dash) > 1 else ''})"
    return False


# ---- new rules (0.4.0): dirty worktrees, argv leaks, stashes that skip untracked ----

WORKTREE_ADD = re.compile(r"\bgit(\s+-C\s+(\S+))?\s+worktree\s+add\b")


def dirty_paths(d, untracked_only=False):
    """The real (non-cache) dirty paths of the repo at d: staged, unstaged and untracked —
    or untracked only. [] when clean, None when git cannot answer (then: no verdict)."""
    out = git(["status", "--porcelain"], d)
    if out is None:
        return None
    paths = []
    for ln in out.splitlines():
        if untracked_only and not ln.startswith("?? "):
            continue
        p = ln[3:]
        if p and not _is_cache_path(p):
            paths.append(p)
    return paths


def check_worktree_add_dirty(texts, bare_view, cwd=None, **_):
    for m in WORKTREE_ADD.finditer(bare_view):
        d = resolve_dir(bare_view[: m.start()], m.group(2), cwd)
        if not d:
            continue
        real = dirty_paths(d) or []
        # a preceding `git stash -u` in the SAME command empties the source checkout first
        if real and not re.search(r"\bgit(?:\s+-C\s+\S+)?\s+stash\b[^;&|\n]*(?:-u|--include-untracked|-a|--all)\b",
                                  bare_view[: m.start()]):
            n = len(real)
            return (f"{n} uncommitted path{'s' if n != 1 else ''} "
                    f"{'stay' if n != 1 else 'stays'} behind in the source checkout.")
    return False


# per-checkout environments a worktree never inherits (tracked files only are checked out)
ENV_DIRS = (".venv", "venv", "node_modules")


def check_worktree_add_env_dirs(texts, bare_view, cwd=None, **_):
    """`git worktree add` from a checkout whose gitignored env dirs (.venv/, node_modules/) exist:
    the new tree has none of them, so its first test run fails or falls back to the system
    interpreter, a red suite that reads like a code regression (obs 0203: 2026-12-03, 2026-12-08)."""
    for m in WORKTREE_ADD.finditer(bare_view):
        d = resolve_dir(bare_view[: m.start()], m.group(2), cwd)
        if not d:
            continue
        # only IGNORED ones: an unignored env dir is untracked, and worktree-add-dirty names it
        found = [e for e in ENV_DIRS if os.path.isdir(os.path.join(d, e))
                 and git(["check-ignore", "-q", e], d, timeout=10) is not None]
        if found:
            return f"the new worktree will have none of: {', '.join(e + '/' for e in found)}."
    return False


# setsid: a Linux (util-linux) command — macOS ships none — kept so Linux command lines parse.
PS_WRAPPERS = {"sudo", "env", "nohup", "command", "exec", "time", "nice", "stdbuf", "setsid", "xargs"}
PS_ARGV_AUX = re.compile(r"^-{0,2}(?:aux|ax)(?:ww)?$")
PS_ARGV_O_SPEC = re.compile(r"(?:^|,)(?:args|command|cmd)(?:=|$)")
PGREP_LIST_FULL = ("--list-full",)


def _ps_argv_args(toks):
    """(argument tokens, command token) when a token IS a ps/pgrep invocation in command
    position, else (None, None): `echo ps aux` is not one. sudo may carry its own flags
    and value before the command (sudo -u root ps aux)."""
    for i, t in enumerate(toks):
        if t in ("ps", "pgrep") or t.endswith(("/ps", "/pgrep")):
            pre = toks[:i]
            if "sudo" in pre or all(s in PS_WRAPPERS or re.fullmatch(r"[A-Za-z_]\w*=\S*", s) for s in pre):
                return toks[i + 1:], t
    return None, None


def _ps_verdict(narrowed):
    """obs 0110 / D9: unnarrowed argv printing returns True (rule severity = block); a
    narrowing pipe (cut/wc/awk/head) downgrades the hit to a warn."""
    if narrowed:
        return {"severity": "warn",
                "detail": "argv-printing form, but the output is piped through cut/wc/awk/head "
                          "(narrowed) — downgraded to warn per D9"}
    return True


def check_ps_argv(texts, bare_view, **_):
    # obs 0110 / D9: unnarrowed argv printing BLOCKS (the payload is already captured by then);
    # piping the output through cut/wc/awk/head narrows it to a count/field and downgrades to warn
    NARROW = re.compile(r"\s*(cut|wc|awk|head)\b")
    for view in texts:
        segs = re.split(r"&&|\|\||[;|\n]|\|", view)
        for i, seg in enumerate(segs):
            args, cmd = _ps_argv_args(seg.split())
            if args is None or cmd is None:
                continue
            narrowed = any(NARROW.match(s) for s in segs[i + 1:])
            if cmd == "pgrep" or cmd.endswith("/pgrep"):
                # bare -l/--list print the process NAME only; argv needs -a (Linux),
                # -fl (BSD/Linux) or --list-full
                letters = "".join(t[1:] for t in args if re.fullmatch(r"-[A-Za-z]+", t))
                if any(t in PGREP_LIST_FULL for t in args):
                    return _ps_verdict(narrowed)
                if "a" in letters or ("l" in letters and "f" in letters):
                    return _ps_verdict(narrowed)
                continue
            short = ""
            for i, t in enumerate(args):
                if PS_ARGV_AUX.match(t):
                    return _ps_verdict(narrowed)
                if re.fullmatch(r"-[A-Za-z]+", t):
                    short += t[1:]  # separated short flags: -e -f is the same leak as -ef
                if not t.startswith("-"):
                    continue
                letters = t.lstrip("-")
                if letters == "format" or letters.endswith("o"):
                    spec = args[i + 1] if i + 1 < len(args) else ""
                    if PS_ARGV_O_SPEC.search(spec):
                        return _ps_verdict(narrowed)
                if re.fullmatch(r"-o(?:args|command)=?", t):
                    return _ps_verdict(narrowed)
            if ("e" in short and "f" in short) or "ww" in short:
                return _ps_verdict(narrowed)
    return False


STASH = re.compile(r"\bgit(\s+-C\s+(\S+))?\s+stash\b")
STASH_SAFE_SUB = {"list", "show", "pop", "apply", "drop", "clear", "branch", "create", "store"}
STASH_UNTRACKED_SAFE = {"-u", "--include-untracked", "--all", "-a"}


# A test runner piped into a sink whose exit is then consumed: pytest / python -m pytest /
# npm|yarn|pnpm|bun test / go|cargo|make test / a bash|sh tests/*.sh script, into tail|head|grep|tee|wc.
# A pipeline's exit is its LAST stage's, so `pytest | tail` reports tail's 0, not the suite's.
PIPE_RUNNER = re.compile(
    r"\b(?:python3?\s+-m\s+pytest|pytest|npm\s+(?:run\s+)?test|yarn\s+test|pnpm\s+test|bun\s+test|"
    r"go\s+test|cargo\s+test|make\s+test|(?:bash|sh)\s+tests/\S+\.sh|\./tests/\S+\.sh)"
    r"[^|\n;&]*\|\s*(tail|head|grep|tee|wc)\b")


GREP_Q_FLAG = re.compile(r"--quiet\b|-(?:[A-Za-z]*q[A-Za-z]*)\b")


def check_grep_q_mid_pipe(texts, bare_view, **_):
    """`grep -q` suppresses stdout, so a grep -q that is followed by a pipe on the same command
    always yields empty and the predicate is always false. Only the LAST stage of a pipeline may
    carry -q. (incident 2026-11-16: `grep -lq pat files | grep -v x` emptied a sudo-in-terminal
    --verify, which then reported NOT_VERIFIED while the launch had actually succeeded.)
    A quoted pattern containing `|` can false-positive; severity warn, message says so."""
    for m in re.finditer(r"\bgrep\b([^|\n;&]*)\|", bare_view):
        if GREP_Q_FLAG.search(m.group(1)):
            return ("grep -q mid-pipe: -q suppresses stdout, so this stage always yields empty and "
                    "the pipeline's predicate is always false (a `|` inside a quoted pattern can "
                    "false-positive this)")
    return False


def check_pipe_hides_exit(texts, bare_view, **_):
    """A test runner piped into tail/head/grep/tee whose exit code is then CONSUMED: followed by
    && or ||, its status read ($?), or the pipeline backgrounded (&) — a failing suite reads
    green (obs 0062 3x + obs 0097: a backgrounded `pytest | tail -6` said exit 0 with 8 failing).
    Plain `pytest | tail -3` with no consumer of the exit, a verdict already under
    `set -o pipefail`, and `cmd > log 2>&1; echo EXIT:$?` are all fine."""
    for m in PIPE_RUNNER.finditer(bare_view):
        before, after = bare_view[: m.start()], bare_view[m.end():]
        if re.search(r"\bset\s+-[A-Za-z]*o\s+pipefail\b", before):
            continue
        rest = after.split("\n", 1)[0]
        if re.search(r"&&|\|\||\$\?|(?<!&)&\s*$", rest):
            return (f"the pipeline's exit code is {m.group(1)}'s, not the test runner's — when the "
                    f"verdict is read from this line (&&/||/$?/background), a failing suite reports success")
    return False


# The completion notice of a run_in_background Bash call carries the exit code of the command's LAST
# statement, so `payload > log; echo EXIT:$?` reads "exit code 0" after a failed payload (obs 0173).
BG_REPORTERS = {"echo", "printf", "tail", "head", "cat", "grep", "egrep", "fgrep", "rg", "wc", "ls",
                "date", "true", ":", "tee", "sed", "awk", "sort", "uniq", "cut", "jq"}
BG_NOT_PAYLOAD = BG_REPORTERS | {"cd", "sleep", "export", "unset", "set", "source", ".", "local"}


def check_background_rc_tail(texts, bare_view=None, tool_input=None, **_):
    """run_in_background + a command whose final piece is a reporter after a real payload, joined by
    `;`/newline or a pipe (`payload | tail`, unless pipefail): the harness reports the reporter's exit.
    `X && reporter` and `X || reporter` are exempt (the first propagates, the second is a choice), as
    are `set -e` and a re-raised status (`exit $rc` is not a reporter)."""
    if not (tool_input or {}).get("run_in_background"):
        return False
    view = bare_view or ""
    if re.search(r"\bset\s+(-[A-Za-z]*e|-o\s+errexit)", view):
        return False
    stmts = [s.strip() for s in re.split(r"[;\n]", view) if s.strip()]
    if not stmts:
        return False
    last = [p.strip() for p in re.split(r"(&&|\|\||\|)", stmts[-1])]   # [cmd, sep, cmd, ...]
    if _cmd_word(last[-1]) not in BG_REPORTERS:
        return False
    sep = last[-2] if len(last) > 1 else ";"
    if sep in ("&&", "||") or (sep == "|" and re.search(r"\bset\s+-[A-Za-z]*o\s+pipefail\b", view)):
        return False
    earlier = [p for s in stmts[:-1] for p in re.split(r"&&|\|\||\|", s)] + last[:-1:2]
    return any(w and w not in BG_NOT_PAYLOAD for w in map(_cmd_word, earlier))


# git subcommands whose <pathspec> arguments are matched against the INDEX (case-sensitively) even
# on a case-insensitive filesystem: a wrong-case spelling stages a second spelling or reports a
# false ABSENCE for a tracked file (obs 0071: _playbooks typed as _PLAYBOOKS, twice).
GIT_PATHSPEC = re.compile(
    r"\bgit(?:\s+-C\s+(\S+))?\s+(add|commit|restore|status|log|ls-files|check-ignore)\b([^\n;|&]*)")
_PATHSPEC_VALUE_FLAGS = {"-m", "--message", "-F", "--file"}


def _pathspec_paths(rest):
    """Non-flag tokens after the subcommand; after `--` every token is a path; value-taking
    flags swallow the next token."""
    paths, skip_next, after_dd = [], False, False
    for t in rest.split():
        if skip_next:
            skip_next = False
            continue
        if t == "--":
            after_dd = True
            continue
        if not after_dd and t.startswith("-"):
            if t in _PATHSPEC_VALUE_FLAGS:
                skip_next = True
            continue
        paths.append(t.strip("\"'"))
    return paths


def _git(d, *args):
    """The module's own git() helper (None on failure) — stdout, stripped."""
    return (git(list(args), d, timeout=10) or "").strip()


def check_pathspec_case(texts, bare_view, cwd=None, **_):
    """A pathspec whose case differs from the index spelling, while core.ignorecase=true (the
    macOS default): `git ls-files -- <typed>` is empty but a case-twin is tracked, so read-only
    probes report absence and add/commit stage or miss the wrong spelling. Silent when the config
    is false (a case-sensitive volume: there the two spellings really are different files) or the
    target is not a repo."""
    for m in GIT_PATHSPEC.finditer(bare_view):
        d = resolve_dir(bare_view[: m.start()], m.group(1), cwd)
        if not d:
            continue
        for p in _pathspec_paths(m.group(3)):
            if not p or _git(d, "ls-files", "--", p):
                continue
            if _git(d, "config", "--get", "core.ignorecase") != "true":
                continue
            tracked = _git(d, "ls-files").split()
            twins = [t for t in tracked if t.lower() == p.lower()]
            if twins:
                return (f"{p} is spelled {twins[0]} in the index — git treats the two spellings as "
                        f"different paths, so this probe reports absence for a tracked file "
                        f"(and add/commit with it stages or misses the wrong spelling)")
    return False


SWITCH_CREATE = re.compile(
    r"\bgit(?:\s+-C\s+(\S+))?\s+(?:switch|checkout)\s+(?:-[A-Za-z]+\s+)*(-c|-C|-b|-B)\s+")


def check_switch_in_primary(texts, bare_view, cwd=None, **_):
    """A NEW branch (-c/-C for switch, -b/-B for checkout) cut in the repo's PRIMARY checkout
    (--git-dir == --git-common-dir): launchers and other tooling resolve through that checkout,
    so the switch changes what they run (obs 0073: five canonical checkouts switched for
    one-file edits). A linked worktree or a plain `git switch main` is fine. WARNING, not block:
    a fresh clone with no consumers is legitimate."""
    for m in SWITCH_CREATE.finditer(bare_view):
        d = resolve_dir(bare_view[: m.start()], m.group(1), cwd)
        if not d:
            continue
        gd = _git(d, "rev-parse", "--absolute-git-dir")
        cgd = _git(d, "rev-parse", "--git-common-dir")
        if not gd or not cgd:
            continue
        if not os.path.isabs(cgd):
            cgd = os.path.normpath(os.path.join(d, cgd))
        if gd == cgd:
            return ("this is the repo's PRIMARY checkout — other tooling resolves through it; a "
                    "branch switch here changes what they run. Cut a worktree instead: "
                    "git worktree add -b <branch> ../.wt/<name> origin/<default>")
    return False


def check_stash_untracked(texts, bare_view, cwd=None, **_):
    for m in STASH.finditer(bare_view):
        toks = re.split(r"[;&|\n]", bare_view[m.end():])[0].split()
        if toks and toks[0] in STASH_SAFE_SUB:
            continue
        args = toks[1:] if toks and toks[0] in ("push", "save") else toks
        if any(t in STASH_UNTRACKED_SAFE for t in args):
            continue
        d = resolve_dir(bare_view[: m.start()], m.group(2), cwd)
        if not d:
            continue
        if dirty_paths(d, untracked_only=True):
            return True
    return False


# ---- git/discards-uncommitted: a command that silently discards uncommitted work --------------
# Measured 2026-10-28 (echoprism Task 10): `git checkout -- <file> 2>/dev/null`, meant to revert a
# test mutation, also discarded the uncommitted backfill in the same file and exited 0. The
# pathspec form of checkout/restore restores from the index or a revision and NEVER refuses —
# unlike a branch switch, which either carries the changes or errors out. `reset --hard` and
# `clean -f` destroy the same class of work; one rule, because the same-command escape
# (`git stash -u`) and the repo-state read are shared.

DISCARD_CMD = re.compile(r"\bgit(?:\s+-C\s+(\S+))?\s+(checkout|switch|restore|reset|clean)\b([^;&|\n]*)")
REDIRECT_TOK = re.compile(r"^\d*[<>]{1,2}|^&?[<>]{1,2}")   # 2>/dev/null, >f, >>f, 2>&1: not pathspecs
STASH_U_BEFORE = re.compile(r"\bgit(?:\s+-C\s+\S+)?\s+stash\b[^;&|\n]*(?:-u|--include-untracked|-a|--all)\b")


def _discard_detail(n):
    return f"{n} uncommitted path{'s' if n != 1 else ''} would be discarded."


def _path_loss(d, paths, from_rev):
    """How many uncommitted paths a checkout/restore of `paths` would discard, or False.

    from_rev (checkout <rev> -- / restore --source): the worktree is rewritten from the rev, so a
    STAGED-only edit dies too — any real status in either column counts. From the index: only the
    unstaged difference (column Y) is destroyed; a staged-only file already matches the index, so
    `checkout --` is a no-op there. Untracked ('??') rows never count: git ERRORS on such a
    pathspec, it does not lose it. Cache rows never count (the siblings' noise filter). A path the
    tokenizer could not resolve (a quoted span, a $var) makes the whole match NO VERDICT — it may
    hold the trap, and guessing a pathspec from 'Q' would be invention.
    """
    if not paths or any("Q" in p or "$" in p for p in paths):
        return False
    out = git(["status", "--porcelain", "--", *paths], d)
    if out is None:
        return False
    n = 0
    for ln in out.splitlines():
        x, y, p = ln[0], ln[1], ln[3:]
        if x == "?" and y == "?":
            continue
        if _is_cache_path(p):
            continue
        if from_rev:
            if x != " " or y != " ":
                n += 1
        elif y not in (" ", "?"):
            n += 1
    return _discard_detail(n) if n else False


def check_discards_uncommitted(texts, bare_view, cwd=None, **_):
    for m in DISCARD_CMD.finditer(bare_view):
        toks = [t for t in m.group(3).split() if not REDIRECT_TOK.match(t)]
        d = resolve_dir(bare_view[: m.start()], m.group(1), cwd)
        if not d:
            continue
        # a `git stash -u` earlier in the SAME command segment empties the tree first (the same
        # escape as worktree_add_dirty's; both stop at a newline since 0.6.0)
        if STASH_U_BEFORE.search(bare_view[: m.start()]):
            continue
        sub = m.group(2)
        if sub in ("checkout", "switch"):
            if "--" in toks:
                sep = toks.index("--")
                rev = [t for t in toks[:sep] if not t.startswith("-")] if sub == "checkout" else []
                loss = _path_loss(d, toks[sep + 1:], bool(rev))
            elif sub == "switch":
                # switch never takes pathspecs: its positionals are branches, so only force discards
                if any(t in ("-f", "--force", "--discard-changes") for t in toks):
                    real = dirty_paths(d) or []
                    loss = _discard_detail(len(real)) if real else False
                else:
                    loss = False        # a plain switch carries the changes or refuses: no verdict
            else:
                force = any(t in ("-f", "--force") for t in toks)
                pos = [t for t in toks if not t.startswith("-")]
                if force and not pos:
                    real = dirty_paths(d) or []
                    loss = _discard_detail(len(real)) if real else False
                elif pos:
                    # Without `--`, git reads ONE resolvable revision as a switch (carries or
                    # refuses: no loss) and anything else as pathspecs. Resolve before judging:
                    # `checkout -f main` is a force-switch (any dirt dies), `checkout -f f.txt` is
                    # a forced path restore (only f.txt's dirt dies).
                    resolvable = (len(pos) == 1
                                  and git(["rev-parse", "--verify", "--quiet", pos[0]], d) is not None)
                    if resolvable:
                        real = dirty_paths(d) or []
                        loss = _discard_detail(len(real)) if (force and real) else False
                    else:
                        loss = _path_loss(d, pos, from_rev=False)
                else:
                    loss = False
            if loss:
                return loss
            continue
        if sub == "restore":
            # One pass over the tokens: flags are classified (with --source/-s consuming their
            # VALUE, which is a rev, never a path), everything else — before or after `--` — is a
            # pathspec, because restore always takes paths and `--` is optional for it.
            staged = worktree = source = False
            paths, after_dd, skip = [], False, False
            for t in toks:
                if after_dd:
                    paths.append(t)
                    continue
                if skip:
                    skip = False
                    continue
                if t == "--":
                    after_dd = True
                elif t.startswith("-"):
                    if t in ("--staged", "-S"):
                        staged = True
                    elif t in ("--worktree", "-W"):
                        worktree = True
                    elif t.startswith("--source="):
                        source = True
                    elif t in ("--source", "-s"):
                        source = True
                        skip = True
                    # other flags (--ours, --theirs, --merge) are deliberately not judged: they
                    # resolve a conflict rather than silently discard, and the spec is silent on
                    # them, so the conservative no-verdict default applies (cross-family review)
                else:
                    paths.append(t)
            if staged and not worktree:
                continue        # index-only: the worktree copy keeps the work — recoverable
            loss = _path_loss(d, paths, from_rev=source)
            if loss:
                return loss
            continue
        if sub == "reset":
            if "--" in toks:
                continue        # git refuses a hard reset with paths
            if "--hard" in toks:
                out = git(["status", "--porcelain"], d)
                if out is not None:
                    rows = [ln[3:] for ln in out.splitlines()
                            if not ln.startswith("??") and not _is_cache_path(ln[3:])]
                    if rows:
                        return _discard_detail(len(rows))
            continue
        # clean: every deleting form needs a force flag; -n is a dry run either way
        letters = "".join(t[1:] for t in toks if re.fullmatch(r"-[A-Za-z]+", t))
        if "n" in letters or "--dry-run" in toks or not ("f" in letters or "--force" in toks):
            continue
        pos = [t for t in toks if not t.startswith("-")]
        out = git(["status", "--porcelain", "--ignored"] + (["--", *pos] if pos else []), d)
        if out is None:
            continue
        keep = set()
        for ln in out.splitlines():
            p = ln[3:]
            if (ln.startswith("??") or ("x" in letters and ln.startswith("!!"))) and not _is_cache_path(p):
                keep.add(p)
        if keep:
            return _discard_detail(len(keep))
    return False


ARG_LIST_CMDS = ("grep", "find", "ls", "rm", "cp", "mv", "cat", "wc")
# setsid: a Linux (util-linux) command — macOS ships none — kept so Linux command lines parse.
CMD_WRAPPERS = {"sudo", "env", "nohup", "command", "exec", "time", "nice", "stdbuf", "setsid", "xargs"}
WRAPPER_VALUE_FLAGS = {"-u", "-n"}  # sudo -u USER CMD / nice -n N CMD: the next token is the value
UNQUOTED_ARG_VAR = re.compile(r"\$(?:\{(?!=)([A-Za-z_]\w*)\}|(?![{(])(?![_0-9])([A-Za-z_]\w*)(?![\w/.,\[]))")
FOR_LOOP_VAR = re.compile(r"\bfor\s+([A-Za-z_]\w*)\s+in\b")
ARRAY_ASSIGN = re.compile(r"(?:^|[\s;&|(])([A-Za-z_]\w*)=\(")
HIDES_STDERR = re.compile(r"2>\s*/dev/null|&>\s*/dev/null|2>>\s*/dev/null|2>&-|(?:^|[\s;&|])>\s*/dev/null\s+2>&1")


def _cmd_word(seg):
    """The segment's command word after skipping env assignments and wrappers — including a
    wrapper's flag cluster and, for value-taking flags, their value token. None when the
    segment has no plain command word."""
    toks = seg.split()
    i = 0
    while i < len(toks):
        t = toks[i]
        if re.fullmatch(r"[A-Za-z_]\w*=\S*", t) or t in CMD_WRAPPERS:
            i += 1
            continue
        if t in WRAPPER_VALUE_FLAGS:
            i += 2
            continue
        if t.startswith("-") and i > 0:  # a wrapper's own flag cluster: sudo -l, env -i
            i += 1
            continue
        break
    if i >= len(toks):
        return None
    return toks[i]


def check_unquoted_var_arglist(texts, bare_view=None, **_):
    """zsh passes an unquoted $var as ONE argument (no word splitting): a multi-path
    argument list becomes a single nonexistent path, and with stderr discarded the search
    reads as a clean empty result. Loop variables, same-command array assignments, ${=x}
    and $arr[@] / ${arr[@]} forms are exempt. Loop and array scoping is sequential: a name
    only exempts the segments from its for/array onward, never the ones before it."""
    loopvars, arrays = set(), set()
    for view in texts:
        for seg in re.split(r"&&|\|\||[;|\n]|\|", view):
            loopvars |= {m.group(1) for m in FOR_LOOP_VAR.finditer(seg)}
            arrays |= {m.group(1) for m in ARRAY_ASSIGN.finditer(seg)}
            if not HIDES_STDERR.search(seg):
                continue
            cmd = _cmd_word(seg)
            if cmd not in ARG_LIST_CMDS:
                continue
            m = re.search(r"\b" + cmd + r"\b", seg)
            if m is None:
                continue
            for v in UNQUOTED_ARG_VAR.finditer(seg):
                name = v.group(1) or v.group(2)
                if v.start() > m.start() and name not in loopvars and name not in arrays:
                    return True
    return False


def check_read_pages_non_pdf(texts, tool_input=None, **_):
    """Read's `pages` pages a PDF only; on any other file it is ignored WITHOUT an error and the
    call returns line 1 again, so a pager loop re-reads the same lines while believing it moved.
    0.18.0 (obs 0276, H1 approved): a rewritable shape is REDIRECTED via updatedInput, never
    blocked — an 'A-B' range becomes offset/limit, a bare N is dropped (the harness ignored it
    anyway, so the content is unchanged); only a value that cannot be mapped still blocks."""
    ti = tool_input or {}
    if "pages" not in ti or str(ti.get("file_path", "")).lower().endswith(".pdf"):
        return False
    raw = ti.get("pages")
    m = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", str(raw))
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a >= 1 and b >= a:
            return {"redirect": {"offset": a, "limit": b - a + 1},
                    "drop": ["pages"], "severity": "warn",
                    "detail": f"pages {raw} on a text file rewritten to offset={a} limit={b - a + 1} — lines have no pages"}
        return True                      # reversed or zero range: not rewappable
    if str(raw).strip().isdigit() and int(str(raw).strip()) >= 1:
        return {"redirect": {}, "drop": ["pages"], "severity": "warn",
                "detail": f"pages {raw} dropped — text files have no pages and the call reads from line 1 as before; offset=/limit= for a line range"}
    return True                          # unparseable: block, as before


def _top_level_segments(raw):
    """(start, end) spans of the raw command's top-level statements: split on ;, &&, ||, | and
    newlines outside quotes, comments and heredoc bodies. A heredoc body belongs to the segment
    that introduced it."""
    segs, start, i, n = [], 0, 0, len(raw)
    quote = None
    heredoc = None
    while i < n:
        c = raw[i]
        if heredoc is not None:
            eol = raw.find("\n", i)
            line = (raw[i:] if eol < 0 else raw[i:eol]).strip("\t").rstrip()
            if line == heredoc:
                heredoc = None
                i = eol if eol >= 0 else n   # the terminator's newline is a segment break
                continue
            i = (eol + 1) if eol >= 0 else n
            continue
        if quote:
            if c == "\\" and quote == '"':
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "\"'":
            quote = c
            i += 1
            continue
        if c == "\\":
            i += 2
            continue
        if c == "#":
            eol = raw.find("\n", i)
            i = (eol + 1) if eol >= 0 else n
            continue
        if c == "<" and raw[i:i + 2] == "<<":
            m = re.match(r"<<-?\s*(?:\"([A-Za-z_][A-Za-z0-9_]*)\"|'([A-Za-z_][A-Za-z0-9_]*)'|([A-Za-z_][A-Za-z0-9_]*))", raw[i:])
            if m:
                heredoc = m.group(1) or m.group(2) or m.group(3)
                i += m.end()
                continue
            i += 1
            continue
        if c in ";&|" or c == "\n":
            j = i
            while j < n and raw[j] == c:
                j += 1
            segs.append((start, i))
            i = j
            start = i
            continue
        i += 1
    segs.append((start, n))
    return [(s, e) for s, e in segs if raw[s:e].strip()]


def check_env_prefix_scope(texts, **_):
    """obs 0268: `VAR=x cmd` scopes VAR to that ONE command; a later bare $VAR after a top-level
    `;`, `&&`, `||`, `|` or newline is EMPTY — its file argument collapses and the command reads
    stdin, which hangs an agent shell. A plain assignment statement (nothing after the =) is the
    legal fix shape and never warns. Quote/comment/heredoc-aware on the raw text; warn-only."""
    raw = texts[0] if texts else ""
    if "=" not in raw or "$" not in raw:
        return False
    segs = _top_level_segments(raw)
    prefixed = []
    for idx, (start, end) in enumerate(segs):
        seg = raw[start:end]
        pos = 0
        names = []
        while True:
            m = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)(\+?=)(?:\"[^\"]*\"|'[^']*'|[^\s;&|]+)", seg[pos:])
            if not m:
                break
            names.append(m.group(1))
            pos += m.end()
        rest = seg[pos:].strip()
        if names and rest:
            prefixed.extend((nm, idx) for nm in names)
    for name, idx in prefixed:
        for j in range(idx + 1, len(segs)):
            if re.search(r"\$" + re.escape(name) + r"(?![A-Za-z0-9_])", raw[segs[j][0]:segs[j][1]]):
                return (f"${name} is read AFTER the '{name}=…' prefix — the prefix scoped it to the "
                        f"first command only, so that later read is empty")
    return False


def check_sed_mutation_specials(texts, **_):
    """obs 0269: a backtick inside a sed program breaks the sed script itself — BSD sed exits
    with a parse error, edits NOTHING, and the mutation drill that follows reads green."""
    raw = texts[0] if texts else ""
    if re.search(r"\bsed\b", raw) and "`" in raw:
        return ("a backtick in this command's sed program breaks the sed script itself (parse "
                "error, no edit, the drill reads green) — do the edit with a quoted python "
                "heredoc, and grep the mutated file before trusting the test verdict")
    return False


def check_app_bundle_binary(texts, **_):
    """obs 0280: an .app bundle's Contents/MacOS binary IS the GUI app — executing it (even with
    --help) launches a second instance over the user's running one. Warns only when the bundle
    path is the EXECUTED command word; reading it (strings/file/otool) is safe and passes."""
    raw = texts[0] if texts else ""
    for m in re.finditer(r"/[^\s'\";&|]*\.app/Contents/MacOS/[^\s'\";&|]*", raw):
        head = raw[:m.start()].rstrip()
        if not re.search(r"(?:\A|;|&&|\|\||\||\n|\s(?:sudo|env|time|nice|nohup|exec))$", head):
            continue
        return (f"running an app bundle's main binary ({m.group(0)}) launches the GUI app itself — "
                "a second instance replaces the user's running one, and stopping the probe can "
                "leave none. Find the CLI wrapper first (strings on the binary, the app's "
                "'Install CLI' menu, /usr/local/bin) and probe under a timeout with a "
                "before/after pgrep -x <App> count")
    return False


def _mid_indent(text, anchor):
    """True when `anchor` (starting with a space or tab) occurs after whitespace-only characters
    on its line — the 8-space anchor inside a 12-space line."""
    if not anchor or anchor[0] not in " \t":
        return False
    i = text.find(anchor)
    while i >= 0:
        line_start = text.rfind("\n", 0, i) + 1
        lead = text[line_start:i]
        if lead and not lead.strip(" \t"):
            return True
        i = text.find(anchor, i + 1)
    return False


def check_edit_anchor_mid_indent(texts, tool_input=None, **_):
    ti = tool_input or {}
    try:
        with open(str(ti.get("file_path", "")), encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return False                      # no such file (Edit creates nothing): no verdict
    multi = ti.get("edits")
    edits = multi if isinstance(multi, list) else [ti]
    return any(_mid_indent(text, str(e.get("old_string") or "")) for e in edits if isinstance(e, dict))


HASH_CHAIN = re.compile(r"(^|[\s;&|])#[^\n]*?(&&|\|\||[;|])")


def check_hash_comment_chain(texts, bare_view=None, **_):
    """obs 0124: a mid-line `# comment` swallows everything after it on the line, including a
    chained `&& cmd` — the chain silently never runs and the call reports success. texts[0] is
    the RAW command; texts[1:] are the parser's REAL comments (rule context raw+comment), so a
    '#' inside a quoted commit message never reaches here. A `# wys:allow` at end-of-line has no
    chain operator after it and never matches."""
    view = texts[0] if texts else ""
    if not view or "#" not in view:
        return False
    for c in texts[1:]:
        # the parser puts the whole rest of the line into the comment — a chain operator
        # INSIDE the comment text is exactly the swallowed chain
        m = re.search(r"(&&|\|\||[;|])", c)
        if m:
            return f"comment {c[:60]!r} swallows the chained command {m.group(1)!r} after it"
    return False


def check_write_overwrite_unread(texts, tool_input=None, cwd=None, session=None, **_):
    """obs 0156 / D21: a Write to a path that exists on disk and was NOT Read in this session is
    redirected to a suffixed sibling (updatedInput), never blocked — another session may have
    created the file after this session started. Returns a redirect dict."""
    ti = tool_input or {}
    path = ti.get("file_path") or ""
    if not path:
        return False
    target = path if os.path.isabs(path) else os.path.join(cwd or os.getcwd(), path)
    if not os.path.exists(target):
        return False
    if target in session_reads(session):
        return False
    base, ext = os.path.splitext(target)
    n = 1
    cand = f"{base}.unread-{n}{ext}"
    while os.path.exists(cand):
        n += 1
        cand = f"{base}.unread-{n}{ext}"
    return {"redirect": {"file_path": cand},
            "severity": "warn",
            "detail": f"target exists and was not Read in this session — redirected to {cand}"}


# --- git/inflight-op-destroy: aborting or removing an operation that is NOT fresh
# 2026-12-21: a free session ran `git rebase --abort` in a worktree another session had left mid-rebase,
# then removed that worktree and its branch. Nothing was lost (the work had shipped) but nobody authorised
# it, and a hook cannot know who STARTED an operation. It CAN see how long ago the operation last moved:
# a state that has sat for an hour is residue or someone else's; a fresh one is the caller's own work.
# shortcut: age is a proxy for "not mine" - a long conflict you really are resolving needs the override
# `# wys:allow git/inflight-op-destroy`; upgrade only if that override turns out to fire often.
INFLIGHT_ABORT = re.compile(GIT_PREFIX + r"\s+(rebase|merge|cherry-pick|revert|am)\s+--(?:abort|quit)\b")
# Each verb is checked only against ITS OWN operation's markers: `git cherry-pick --abort` while a stale
# MERGE is in flight is refused by git itself and destroys nothing, so it must not fire.
INFLIGHT_VERB_MARKERS = {"rebase": ("rebase-merge", "rebase-apply"), "merge": ("MERGE_HEAD",),
                         "cherry-pick": ("CHERRY_PICK_HEAD",), "revert": ("REVERT_HEAD",), "am": ("rebase-apply",)}
INFLIGHT_MARKERS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")
INFLIGHT_MIN_AGE_S = 3600


def _inflight_state(d, markers=INFLIGHT_MARKERS):
    """(marker, age in seconds) of the most recently moved in-progress operation in the worktree at d."""
    import time as _time
    best = None
    for name in markers:
        out = git(["rev-parse", "--git-path", name], d)
        if not out:
            continue
        p = out.strip()
        p = p if os.path.isabs(p) else os.path.join(d, p)
        try:
            age = _time.time() - os.stat(p).st_mtime
        except OSError:
            continue
        if best is None or age < best[1]:
            best = (name, age)
    return best


def check_inflight_op_destroy(texts, bare_view, cwd=None, **_):
    try:
        floor = float(os.environ.get("WYS_INFLIGHT_MIN_AGE_S", INFLIGHT_MIN_AGE_S))
    except ValueError:
        floor = INFLIGHT_MIN_AGE_S
    targets = []   # (directory, markers that count as "this command's operation")
    for m in INFLIGHT_ABORT.finditer(bare_view):
        d = resolve_dir(bare_view[: m.start()], _git_opts(m.group(1))[0], cwd)
        if d:
            targets.append((d, INFLIGHT_VERB_MARKERS[m.group(2)]))
    for m in WORKTREE_REMOVE.finditer(bare_view):
        d = resolve_dir(bare_view[: m.start()], m.group(2), cwd)
        if not d or m.group(3) == "Q":
            continue
        t = os.path.normpath(os.path.join(d, os.path.expanduser(m.group(3))))
        if os.path.isdir(t):
            targets.append((t, INFLIGHT_MARKERS))
    for d, markers in targets:
        st = _inflight_state(d, markers)
        if st and st[1] >= floor:
            return f"(a `{st[0]}` operation in {d} last moved {st[1] / 3600:.0f} h ago)"
    return False


CHECKS = {
    "home_typo": check_home_typo,
    "hash_comment_chain": check_hash_comment_chain,
    "write_overwrite_unread": check_write_overwrite_unread,
    "presence_check_silent": check_presence_check_silent,
    "read_pages_non_pdf": check_read_pages_non_pdf,
    "env_prefix_scope": check_env_prefix_scope,
    "sed_mutation_specials": check_sed_mutation_specials,
    "app_bundle_binary": check_app_bundle_binary,
    "edit_anchor_mid_indent": check_edit_anchor_mid_indent,
    "truncate_before_read": check_truncate_before_read,
    "equals_word": check_equals_word,
    "staged_conflict_markers": check_staged_conflict_markers,
    "worktree_remove_ignored": check_worktree_remove_ignored,
    "inflight_op_destroy": check_inflight_op_destroy,
    "unmatched_glob": check_unmatched_glob,
    "dash_glob": check_dash_glob,
    "worktree_add_dirty": check_worktree_add_dirty,
    "worktree_add_env_dirs": check_worktree_add_env_dirs,
    "ps_argv": check_ps_argv,
    "pipe_hides_exit": check_pipe_hides_exit,
    "background_rc_tail": check_background_rc_tail,
    "grep_q_mid_pipe": check_grep_q_mid_pipe,
    "pathspec_case": check_pathspec_case,
    "switch_in_primary": check_switch_in_primary,
    "stash_untracked": check_stash_untracked,
    "unquoted_var_arglist": check_unquoted_var_arglist,
    "branch_delete_unrecoverable": check_branch_delete_unrecoverable,
    "force_push_published": check_force_push_published,
    "discards_uncommitted": check_discards_uncommitted,
    "python_shebang_mismatch": check_python_shebang_mismatch,
    "pytest_n_without_xdist": check_pytest_n_without_xdist,
}


# ---- the git-level guard (0.6.0): git's own reference-transaction and pre-push hooks ---------
# A PreToolUse hook judges the command an agent TYPES; every other route to a branch deletion
# ($VAR, bash -c, update-ref -d, a script, a Python subprocess) is invisible to it. Git's ref
# transaction is the choke point all of them pass. Installed by `git-guard`, run only under Claude.
# The same pre-push choke point also refuses a NON-fast-forward update of a branch that already
# exists on the remote — the shape every force-push takes, forced or not (git rejects the
# unforced form only after this hook has run, measured 2026-11-26).

ZERO_OID = "0" * 40
GUARD_NAMES = {"ref": "wys-branch-guard", "push": "wys-push-guard"}


def _is_zero(oid):
    return bool(oid) and not oid.strip("0")


def _refusal(what, why, native, env, remedy="merge it or push it somewhere first"):
    return (f"{MARK}: ✖ refused {what} — {why}\n"
            f"  {remedy}; if you really mean it, either of:\n"
            f"    {native}\n    {env}\n")


def _ps_toks(pid):
    """(ppid, argv tokens) of pid from ps, or None when ps cannot answer. Shared by the
    parent-git-ancestor detectors below (monkeypatchable in tests)."""
    import subprocess
    try:
        p = subprocess.run(["ps", "-o", "ppid=,args=", "-p", str(pid)],
                           capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    f = p.stdout.split()
    if len(f) < 2:
        return None
    return f[0], f[1:]


def _git_ancestor_toks():
    """argv tokens of the first `git` ancestor of this process (4 levels up), or None. The hook
    process sits under the one-liner's sh, which sits under that git."""
    pid = os.getppid()
    for _ in range(4):
        r = _ps_toks(pid)
        if r is None:
            return None
        ppid, toks = r
        if toks and os.path.basename(toks[0]) == "git":
            return toks
        if not ppid.isdigit() or int(ppid) <= 1:
            return None
        pid = int(ppid)
    return None


def _parent_is_branch_move():
    """True when the git process that opened this transaction is `git branch -m/-M/--move`.

    Measured (git 2.56): a rename DELETES the old ref first and creates the new one in a later
    transaction, so at `prepared` the new name does not exist yet and the refs alone cannot tell a
    rename from a loss. The argv of the git process that runs the hook can: it is the first `git`
    ancestor (python sits under the one-liner's sh, which sits under that git). A move never loses
    commits. When ps cannot answer, or no git ancestor is found in 4 levels: False — a refusal,
    overridable."""
    toks = _git_ancestor_toks()
    if toks is None or "branch" not in toks:
        return False
    after = toks[toks.index("branch") + 1:]
    return any(t in ("-m", "-M", "--move") or re.fullmatch(r"-[a-zA-Z]*[mM][a-zA-Z]*", t)
               for t in after)


def _parent_is_pack_refs():
    """True when the git ancestor runs `pack-refs`: it deletes every LOOSE ref in one transaction
    and re-creates it packed with the SAME value — a ref moving from loose to packed is not a
    deletion. Measured 2026-10-31 and again 2026-11-03 (rtc ship cleanup): the guard refused
    during pack-refs and its message pointed at force-deleting the branch (waypoint
    watch-your-step-the-git-level)."""
    toks = _git_ancestor_toks()
    return bool(toks) and "pack-refs" in toks


def _patch_equivalent_ref(d, tip, exclude):
    """A ref whose history already contains every commit of `tip` by patch-id -- the same changes
    reached it by cherry-pick or rebase -- or None. Consulted only on the refusal path (cold):
    sha-reachability cannot see patch-equivalence, so a branch whose content landed elsewhere as
    a different sha reads as unrecoverable and the refusal would claim a loss that is not one
    (2026-12-16, motion-pipeline). `git cherry <ref> <tip>` lists tip's commits absent from <ref>
    by patch-id, marking each `-` when an equivalent patch exists in <ref> and `+` when none
    does; NO `+` line means the content survives in <ref>. None when git cannot answer:
    no verdict, never a guess -- and a None reads as the plain refusal."""
    out = git(["for-each-ref", "--format=%(refname)"], d)
    if out is None:
        return None
    for ref in out.split():
        if ref in exclude or ref.endswith("/HEAD"):
            continue
        ch = git(["cherry", ref, tip], d, timeout=10)
        if ch is not None and not [ln for ln in ch.splitlines() if ln.startswith("+")]:
            return ref
    return None


def git_hook_ref(phase, lines, d, renaming=False, packing=False):
    """(exit code, message) for one reference-transaction call. Only `prepared` can refuse: the
    refs are locked and the transaction can still be aborted there, never after it. `renaming`:
    the transaction belongs to a `git branch -m` (see _parent_is_branch_move). `packing`: it
    belongs to `git pack-refs` (see _parent_is_pack_refs) — same-value loose->packed moves."""
    if phase != "prepared" or renaming or packing:
        return 0, ""
    deletions, holders = [], set()
    for ln in lines:
        f = ln.split()
        if len(f) < 3:
            continue
        old, new, ref = f[:3]
        if _is_zero(new):
            if ref.startswith("refs/heads/"):
                deletions.append((old, ref))
        else:
            holders.add(new)             # a ref SET in this transaction holds what it points at
    exclude = {ref for _, ref in deletions}
    refused = []
    for old, ref in deletions:
        tip = None if _is_zero(old) else old   # `branch -D` passes zeros; resolve it ourselves
        tip = tip or (git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], d) or "").strip()
        if tip and unrecoverable(d, tip, exclude, holders):
            refused.append((ref[len("refs/heads/"):], _patch_equivalent_ref(d, tip, exclude)))
    if not refused:
        return 0, ""
    names = " ".join(name for name, _ in refused)
    why = "its commits are reachable from no other branch, tag or remote-tracking ref"
    equivs = [(name, e) for name, e in refused if e]
    if equivs and len(equivs) == len(refused):
        why = (f"its commits are reachable from no other branch, tag or remote-tracking ref, but "
               f"the same changes already exist on {equivs[0][1]} (patch-equivalent - deleting "
               f"loses nothing)")
    elif equivs:
        why += "; " + "; ".join(f"{n}'s content already exists on {e} (patch-equivalent)"
                                for n, e in equivs)
    return 1, _refusal(f"deleting branch {names}", why,
                       f"git -c hook.{GUARD_NAMES['ref']}.enabled=false branch -D {names}",
                       f"WYS_ALLOW_BRANCH_DELETE=1 git branch -D {names}")


def _non_ff(d, remote_oid, local_oid):
    """True when pushing `local_oid` over `remote_oid` would be a NON-fast-forward update: the
    remote tip is absent from this repository (the worst case — we cannot see what a rewrite would
    discard) or is not an ancestor of the local tip. The absent case is checked first on purpose:
    a force-push over commits this repo has never fetched is the one that loses work silently."""
    if git(["cat-file", "-e", f"{remote_oid}^{{commit}}"], d) is None:
        return True
    return git(["merge-base", "--is-ancestor", remote_oid, local_oid], d) is None


def git_hook_push(remote, lines, d):
    """(exit code, message) for one pre-push call: refuse deleting a remote branch whose commits
    exist nowhere here outside refs/remotes/<remote>/<branch> itself, and refuse a
    non-fast-forward UPDATE of a branch that already exists on the remote — the shape every
    force-push takes, forced or not."""
    for ln in lines:
        f = ln.split()
        if len(f) < 4:
            continue
        _, local_oid, remote_ref, remote_oid = f[:4]
        if not remote_ref.startswith("refs/heads/"):
            continue
        name = remote_ref[len("refs/heads/"):]
        if _is_zero(local_oid):
            if os.environ.get("WYS_ALLOW_BRANCH_DELETE") == "1":
                continue                  # the delete override still covers deletions
            lost = (name in DEFAULT_NAMES
                    or unrecoverable(d, remote_oid, {f"refs/remotes/{remote}/{name}"}))
            if lost:
                why = ("it is a default branch every consumer resolves" if name in DEFAULT_NAMES
                       else "its commits exist nowhere else in this repository")
                return 1, _refusal(f"deleting {remote}/{name}", why,
                                   f"git -c hook.{GUARD_NAMES['push']}.enabled=false push {remote} --delete {name}",
                                   f"WYS_ALLOW_BRANCH_DELETE=1 git push {remote} --delete {name}")
            continue
        if _is_zero(remote_oid) or os.environ.get("WYS_ALLOW_FORCE_PUSH") == "1":
            continue                      # a new remote branch, or a deliberate rewrite: nothing to refuse
        if _non_ff(d, remote_oid, local_oid):
            if git(["cat-file", "-e", f"{remote_oid}^{{commit}}"], d) is None:
                why = (f"{remote}/{name} now points at a commit this repository has never fetched — "
                       f"git fetch, then merge {remote}/{name} in; do not rewrite it")
            else:
                why = "it would replace commits other clones may already have fetched"
            return 1, _refusal(f"force-pushing over {remote}/{name}", why,
                               f"git -c hook.{GUARD_NAMES['push']}.enabled=false push {remote} --force {name}",
                               f"WYS_ALLOW_FORCE_PUSH=1 git push {remote} --force {name}",
                               remedy="merge the remote's work in first (a merge only appends)")
    return 0, ""


def cmd_git_hook(args, stdin_text, cwd):
    """`git-hook ref <phase>` / `git-hook push <remote> <url>`: what git's hooks run. Exits 0 on
    anything but a positive verdict — an internal error must never block git."""
    if not os.environ.get("CLAUDECODE"):
        return 0
    # the branch-delete override covers the REF hook only; the push hook's delete branch reads it
    # itself, so it must not disable the non-fast-forward refusal (review finding, 2026-11-26)
    if args[:1] == ["ref"] and os.environ.get("WYS_ALLOW_BRANCH_DELETE") == "1":
        return 0
    try:
        lines = stdin_text.splitlines()
        if args[:1] == ["ref"] and len(args) >= 2:
            deleting = args[1] == "prepared" and any(
                len(f) >= 3 and _is_zero(f[1]) and f[2].startswith("refs/heads/")
                for f in (ln.split() for ln in lines))
            code, msg = git_hook_ref(args[1], lines, cwd, renaming=deleting and _parent_is_branch_move(),
                                     packing=deleting and _parent_is_pack_refs())
        elif args[:1] == ["push"] and len(args) >= 2:
            code, msg = git_hook_push(args[1], lines, cwd)
        else:
            sys.stderr.write(f"{MARK}: git-hook: unknown hook {args!r}, allowed\n")
            return 0
    except Exception as e:
        sys.stderr.write(f"{MARK}: git guard internal error, allowed ({type(e).__name__}: {e})\n")
        return 0
    if msg:
        sys.stderr.write(msg)
    return code


GUARD_EVENTS = {"ref": "reference-transaction", "push": "pre-push"}


def guard_command(kind, script):
    """The one-liner git runs. Its SHAPE is load-bearing: git appends "$@" to a one-line hook, so
    the LAST command must accept arbitrary arguments — an `exit 0` there runs as `exit 0 prepared`,
    errors, and aborts the transaction (measured: an ordinary commit failed). The ref hook ends in
    `true` (ignores them), the push hook in the `exec` that consumes them.

    The ref hook fires for EVERY ref update, so Python starts only when a stdin line is a
    refs/heads/ deletion (a zero NEW oid): 74 ms per transaction otherwise, against 9 ms with no
    guard. Outside Claude or with the script gone, nothing past the first tests runs."""
    # the ref hook honours the branch-delete override in its shell head; the push hook must NOT —
    # its python side applies the override to deletions only, so non-ff refusals stay armed
    head = ('[ -n "$CLAUDECODE" ] || exit 0; '
            + ('[ "${WYS_ALLOW_BRANCH_DELETE:-}" = 1 ] && exit 0; ' if kind == "ref" else "")
            + f"f='{script}'; [ -f \"$f\" ] || exit 0; ")
    if kind == "push":
        return head + 'exec python3 "$f" git-hook push'
    return (head + '[ "$1" = prepared ] || exit 0; l=$(cat); case "$l" in *" ' + ZERO_OID
            + ' refs/heads/"*) printf \'%s\\n\' "$l" | python3 "$f" git-hook ref prepared || exit 1;; '
            "esac; true")


def _gcfg(*args):
    import subprocess
    p = subprocess.run(["git", "config", "--global", *args], capture_output=True, text=True, timeout=5)
    return p.stdout.strip() if p.returncode == 0 else None


def _set_global(key, value):
    import subprocess
    p = None
    for _ in range(5):                    # a concurrent session may hold the config lock briefly
        p = subprocess.run(["git", "config", "--global", "--replace-all", key, value],
                           capture_output=True, text=True, timeout=5)
        if p.returncode == 0:
            return
        import time
        time.sleep(0.1)
    raise RuntimeError((p.stderr.strip() if p else "") or f"git config {key} failed")


def _hook_list(event, *cfg):
    """`git hook list --show-scope <event>` as git itself sees it — run inside a throwaway repo,
    because OUTSIDE a repository git lists no config hooks at all (exit 1, even one passed with -c;
    measured). A session started in ~ would otherwise read every git as unsupported."""
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory(prefix="wys-hooklist-") as d:
        subprocess.run(["git", "init", "-q", d], capture_output=True, timeout=5)
        args = ["git", *[x for c in cfg for x in ("-c", c)], "hook", "list", "--show-scope", event]
        return subprocess.run(args, cwd=d, capture_output=True, text=True, timeout=5).stdout


def _config_hooks_supported():
    return "wysprobe" in _hook_list("reference-transaction", "hook.wysprobe.event=reference-transaction",
                                    "hook.wysprobe.command=true")


def git_guard(action, script=None):
    """(exit code, text to print) for `git-guard ensure|install|uninstall|status`. Writes ONLY
    hook.wys-branch-guard.* and hook.wys-push-guard.* in the GLOBAL config, which git's own
    `git hook list --show-scope` displays, and never re-enables a guard the user disabled."""
    script = os.path.realpath(script or __file__)
    names = {kind: f"hook.{GUARD_NAMES[kind]}" for kind in GUARD_NAMES}
    if action == "status":
        lines = []
        for kind, event in GUARD_EVENTS.items():
            lines.append(f"{event}: " + (_hook_list(event).strip().replace("\n", "; ") or "(no hooks)"))
            lines.append(f"  {names[kind]}.enabled = {_gcfg(names[kind] + '.enabled') or 'unset (on)'}")
        lines.append(f"  script: {script} ({'present' if os.path.isfile(script) else 'MISSING'})")
        if not _config_hooks_supported():
            lines.append("  this git has no config-based hooks (hook.<name>.command): the guard cannot run here")
        return 0, "\n".join(lines) + "\n"
    if action == "uninstall":
        for kind in GUARD_NAMES:
            _set_global(names[kind] + ".enabled", "false")
        return 0, (f"{MARK}: git guard disabled (hook.wys-*-guard.enabled=false in ~/.gitconfig; "
                   "it stays off — re-enable with: watch-your-step.py git-guard install)\n")
    if "'" in script:
        return 0, f"{MARK}: git guard not installed — its path contains a single quote: {script}\n"
    if not _config_hooks_supported():
        return 0, ""                      # this git has no config-based hooks; `status` says so
    if action == "install":
        for kind in GUARD_NAMES:
            _set_global(names[kind] + ".enabled", "true")
    installed = updated = False
    for kind, event in GUARD_EVENTS.items():
        key = names[kind]
        if _gcfg(key + ".enabled") == "false":
            continue                      # the user opted out: never touch it again
        want = guard_command(kind, script)
        have = _gcfg(key + ".command")
        if (_gcfg("--get-all", key + ".event") or "").splitlines() != [event]:
            _set_global(key + ".event", event)
        if have is None:
            installed = True
        elif have != want:
            updated = True
        if have != want:
            _set_global(key + ".command", want)
    if installed:
        return 0, (f"{MARK}: installed a git branch-deletion guard in ~/.gitconfig "
                   "(hook.wys-branch-guard, hook.wys-push-guard) — remove: watch-your-step.py git-guard uninstall\n")
    if updated:
        return 0, f"{MARK}: updated the git guard's script path to {script}\n"
    return 0, ""


def cmd_git_guard(args):
    if len(args) != 1 or args[0] not in ("ensure", "install", "uninstall", "status"):
        sys.stderr.write("usage: watch-your-step.py git-guard ensure|install|uninstall|status\n")
        return 2
    try:
        code, out = git_guard(args[0])
    except Exception as e:                # never break a session start over the guard
        sys.stdout.write(f"{MARK}: git guard {args[0]} failed, nothing changed ({type(e).__name__}: {e})\n")
        return 0
    sys.stdout.write(out)
    return code


def load_rules(path=None):
    with open(path or os.environ.get("WATCH_YOUR_STEP_RULES") or DEFAULT_RULES, encoding="utf-8") as f:
        return json.load(f)["rules"]


def load_primer_notes(path=None):
    """Top-level "primer_notes" of rules.json: primer-only lines for traps the guard does not
    match (harness-level guards, response protocols). Empty when absent — never an error."""
    with open(path or os.environ.get("WATCH_YOUR_STEP_RULES") or DEFAULT_RULES, encoding="utf-8") as f:
        return json.load(f).get("primer_notes", [])


def _reads_file(session):
    """Session-scoped record of paths Read in this session (obs 0156/D21). Overridable for tests."""
    d = os.environ.get("WYS_READS_DIR") or os.path.join(os.environ.get("TMPDIR", "/tmp"), "wys-reads")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{session or 'nosession'}.jsonl")


def record_read(tool, tool_input, session=None):
    if tool == "Read":
        p = (tool_input or {}).get("file_path") or (tool_input or {}).get("notebook_path")
        if p:
            with open(_reads_file(session), "a", encoding="utf-8") as f:
                f.write(p + "\n")


def session_reads(session):
    try:
        with open(_reads_file(session), encoding="utf-8") as fh:
            return {line.strip() for line in fh if line.strip()}
    except OSError:
        return set()


def evaluate(tool, tool_input, shell=None, user=None, rules=None, cwd=None, strict=False, session=None):
    """Return the rules a tool call trips, in rules-file order.

    strict=True (the `test` probe) re-raises a check that crashes or names no CHECKS entry instead
    of reading it as 'did not fire': hook mode fails open, a probe that does so lies.
    A check may return a dict to override the hit (severity/detail/redirect), or a string as detail."""
    rules = load_rules() if rules is None else rules
    shell = shell or os.environ.get("WATCH_YOUR_STEP_SHELL") or os.path.basename(os.environ.get("SHELL", "sh"))
    user = user or os.environ.get("WATCH_YOUR_STEP_USER") or getpass.getuser()
    disabled = {s.strip() for s in os.environ.get("WATCH_YOUR_STEP_DISABLE", "").split(",") if s.strip()}
    if "all" in disabled:
        return []
    if tool == "Bash":
        cmd = tool_input.get("command") or ""
        view, parts = split_command(cmd)
        # only a REAL comment carries the marker — never a commit message or a heredoc body
        allowed = {a for c in parts["comment"] for m in ALLOW.finditer(c)
                   for a in re.split(r"[,\s]+", m.group(1)) if a}
        lit_view = parts["lit"][-1]
    else:
        path = next((tool_input[k] for k in PATH_KEYS if tool_input.get(k)), "")
        view, parts = path, {k: [] for k in CONTEXTS}
        parts["raw"].append(path)
        allowed = set()
        lit_view = path
    hits = []
    # 2026-11-19: tool/shell-tool-casing matches on the TOOL NAME, not the command text, so it
    # must be consulted before the Bash/non-Bash branch split below (a lowercase 'bash' never
    # reaches the Bash branch). tools ["*"] means every tool name is checked.
    for rule in rules:
        if rule["id"] == "tool/shell-tool-casing" and rule["id"] not in disabled:
            if "*" in rule["tools"] or tool in rule["tools"]:
                if re.search(rule["pattern"], str(tool)):
                    hits.append({**rule, "detail": "tool name"})
    for rule in rules:
        rid = rule["id"]
        if rule["id"] == "tool/shell-tool-casing":
            continue
        if tool not in rule["tools"] or rid in disabled or rid in allowed:
            continue
        if rule["shells"] and shell not in rule["shells"]:
            continue
        texts = [t for ctx in rule["context"] for t in parts[ctx]]
        frag = None
        if "check" in rule:
            try:
                fired = CHECKS[rule["check"]](texts, bare_view=view, lit_view=lit_view, user=user,
                                              cwd=cwd, tool_input=tool_input, session=session)
            except Exception as e:  # a check that cannot decide (git missing, timeout) never blocks
                if strict:
                    raise RuntimeError(f"rule {rid}: check {rule['check']!r} raised "
                                       f"{type(e).__name__}: {e}") from e
                fired = False
        else:
            frag = None
            for t in texts:
                m = re.search(rule["pattern"], t)
                if m:
                    frag = m.group(0)  # obs 0129: quote the offending fragment in the verdict
                    break
            fired = frag is not None
        if isinstance(fired, dict):  # obs 0110/0156: check overrides severity/detail/redirect
            hits.append({**rule, **fired})
        elif isinstance(fired, str) and fired:
            hits.append({**rule, "detail": fired})
        elif fired:
            if frag:
                hits.append({**rule, "detail": f"matched {frag[:80]!r}"})
            else:
                hits.append(rule)
    return hits


def render(hits):
    lines = []
    for h in hits:
        verdict = "✖ BLOCKED" if h["severity"] == "block" else "⚠ warning"
        msg = h["message"] + (f" {h['detail']}" if h.get("detail") else "")
        lines.append(f"{MARK}: {verdict} — {msg}")
        lines.append(f"  fix: {h['fix']}")
        lines.append(f"  rule: {h['id']} · incident {h['incident']}")
    lines.append("  (intended? end the command with  # wys:allow <rule-id>)")
    return "\n".join(lines)


def hook_output(hits, tool_input=None):
    if not hits:
        return None
    hits = sorted(hits, key=lambda h: h["severity"] != "block")
    out = {"hookEventName": "PreToolUse"}
    redir_hit = next((h for h in hits if h.get("redirect") is not None), None)
    if redir_hit is not None:
        # obs 0156 / D21: redirect the Write to a suffixed sibling instead of blocking.
        # 0.18.0 (obs 0276): the redirect may also DROP keys ("drop": [...]) — a Read pages
        # rewrite removes the ignored parameter so the loop cannot repeat.
        ti = dict(tool_input or {})
        ti.update(dict(redir_hit["redirect"]))
        for k in redir_hit.get("drop") or []:
            ti.pop(k, None)
        out["permissionDecision"] = "allow"
        out["updatedInput"] = ti
        out["additionalContext"] = render(hits)
    elif hits[0]["severity"] == "block":
        out["permissionDecision"] = "deny"
        out["permissionDecisionReason"] = render(hits)
    else:
        out["additionalContext"] = render(hits)
    return {"hookSpecificOutput": out}


def cmd_check():
    try:
        payload = json.load(sys.stdin)
        tool = payload.get("tool_name", "")
        ti = payload.get("tool_input") or {}
        record_read(tool, ti, session=payload.get("session_id"))
        result = hook_output(evaluate(tool, ti, cwd=payload.get("cwd"),
                                      session=payload.get("session_id")), tool_input=ti)
    except Exception as e:  # fail open: our bug must never stall a session
        sys.stderr.write(f"{MARK}: internal error, call allowed ({type(e).__name__}: {e})\n")
        return 0
    if result:
        sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_test(args):
    tool, shell = "Bash", None
    while args and args[0] in ("--tool", "--shell"):
        if len(args) < 2:
            usage(sys.stderr)
            return 2
        if args[0] == "--tool":
            tool = args[1]
        else:
            shell = args[1]
        args = args[2:]
    if not args:
        usage(sys.stderr)
        return 2
    text = " ".join(args)
    tool_input = {"command": text} if tool == "Bash" else {"file_path": text}
    try:
        hits = evaluate(tool, tool_input, shell=shell, strict=True)
    except RuntimeError as e:
        sys.stderr.write(f"{MARK}: ✖ check error — the probe cannot vouch for this command: {e}\n")
        return 1
    print(render(hits) if hits else f"{MARK}: clean")
    return 0


def cmd_rules():
    for r in load_rules():
        shells = ",".join(r["shells"]) or "any shell"
        print(f"{r['severity']:5}  {r['id']:32}  {', '.join(r['tools'])} · {shells}")
    return 0


def build_primer(rules, shell="zsh", disabled=(), notes=()):
    """The SessionStart injection: one line per enabled rule for this shell, grouped by prefix.

    `notes` are primer-only lines (rules.json top-level "primer_notes") for traps the guard itself
    does not match — they always print, under a notes/ group. Returns "" when nothing applies
    (disabled == "all", every id disabled, or the shell excludes all rules) so the hook prints
    nothing. A rule without a primer is skipped here; tests/test_primer.py is the barrier that
    keeps one from shipping in rules.json."""
    if isinstance(disabled, str):
        disabled = {s.strip() for s in disabled.split(",") if s.strip()}
    if "all" in disabled:
        return ""
    groups = {}
    for r in rules:
        if r["id"] in disabled:
            continue
        if r["shells"] and shell not in r["shells"]:
            continue
        primer = r.get("primer") or ""
        if not primer:
            continue
        groups.setdefault(r["id"].split("/", 1)[0], []).append(primer)
    for n in notes:
        if n and n.strip():
            groups.setdefault("notes", []).append(n.strip())
    if not groups:
        return ""
    header = f"{MARK} session primer — know these traps up front; the guard blocks them at call time:"
    if shell in groups:
        banner = (f"shell detected: {shell} — the {shell}/ section below applies to EVERY "
                  f"Bash call in this session")
        order = [shell] + sorted(p for p in groups if p != shell)
    else:
        banner = f"shell detected: {shell} — no {shell}-specific rules; the general sections apply"
        order = sorted(groups)
    lines = [header, banner]
    for prefix in order:
        lines.append(f"{prefix}/")
        lines.extend(f"  - {p}" for p in groups[prefix])
    return "\n".join(lines)


def cmd_primer():
    try:
        shell = os.environ.get("WATCH_YOUR_STEP_SHELL") or os.path.basename(os.environ.get("SHELL", "sh"))
        text = build_primer(load_rules(), shell=shell, disabled=os.environ.get("WATCH_YOUR_STEP_DISABLE", ""),
                            notes=load_primer_notes())
        if text:
            sys.stdout.write(json.dumps({"hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": text,
            }}, ensure_ascii=False))
    except Exception as e:  # fail open: a primer must never stall a session start
        sys.stderr.write(f"{MARK}: primer skipped ({type(e).__name__}: {e})\n")
    return 0


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        (sys.stdout if argv else sys.stderr).write(DOC)
        return 0 if argv else 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "check" and not rest:
        return cmd_check()
    if cmd == "test":
        return cmd_test(rest)
    if cmd == "rules" and not rest:
        return cmd_rules()
    if cmd == "primer":
        if rest and rest[0] in ("-h", "--help"):
            sys.stdout.write(DOC)
            return 0
        if rest:
            sys.stderr.write(f"watch-your-step: unknown argument {rest[0]!r}\n")
            usage(sys.stderr)
            return 2
        return cmd_primer()
    if cmd == "git-hook":
        return cmd_git_hook(rest, sys.stdin.read(), os.getcwd())
    if cmd == "git-guard":
        return cmd_git_guard(rest)
    sys.stderr.write(f"watch-your-step: unknown argument {cmd!r}\n")
    usage(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
