# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Shell lexer for the git fence: cuts a command string into commands of words.

Standard library only, so the fence can load it by path beside ``git_fence.py``.
"""

from __future__ import annotations

__all__ = ["_Quoted", "_commands", "_lex"]


class _Quoted(str):
    """A word that was quoted or escaped, so never a git word."""


# Scanners take the index of the opening character and the word so far, and return the word
# with the quoted text added and the next index; an open quote raises ValueError. A backslash
# before a newline adds nothing; inside double quotes it escapes only a quote or a backslash.
def _escape(text: str, i: int, cur: list[str] | None) -> tuple[list[str] | None, int]:
    nxt = text[i + 1 : i + 2]
    return (cur or []) + [nxt] if nxt not in ("", "\n") else cur, i + 2


def _single(text: str, i: int, cur: list[str] | None) -> tuple[list[str] | None, int]:
    j = text.find("'", i + 1)
    if j < 0:
        raise ValueError("unbalanced quote")
    return (cur or []) + [text[i + 1 : j]], j + 1


def _double(text: str, i: int, cur: list[str] | None) -> tuple[list[str] | None, int]:
    buf, j = [], i + 1
    while j < len(text) and text[j] != '"':
        j += text[j] == "\\" and text[j + 1 : j + 2] in ('"', "\\")
        buf.append(text[j])
        j += 1
    if j >= len(text):
        raise ValueError("unbalanced quote")
    return (cur or []) + ["".join(buf)], j + 1


def _redirect_end(text: str, i: int) -> int:
    i += text[i] == "&"
    while i < len(text) and text[i] in "<>":
        i += 1
    return i + (text[i : i + 1] in ("&", "|") and text[i - 1] in "<>")


_QUOTE_SCANNERS = {"\\": _escape, "'": _single, '"': _double}


def _lex(text: str) -> list[tuple[str, str]]:
    """Tokens ``(kind, text)``: word, qword (quoted), sep, redir. ``#`` is plain text."""
    out: list[tuple[str, str]] = []
    cur: list[str] | None = None
    quoted, i = False, 0

    def flush() -> None:
        nonlocal cur, quoted
        if cur is not None:
            out.append(("qword" if quoted else "word", "".join(cur)))
            cur, quoted = None, False

    while i < len(text):
        c = text[i]
        if c in _QUOTE_SCANNERS:
            quoted = True
            cur, i = _QUOTE_SCANNERS[c](text, i, cur)
        elif c in "<>" or (c == "&" and text[i + 1 : i + 2] == ">"):
            if cur is not None and "".join(cur).isdigit():
                cur = None
            flush()
            i = _redirect_end(text, i)
            out.append(("redir", ""))
        elif c in " \t\r;&|()\n":
            flush()
            out += [("sep", "")] * (c not in " \t\r")
            i += 1
        else:
            cur = (cur or []) + [c]
            i += 1
    flush()
    return out


def _commands(segment: str) -> list[list[str]]:
    """Cut at every separator and drop each redirection with its target."""
    try:
        tokens = _lex(segment)
    except ValueError:
        tokens = _lex(segment.replace("'", "").replace('"', ""))
    commands: list[list[str]] = [[]]
    skip_target = False
    for kind, text in tokens:
        if kind == "redir":
            skip_target = True
        elif kind == "sep":
            skip_target = False
            commands.append([])
        elif skip_target:
            skip_target = False
        else:
            commands[-1].append(_Quoted(text) if kind == "qword" else text)
    return [c for c in commands if c]
