# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Git fence: an agent's git or gh command passes only when the fence understands all of it.

Standard library only, so hooks can load it by path under a Python without pydantic; the
C2 rules come from the sibling ``security_patterns.py``, also loaded by path.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = ["git_denial"]


def _load_sibling(stem: str) -> Any:
    path = Path(__file__).resolve().with_name(f"{stem}.py")
    name = f"_git_fence_{stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # a dataclass resolves its module here while it is built
    spec.loader.exec_module(module)
    return module


_C2 = {
    r.rule_id[:4]: r
    for r in _load_sibling("security_patterns").DEFAULT_DENY_PATTERNS
    if r.rule_id[:3] == "C2."
}
_lexer = _load_sibling("git_fence_lex")
_Quoted, _commands = _lexer._Quoted, _lexer._commands

_Denial = tuple[str, str]

_MESSAGES = {
    "GF.0-unknown-global-option": "Unknown git global option before the verb - denied.",
    "GF.0-dynamic-verb": "A git or gh verb built at run time cannot be judged - denied.",
    "GF.1-config": "Git configuration, environment or identity changes are denied.",
    "GF.2-merge": "git merge is denied - merging is a human act.",
    "GF.3-pull": "git pull merges - denied. Use git fetch.",
    "GF.4-push-force": "Force pushes are denied, including --force-with-lease.",
    "GF.5-push-delete": "Deleting a remote branch or ref is denied.",
    "GF.7-gh-merge": "Merging through gh, or aliasing gh, is denied - merging is a human act.",
    "GF.8-not-allowed": "Not on the allow list: the fence allows only forms it understands.",
    "GF.9-unattributed-git": "A git or gh word the fence cannot attribute sits by a risky word.",
}

_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_DYNAMIC = re.compile(r"[$`{}]")
_SAFE_KEY = re.compile(
    r"color\..+|core\.pager|core\.quotepath|safe\.directory|advice\..+"
    r"|init\.defaultBranch|protocol\.file\.allow",
    re.IGNORECASE,
)

_GLOBAL_OPTS_WITH_VALUE = frozenset("-C -c --git-dir --work-tree --namespace --config-env".split())
_GLOBAL_OPTS_WITH_INLINE_VALUE = _GLOBAL_OPTS_WITH_VALUE | {"--exec-path", "--super-prefix"}
_GLOBAL_FLAGS = frozenset(
    "-p --paginate -P --no-pager --bare --no-replace-objects --literal-pathspecs "
    "--glob-pathspecs --noglob-pathspecs --icase-pathspecs --no-optional-locks --no-advice "
    "--version --help --html-path --man-path --info-path --exec-path".split()
)

# Words that run what follows, with the options that take a value.
_PREFIXES: dict[str, frozenset[str]] = {
    w: frozenset()
    for w in "command nohup time ! { } then else elif do if while until coproc".split()
} | {
    k: frozenset(v.split())
    for k, v in {
        "exec": "-a", "sudo": "-u -g -C", "xargs": "-I -n -P -L -d -a -E -s", "nice": "-n",
        "stdbuf": "-i -o -e", "ionice": "-c -n", "env": "-u -C -S --unset --chdir --split-string",
        "timeout": "-s -k --signal --kill-after",
    }.items()
}  # fmt: skip
_SPECIFIC_VERBS = {"merge": "GF.2-merge", "pull": "GF.3-pull", "send-pack": "GF.4-push-force"}
_ENV_DECLARERS = frozenset({"export", "declare", "typeset", "readonly", "local"})
_SHELLS = frozenset({"bash", "sh", "dash", "zsh", "ksh", "mksh", "ash"})
_SHELL_VALUE_OPTS = frozenset({"-o", "-O", "+o", "+O", "--rcfile", "--init-file"})
_TEXT_PRODUCERS = frozenset({"echo", "printf"})
_HERE_STRING = re.compile(r"(?:^|[\s;&|(])(?:\S*/)?(?:ba|z|da)?sh\b[^;&|\n]*<<<\s*(.*)", re.DOTALL)

