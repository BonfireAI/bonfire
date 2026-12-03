# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Agent cards: one file per agent, the prompt generated from it.

A card is a YAML header between ``---`` lines, then the role text in Markdown. The
loader refuses a card that claims more than it proves: a ``wall`` rule must name the
mechanism and the test that shows the wall stops the act, and a ``words`` rule carries
neither. Every ``CardError`` names the file and quotes the key.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from bonfire.agent.tiers import GAMIFIED_TO_GENERIC

__all__ = [
    "Card",
    "CardError",
    "HandsOn",
    "Limits",
    "Rule",
    "Writes",
    "card_role",
    "load_card",
    "load_cards",
    "missing_sections",
    "render_prompt",
    "verdict_problem",
]

ROLES = ("scout", "knight", "warrior", "prover", "sage", "wizard", "bard", "foreman")
# Generic role name -> the card that serves it; the first card alias of a generic wins.
_CARD_BY_GENERIC: dict[str, str] = {}
for _card, _generic in GAMIFIED_TO_GENERIC.items():
    if _card in ROLES:
        _CARD_BY_GENERIC.setdefault(_generic.value, _card)
_MODELS = ("opus", "sonnet", "haiku")
_BY = ("tools", "path_fence", "hook", "runner", "launcher", "sandbox")
_TOP_KEYS = (
    "role version purpose model gets must never tools limits hands_on".split()
)  # every key is required
_ON = ("agent_tool", "engine")
_TEST = re.compile(r"tests/[^:\s]+\.py::\w+")
_FILE = re.compile(r"\A---\n(.*?)^---\n(.*)\Z", re.DOTALL | re.MULTILINE)


class CardError(ValueError):
    """A card that cannot be loaded; the message names the file and the key."""


@dataclass(frozen=True)
class Rule:
    text: str
    enforced: str
    by: str | None = None
    test: str | None = None
    on: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Limits:
    enforced: str
    tries: int | None
    turns: int | None
    bounces: int
    minutes: int | None = None


@dataclass(frozen=True)
class HandsOn:
    sections: tuple[str, ...]
    checked: bool
    verbatim: str | None = None


@dataclass(frozen=True)
class Writes:
    only: tuple[str, ...] = ()
    never: tuple[str, ...] = ()
    create_only: bool = False


@dataclass(frozen=True)
class Card:
    role: str
    version: int
    purpose: str
    model: str
    gets: tuple[str, ...]
    must: tuple[Rule, ...]
    never: tuple[Rule, ...]
    tools: tuple[str, ...] | str
    limits: Limits
    hands_on: HandsOn
    text: str
    writes: Writes = Writes()


def _fail(name: str, key: str, problem: str) -> CardError:
    return CardError(f"{name}: key {key!r} {problem}")


def _mapping(
    name: str, key: str, value: Any, required: tuple[str, ...], optional: tuple[str, ...] = ()
) -> dict:
    if not isinstance(value, dict):
        raise _fail(name, key, "must be a mapping")
    for missing in (k for k in required if k not in value):
        raise _fail(name, missing, f"is missing from {key!r}")
    for unknown in (k for k in value if k not in (*required, *optional)):
        raise _fail(name, str(unknown), f"is not a key of {key!r}")
    return value


def _strings(name: str, key: str, value: Any, *, nonempty: bool = False) -> tuple[str, ...]:
    ok = isinstance(value, list) and all(isinstance(v, str) and v for v in value)
    if not ok or (nonempty and not value):
        raise _fail(name, key, "must be a" + (" non-empty" if nonempty else "") + " list of text")
    return tuple(value)


def _whole(name: str, key: str, value: Any, least: int = 1) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < least:
        raise _fail(name, key, f"must be an integer of at least {least}")
    return value


def _check_words_rule(name: str, raw: dict) -> None:
    for extra in ("by", "test", "on"):
        if extra in raw:
            raise _fail(name, extra, "must not be carried by a words rule")


def _check_wall_rule(name: str, raw: dict) -> None:
    if raw.get("by") not in _BY:
        raise _fail(name, "by", f"must be one of {', '.join(_BY)} on a wall rule")
    test = raw.get("test")
    if not isinstance(test, str) or not _TEST.fullmatch(test):
        raise _fail(name, "test", "must be tests/<path>.py::<name>")
    on = raw.get("on")
    if not isinstance(on, list) or not on or any(o not in _ON for o in on):
        raise _fail(name, "on", f"must be a non-empty list from {', '.join(_ON)}")


def _rule(name: str, key: str, value: Any) -> Rule:
    if isinstance(value, dict) and True in value:  # YAML 1.1 reads a bare ``on`` as true
        value = {("on" if k is True else k): v for k, v in value.items()}
    raw = _mapping(name, key, value, ("text", "enforced"), ("by", "test", "on"))
    if not isinstance(raw["text"], str) or not raw["text"]:
        raise _fail(name, "text", "must be text")
    if raw["enforced"] == "words":
        _check_words_rule(name, raw)
    elif raw["enforced"] == "wall":
        _check_wall_rule(name, raw)
    else:
        raise _fail(name, "enforced", "must be 'wall' or 'words'")
    on = tuple(raw["on"]) if "on" in raw else None
    return Rule(raw["text"], raw["enforced"], raw.get("by"), raw.get("test"), on)