_READ_VERBS = frozenset(
    "status diff log show rev-parse grep ls-files ls-tree cat-file check-ignore merge-base "
    "merge-tree rev-list for-each-ref ls-remote blame describe shortlog diff-tree name-rev "
    "count-objects write-tree fsck version help format-patch archive".split()
)
_OPEN_WRITE_VERBS = frozenset("add mv rm apply revert cherry-pick init reset".split())
# Verbs allowed whatever options follow; under xargs input may append options.
_ANY_OPTION_VERBS = (_READ_VERBS | _OPEN_WRITE_VERBS) - {"reset", "ls-remote"}
_CONFIG_READ = frozenset({"--get", "--get-all", "--get-regexp"})
_CONFIG_LIST = frozenset({"--list", "-l", "--show-origin", "--show-scope", "--name-only"})
_CONFIG_WRITE = frozenset(
    "--add --unset --unset-all --replace-all --edit -e --rename-section --remove-section".split()
)

_GH_READS = frozenset(
    "pr:view pr:list pr:diff pr:checks pr:status issue:view issue:list issue:status repo:view "
    "run:view run:list release:view release:list auth:status".split()
)
_GH_OPTS_WITH_VALUE = frozenset(
    "-R --repo -X --method -H --header -f --raw-field -F --field -q --jq -t --template "
    "--input --hostname".split()
)
_FORBIDDEN_WORDS = {
    "git": frozenset(
        "merge pull rebase push send-pack update-ref filter-branch filter-repo reset clean config "
        "--force --force-with-lease --mirror --no-verify --delete -D -f".split()
    ),
    "gh": frozenset("merge create comment edit delete close reopen review api alias".split()),
}
_STASH_SUBCOMMANDS = frozenset("push save list show apply pop create store".split())
_READ_OPTION_MARKS = ("upload-pack", "receive-pack", "exec")
_GH_API_WRITES = frozenset({"--field", "--raw-field", "--input"})
_GRAPHQL_MERGE = re.compile("mergePullRequest|mergeBranch")


def _deny(rule_id: str) -> _Denial:
    return rule_id, _MESSAGES[rule_id]


def _is_config_env_name(name: str) -> bool:
    return name.startswith(("GIT_CONFIG", "GIT_AUTHOR_", "GIT_COMMITTER_", "GIT_EXEC_PATH"))


def _skip_options(tokens: list[str], i: int) -> int:
    """Index of the last word a prefix at ``i`` takes; timeout also takes its duration."""
    word = _base(tokens[i])
    while i + 1 < len(tokens) and tokens[i + 1].startswith("-"):
        i += 1
        if tokens[i] in _PREFIXES[word]:
            i += 1
    return i + (word == "timeout" and i + 1 < len(tokens))


def _command_word(tokens: list[str]) -> tuple[int, list[str]]:
    """Index of the command word after prefixes, and the assignments skipped."""
    names: list[str] = []
    i = 0
    while i < len(tokens):
        word = tokens[i]
        if _ASSIGNMENT.match(word):
            names.append(word.split("=", 1)[0])
        elif _base(word) in _PREFIXES:
            i = _skip_options(tokens, i)
        else:
            break
        i += 1
    return i, names


def _opts(args: list[str]) -> list[str]:
    """The option words, up to a bare ``--``."""
    before = args[: args.index("--")] if "--" in args else args
    return [a for a in before if a.startswith("-") and len(a) > 1]


def _abbrev(arg: str, full: str, min_len: int) -> bool:
    name = arg.split("=", 1)[0]
    return len(name) >= min_len and full.startswith(name)


def _cluster(arg: str, letters: str, stop: str = "") -> bool:
    """Whether a short flag cluster holds one of ``letters`` before a value letter."""
    if arg[:2] == "--" or arg[:1] != "-":
        return False
    for letter in arg[1:]:
        if letter in letters + stop:
            return letter in letters
    return False


def _refused_option(args: list[str], longs: dict[str, int], letters: str, stop: str = "") -> bool:
    return any(
        _cluster(a, letters, stop) or any(_abbrev(a, full, n) for full, n in longs.items())
        for a in _opts(args)
    )


def _git_global(args: list[str], key: bool = True) -> tuple[str | None, list[str], _Denial | None]:
    """Split git's arguments into (verb, verb arguments, denial)."""
    i = 0
    while i < len(args):
        word = args[i]
        opt, has_eq, inline = word.partition("=")
        if word in _GLOBAL_OPTS_WITH_VALUE:
            if i + 1 >= len(args):
                return None, [], None
            value = args[i + 1]
            i += 2
        elif has_eq and opt in _GLOBAL_OPTS_WITH_INLINE_VALUE:
            value = inline
            i += 1
        elif word in _GLOBAL_FLAGS:
            i += 1
            continue
        elif word.startswith("-"):
            return None, [], _deny("GF.0-unknown-global-option")
        else:
            return word, args[i + 1 :], None
        if key and opt in ("-c", "--config-env") and not _SAFE_KEY.fullmatch(value.split("=")[0]):
            return None, [], _deny("GF.1-config")
    return None, [], None