def _rules(name: str, key: str, value: Any) -> tuple[Rule, ...]:
    if not isinstance(value, list):
        raise _fail(name, key, "must be a list of rules")
    return tuple(_rule(name, key, item) for item in value)


def _read_header(name: str, role: str, source: str) -> tuple[dict, str]:
    """The checked header mapping and the raw text after it."""
    found = _FILE.match(source)
    if found is None:
        raise CardError(f"{name}: no YAML header between '---' lines")
    try:
        header = yaml.safe_load(found.group(1))
    except yaml.YAMLError as exc:
        raise CardError(f"{name}: header is not valid YAML: {exc}") from exc
    if not isinstance(header, dict):
        raise CardError(f"{name}: header is not a mapping of keys")
    header = _mapping(name, "header", header, tuple(_TOP_KEYS), ("writes",))
    if header["role"] != role:
        raise _fail(name, "role", f"is {header['role']!r}, must equal the file name {role!r}")
    if header["model"] not in _MODELS:
        raise _fail(name, "model", f"must be one of {', '.join(_MODELS)}")
    _whole(name, "version", header["version"])
    if not isinstance(header["purpose"], str) or not header["purpose"]:
        raise _fail(name, "purpose", "must be text")
    return header, found.group(2)


def _limits_block(name: str, header: dict) -> dict:
    limits = _mapping(
        name, "limits", header["limits"], ("enforced", "tries", "turns", "bounces"), ("minutes",)
    )
    if limits["enforced"] not in ("wall", "words"):
        raise _fail(name, "enforced", "of limits must be 'wall' or 'words'")
    return limits


def _hands_on_block(name: str, header: dict) -> HandsOn:
    hands = _mapping(name, "hands_on", header["hands_on"], ("sections", "checked"), ("verbatim",))
    if not isinstance(hands["checked"], bool):
        raise _fail(name, "checked", "must be true or false")
    sections = _strings(name, "sections", hands["sections"], nonempty=True)
    verbatim = hands.get("verbatim")
    if "verbatim" in hands and verbatim not in sections:
        raise _fail(name, "verbatim", "must be a string naming one of the sections")
    return HandsOn(sections, hands["checked"], verbatim)


def _writes_block(name: str, header: dict) -> dict:
    writes = _mapping(
        name, "writes", header.get("writes", {}), (), ("only", "never", "create_only")
    )
    if not isinstance(writes.get("create_only", False), bool):
        raise _fail(name, "create_only", "must be true or false")
    return writes


def _parse(name: str, role: str, source: str) -> Card:
    header, body = _read_header(name, role, source)
    tools = header["tools"]
    if tools != "session":
        tools = _strings(name, "tools", tools)
    limits = _limits_block(name, header)
    minutes = limits.get("minutes")
    hands_on = _hands_on_block(name, header)
    writes = _writes_block(name, header)
    text = body.strip()
    if not text:
        raise CardError(f"{name}: no role text after the header")
    return Card(
        role=role,
        version=header["version"],
        purpose=header["purpose"],
        model=header["model"],
        gets=_strings(name, "gets", header["gets"]),
        must=_rules(name, "must", header["must"]),
        never=_rules(name, "never", header["never"]),
        tools=tools,
        limits=Limits(
            enforced=limits["enforced"],
            tries=None if limits["tries"] is None else _whole(name, "tries", limits["tries"]),
            turns=None if limits["turns"] is None else _whole(name, "turns", limits["turns"]),
            bounces=_whole(name, "bounces", limits["bounces"], least=0),
            minutes=None if minutes is None else _whole(name, "minutes", minutes),
        ),
        hands_on=hands_on,
        text=text,
        writes=Writes(
            only=_strings(name, "only", writes["only"]) if "only" in writes else (),
            never=_strings(name, "never", writes["never"]) if "never" in writes else (),
            create_only=writes.get("create_only", False),
        ),
    )


def card_role(role: str) -> str | None:
    """The card a stage role reads from (case, spaces and generic names normalized)."""
    normalized = role.strip().lower() if isinstance(role, str) else ""
    return normalized if normalized in ROLES else _CARD_BY_GENERIC.get(normalized)


def load_card(role: str, folder: Path | None = None) -> Card:
    """Load ``<role>.md`` from the package, or from ``folder`` when given."""
    name = f"{role}.md"
    where = resources.files(__package__).joinpath(name) if folder is None else Path(folder) / name
    try:
        source = where.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:  # UnicodeDecodeError is a ValueError
        raise CardError(f"{name}: cannot be read: {exc}") from exc
    return _parse(name, role, source)