def _push_denial(args: list[str]) -> _Denial:
    """Agents never push; the id says whether the form was a force or a delete."""
    opts = _opts(args)
    forces = ("--force", "--force-with-lease", "--force-if-includes", "--mirror")
    loud = [o for o in opts if not "--follow-tags".startswith(o.split("=")[0])]
    if (
        any(_cluster(o, "f", "o") for o in opts)
        or any(_abbrev(o, full, 4) for o in loud for full in forces)
        or any(a.startswith("+") for a in args)
    ):
        return _deny("GF.4-push-force")
    if any(
        _cluster(o, "d", "o") or _abbrev(o, "--delete", 5) or o == "--prune" for o in opts
    ) or any(a.startswith(":") for a in args):
        return _deny("GF.5-push-delete")
    return _deny("GF.8-not-allowed")


def _stash_sub(args: list[str]) -> str | None:
    """The first non-option argument before any ``--``, past the value of -m."""
    before = args[: args.index("--")] if "--" in args else args
    pairs = zip(["", *before], before, strict=False)
    return next((a for p, a in pairs if a[:1] != "-" and p not in ("-m", "--message")), None)


def _c2_denial(verb: str, args: list[str]) -> _Denial | None:
    """The catalogue's destructive-git ids, found wherever the option sits."""
    if verb == "restore":
        staged = {"--staged", "-S"} & set(args) and not {"--worktree", "-W"} & set(args)
        rule = None if staged else _C2["C2.6"]
    elif verb == "reset" and any(
        _abbrev(a, "--hard", 3) or _abbrev(a, "--merge", 4) for a in _opts(args)
    ):
        rule = _C2["C2.1"]
    elif verb == "stash" and _stash_sub(args) in ("drop", "clear"):
        rule = _C2["C2.7"]
    elif verb == "checkout" and "--" in args and "." in args[args.index("--") + 1 :][:1]:
        rule = _C2["C2.5"]
    else:
        canonical = " ".join(["git", verb, *args])
        rule = next((r for r in _C2.values() if r.pattern.match(canonical)), None)
    return None if rule is None else (rule.rule_id, rule.message)


_AUTHOR_LONGS = {"--author": 4, "--reuse-message": 5, "--reedit-message": 5}  # and -C, -c
_BRANCH_LONGS = {"--delete": 4, "--move": 4, "--copy": 4, "--force": 4, "--edit-description": 4}
_FORM_RULES: dict[str, Callable[[list[str]], bool]] = {
    **dict.fromkeys(
        _READ_VERBS,
        lambda a: not any(m in o.split("=")[0] for o in _opts(a) for m in _READ_OPTION_MARKS),
    ),
    **dict.fromkeys(_OPEN_WRITE_VERBS, lambda a: True),
    "commit": lambda a: (
        not any(_abbrev(o, "--no-verify", 6) or _cluster(o, "n", "mFCctSu") for o in _opts(a))
    ),
    "checkout": lambda a: not _refused_option(a, {"--force": 3}, "f", "bBt"),
    "switch": lambda a: not _refused_option(a, {"--force": 3, "--discard-changes": 4}, "f", "cC"),
    "branch": lambda a: not _refused_option(a, _BRANCH_LONGS, "dDmMcCf", "u"),
    "tag": lambda a: not _refused_option(a, {"--delete": 4, "--force": 4}, "df", "mFu"),
    "fetch": lambda a: (
        not any(_abbrev(o, "--upload-pack", 5) or _abbrev(o, "--prune-tags", 8) for o in _opts(a))
    ),
    "clone": lambda a: (
        not _refused_option(a, {"--config": 4, "--upload-pack": 5, "--template": 4}, "cu", "obj")
    ),
    "stash": lambda a: _stash_sub(a) in {None, *_STASH_SUBCOMMANDS},
    "worktree": lambda a: a[:1] in (["list"], ["add"]),
    "remote": lambda a: (
        ([x for x in a if x not in ("-v", "--verbose")] or ["show"])[0] in ("show", "get-url")
    ),
    "reflog": lambda a: not a or a[0].startswith("-") or a[0] in ("show", "list"),
    "symbolic-ref": lambda a: (
        not any(x in ("-d", "--delete", "-m") for x in a)
        and len([x for x in a if not x.startswith("-")]) <= 1
    ),
    "clean": lambda a: any(o == "--dry-run" or _cluster(o, "n") for o in _opts(a)),
}


def _config_denial(args: list[str]) -> _Denial | None:
    """A config read passes; every write, global included, is refused."""
    values = [a for a in args if not a.startswith("-")]
    reads = _CONFIG_READ.intersection(args)
    listing = _CONFIG_LIST.intersection(args)
    readable = (reads or listing) and not _CONFIG_WRITE.intersection(args)
    return None if readable and len(values) <= (2 if reads else 1) else _deny("GF.1-config")


def _git_denial(args: list[str]) -> _Denial | None:
    verb, rest, denial = _git_global(args)
    if denial is not None or verb is None:
        return denial
    if _DYNAMIC.search(verb):
        return _deny("GF.0-dynamic-verb")
    if verb in _SPECIFIC_VERBS:
        return _deny(_SPECIFIC_VERBS[verb])
    if verb == "push":
        return _push_denial(rest)
    return _verb_denial(verb, rest)


def _verb_denial(verb: str, rest: list[str]) -> _Denial | None:
    c2 = _c2_denial(verb, rest)
    if c2 is not None or verb == "restore":
        return c2
    if verb == "config":
        return _config_denial(rest)
    if verb == "commit" and _refused_option(rest, _AUTHOR_LONGS, "Cc", "mF"):
        return _deny("GF.1-config")
    form = _FORM_RULES.get(verb)
    return None if form is not None and form(rest) else _deny("GF.8-not-allowed")


def _gh_word(args: list[str], start: int) -> tuple[str | None, int, bool]:
    """The next positional from ``start``, skipping -R; True if an unknown flag came first."""
    i = start
    while i < len(args):
        if args[i] in ("-R", "--repo"):
            i += 2
        elif args[i].startswith("--repo="):
            i += 1
        elif args[i].startswith("-"):
            return None, i, True
        else:
            return args[i], i + 1, False
    return None, i, False


def _gh_api_denial(args: list[str]) -> _Denial | None:
    prior = ["", *args]
    pairs = zip(prior, args, strict=False)
    positionals = [a for p, a in pairs if a[:1] != "-" and p not in _GH_OPTS_WITH_VALUE]
    graphql_merge = positionals[:1] == ["graphql"] and _GRAPHQL_MERGE.search(" ".join(args))
    if graphql_merge or any(p.split("?")[0].endswith(("/merge", "/merges")) for p in positionals):
        return _deny("GF.7-gh-merge")
    for i, arg in enumerate(args):
        name = arg.split("=", 1)[0]
        method = "GET"
        if name in ("-X", "--method"):
            method = arg.partition("=")[2] or (args[i + 1 : i + 2] or [""])[0]
        elif arg.startswith("-X"):
            method = arg[2:]
        if method.upper() != "GET" or name in _GH_API_WRITES or arg[:2] in ("-f", "-F"):
            return _deny("GF.8-not-allowed")
    return None


def _gh_denial(args: list[str]) -> _Denial | None:
    group, nxt, unknown = _gh_word(args, 0)
    if unknown:
        return _deny("GF.8-not-allowed")
    if group is not None and _DYNAMIC.search(group):
        return _deny("GF.0-dynamic-verb")
    if group == "search":
        return None
    if group == "api":
        return _gh_api_denial(args[nxt:])
    action, _, unknown = _gh_word(args, nxt)
    if unknown:
        return _deny("GF.8-not-allowed")
    if action is not None and _DYNAMIC.search(action):
        return _deny("GF.0-dynamic-verb")
    if (group, action) == ("pr", "merge") or (group == "alias" and action in ("set", "import")):
        return _deny("GF.7-gh-merge")
    return None if f"{group}:{action}" in _GH_READS else _deny("GF.8-not-allowed")


def _names_a_verb(args: list[str], program: str) -> bool:
    split = next((j + 1 for j, a in enumerate(args) if "`" in a), len(args))
    i = split if program.count("`") % 2 else 0
    named = _FORM_RULES.keys() | _SPECIFIC_VERBS.keys() | {"push", "rebase", "config"}
    return _git_global(args[i:], key=False)[0] in named


def _base(word: str) -> str:
    return word.rsplit("/", 1)[-1]