def _section_pattern(name: str) -> re.Pattern[str]:
    words = r"[_\- ]".join(re.escape(w) for w in re.split(r"[_\- ]", name.strip()) if w)
    wrap = r"(?:\*\*|`)"
    bullet = r"(?:(?:[-*+]|\d+[.)])[ \t]+)?"
    # A heading may go on after the name; a bold name or a label must fill the line or
    # carry a colon, so a word inside a sentence never counts.
    heading = rf"[ \t]*#{{1,6}}[ \t]+{bullet}{wrap}?{words}(?!\w).*"
    alone = rf"[ \t]*{bullet}{wrap}{words}{wrap}[ \t]*"
    label = rf"[ \t]*{bullet}{wrap}?{words}[ \t]*(?:{wrap}[ \t]*)?:.*"
    return re.compile(rf"^(?:{heading}|{alone}|{label})$", re.IGNORECASE | re.MULTILINE)


_VERDICT_HEADING = re.compile(r"^[ \t]*##[ \t].*\bverdict\b.*$", re.IGNORECASE | re.MULTILINE)
_VERDICT_WORDS = re.compile(r"\b(PASS|FAIL|BLOCKING)\b")


_LEAD = r"[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+)?"
_VERDICT_WORD = re.compile(r"\bverdict\b", re.IGNORECASE)
_BOLD_SPAN = re.compile(rf"^{_LEAD}\*\*(.*?)\*\*", re.MULTILINE)
_LABEL = re.compile(rf"^{_LEAD}([^:\n]*):", re.MULTILINE)


def _verdict_candidates(report: str) -> set[int]:
    """Line indexes of the lines that may carry the verdict."""
    starts = {m.start() for m in _VERDICT_HEADING.finditer(report)}
    starts |= {m.start() for m in _section_pattern("verdict").finditer(report)}
    starts |= {m.start() for m in _BOLD_SPAN.finditer(report) if _VERDICT_WORD.search(m[1])}
    starts |= {
        m.start()
        for m in _LABEL.finditer(report)
        if _VERDICT_WORD.search(m[1]) and len(m[1].split()) <= 4
    }
    return {report.count("\n", 0, start) for start in starts}


def verdict_problem(report: str) -> str | None:
    """None when the verdict section counts, else ``"ambiguous"`` or ``"missing"``.

    A candidate line and the first non empty line after it are read together; the same
    word twice is one verdict, two different words are none. One counting candidate
    settles it; otherwise any candidate naming two or more words makes it ambiguous.
    """
    lines = report.replace("\r", "").split("\n")
    ambiguous = False
    for index in _verdict_candidates(report):
        after = next((x for x in lines[index + 1 :] if x.strip()), "")
        found = len(set(_VERDICT_WORDS.findall(f"{lines[index]}\n{after}")))
        if found == 1:
            return None
        ambiguous = ambiguous or found >= 2
    return "ambiguous" if ambiguous else "missing"


def missing_sections(report: str, sections: Sequence[str]) -> list[str]:
    """The ``sections`` a report does not name as a heading or label, in card order."""
    return [
        s
        for s in sections
        if not (
            verdict_problem(report) is None
            if re.sub(r"[_\- ]", "", s).lower() == "verdict"
            else _section_pattern(s).search(report)
        )
    ]


def load_cards(folder: Path | None = None) -> dict[str, Card]:
    return {role: load_card(role, folder) for role in ROLES}


def _lines(rules: tuple[Rule, ...]) -> list[str]:
    return [
        f"- {r.text} ({'wall: ' + str(r.by) if r.enforced == 'wall' else 'words'})" for r in rules
    ]


_ENGINE = "Bonfire's engine enforces it; nothing on the Agent tool path yet"


def _limit(key: str, value: int | None, enforced: str, why: str) -> str:
    """One limit line, tagged; the reason is given only for a set limit that words hold."""
    reason = f": {why}" if why and value is not None and enforced == "words" else ""
    return f"- {key}: {'not set' if value is None else value} ({enforced}{reason})"


def render_prompt(card: Card) -> str:
    """The prompt text that follows the shared rules: six parts, then the role text."""
    tools = "everything the session holds" if card.tools == "session" else ", ".join(card.tools)
    limits = card.limits
    hand = "no runner checks this form yet" if not card.hands_on.checked else "a runner checks it"
    parts = [
        ("What you get", [f"- {line}" for line in card.gets]),
        ("What you must do", _lines(card.must)),
        ("What you must never do", _lines(card.never)),
        ("Your tools", [tools]),
        (
            "Your limits",
            [
                _limit("tries", limits.tries, limits.enforced, _ENGINE),
                _limit("turns", limits.turns, limits.enforced, _ENGINE),
                _limit("minutes", limits.minutes, limits.enforced, ""),
            ],
        ),
        ("What you hand on", ["Sections: " + ", ".join(card.hands_on.sections) + f" ({hand})."]),
    ]
    blocks = [f"## {title}\n\n" + "\n".join(lines) for title, lines in parts]
    return "\n\n".join([*blocks, card.text]) + "\n"