def _shell_c_text(args: list[str]) -> str | None:
    """The command string handed to a shell by ``-c``, in any flag cluster."""
    i = 0
    while i < len(args):
        arg = args[i]
        if _cluster(arg, "c"):
            rest = args[i + 1 + (args[i + 1 : i + 2] == ["--"]) :]
            return rest[0] if rest else None
        if arg[:1] not in ("-", "+"):
            return None
        i += 1 + (arg in _SHELL_VALUE_OPTS)
    return None


def _printed_text(tokens: list[str]) -> str | None:
    """The text an echo or printf command prints, else None."""
    p, _ = _command_word(tokens)
    if p >= len(tokens) or _base(tokens[p]) not in _TEXT_PRODUCERS:
        return None
    args = tokens[p + 1 :]
    first = next((j for j, a in enumerate(args) if a[:1] != "-"), len(args))
    return " ".join(args[first:]).replace("\\n", " ")


def _stdin_denial(before: list[list[str]], tokens: list[str]) -> _Denial | None:
    """A bare shell reads what an earlier command printed, past any filter or group."""
    start, _ = _command_word(tokens)
    if start >= len(tokens) or _base(tokens[start]) not in _SHELLS:
        return None
    if any(not a.startswith("-") for a in tokens[start + 1 :]):
        return None
    return next(filter(None, (git_denial(_printed_text(p) or "") for p in before)), None)


def _here_string_denial(segment: str) -> _Denial | None:
    """The lexer drops a redirection with its target, so a here string is read from the text."""
    match = _HERE_STRING.search(segment)
    words = _commands(match.group(1)) if match else []
    return git_denial(words[0][0]) if words else None


def _find_denial(args: list[str], seen: list[str]) -> _Denial | None:
    for i, word in enumerate(args):
        if word in ("-exec", "-execdir", "-ok", "-okdir"):
            end = next((j for j in range(i + 1, len(args)) if args[j] in (";", "+")), len(args))
            if (denial := _command_denial(args[i + 1 : end], seen)) is not None:
                return denial
    return None


def _command_denial(tokens: list[str], seen: list[str]) -> _Denial | None:
    start, assigned = _command_word(tokens)
    if any(_is_config_env_name(name) for name in assigned):
        return _deny("GF.1-config")
    if start >= len(tokens):
        return None
    program = _base(tokens[start])
    args = tokens[start + 1 :]
    if program in ("git", "gh") and not isinstance(tokens[start], _Quoted):
        seen.append(program)
    if program == "find":
        return _find_denial(args, seen)
    return _program_denial(program, args, any(_base(t) == "xargs" for t in tokens[:start]))


def _program_denial(program: str, args: list[str], under_xargs: bool) -> _Denial | None:
    if _DYNAMIC.search(program) and _names_a_verb(args, program):
        return _deny("GF.0-dynamic-verb")
    if program in _ENV_DECLARERS:
        names = [a.split("=", 1)[0] for a in args if not a.startswith("-")]
        return _deny("GF.1-config") if any(_is_config_env_name(n) for n in names) else None
    text = " ".join(args) if program == "eval" else None
    if program in _SHELLS:
        text = _shell_c_text(args)
    if text is not None:
        return git_denial(text)
    judge = {"gh": _gh_denial, "git": _git_denial}.get(program)
    if judge is None:
        return None
    denial = judge(args)
    if denial is not None or not under_xargs:
        return denial
    # Under xargs input may supply the verb or append options at run time.
    word = (_git_global(args) if program == "git" else _gh_word(args, 0))[0]
    unjudged = word not in _ANY_OPTION_VERBS if program == "git" else word is None
    return _deny("GF.0-dynamic-verb") if unjudged else None


def git_denial(segment: str) -> _Denial | None:
    """Return ``(rule_id, message)`` for a refused git or gh segment, else None."""
    seen: list[str] = []
    words: list[str] = []
    before: list[list[str]] = []
    for tokens in _commands(segment):
        words += tokens
        denial = _command_denial(tokens, seen) or _stdin_denial(before, tokens)
        if denial is not None:
            return denial
        before.append(tokens)
    if (denial := _here_string_denial(segment)) is not None:
        return denial
    for name, forbidden in _FORBIDDEN_WORDS.items():
        own = [w for w in words if not isinstance(w, _Quoted) and w.rsplit("/", 1)[-1] == name]
        risky = any(w in forbidden or (name == "git" and w[:1] == "+") for w in words)
        if len(own) > seen.count(name) and risky:
            return _deny("GF.9-unattributed-git")
    return None
