#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Known security holes in pinned dependencies and pinned GitHub Actions.

Reads ``uv pip compile`` output (asks osv.dev) and, with ``--workflows``, the
``uses:`` lines of the workflows (asks each action's repository, because
osv.dev does not list every action advisory). Exit 0: clean. Exit 1: holes
found. Exit 2: could not check, with a stable code. Needs ``packaging``."""

from __future__ import annotations

import argparse
import http.client
import json
import operator
import os
import re
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from packaging.version import InvalidVersion, Version

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    Fetch = Callable[[str, dict | None], object]

_OSV_URL = "https://api.osv.dev/v1/querybatch"
_GITHUB_HOST = "api.github.com"
_TIMEOUT_SECONDS = 30
_PAGE_SIZE = 100
_PIN_RE = re.compile(r"^([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?==([^\s;#\\]+)", re.MULTILINE)
_USES_RE = re.compile(
    r"""^\s*(?:-\s+)?uses:\s*["']?(?!\./)([\w.-]+/[\w.-]+)[^@\s"'#]*@[^\s"'#]+["']?"""
    r"""(?:[ \t]+\#[ \t]*v(\d+\.\d+\.\d+)(?!\S))?""",
    re.MULTILINE,
)
_CLAUSE_RE = re.compile(r"\s*(<=|>=|<|>|=)\s*v?([^\s<>=]+)\s*")
_OPERATORS = {
    "<": operator.lt,
    "<=": operator.le,
    "=": operator.eq,
    ">=": operator.ge,
    ">": operator.gt,
}


@dataclass(frozen=True)
class Hole:
    """One known advisory that applies to one pinned version."""

    where: str
    name: str
    version: str
    advisory: str


class HoleCheckError(Exception):
    """The check could not be done. Never to be read as clean."""

    def __init__(self, code: str, message: str, remedy: str) -> None:
        super().__init__(f"{code}: {message}\n  what to do: {remedy}")
        self.code = code


def _lookup_failed(message: str) -> HoleCheckError:
    return HoleCheckError("LOOKUP_FAILED", message, "re-run later; if it repeats, read the URL")


def _unjudgeable(message: str, remedy: str) -> HoleCheckError:
    return HoleCheckError("UNJUDGEABLE_PIN", message, remedy)


def fetch(url: str, body: dict | None) -> object:
    """GET ``url``, or POST ``body`` to it, and return the decoded JSON."""
    data = None if body is None else json.dumps(body).encode()
    headers = {"Accept": "application/json", "User-Agent": "check-known-holes"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    # Both hosts are https constants of this file, never user input.
    request = urllib.request.Request(url, data=data, headers=headers)  # noqa: S310
    token = os.environ.get("GITHUB_TOKEN")
    if token and urllib.parse.urlsplit(url).netloc == _GITHUB_HOST:
        # Unredirected: a redirect must not carry the token to another host.
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:  # noqa: S310
            return json.load(response)
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise _lookup_failed(f"{url}: {error}") from error


def read_pins(text: str) -> list[tuple[str, str]]:
    """Every ``name==version`` line of ``uv pip compile`` output."""
    return _PIN_RE.findall(text)


def _lower(first: str | None, second: str | None) -> str | None:
    """The version to judge when an action is pinned twice; unknown wins."""
    if first is None or second is None:
        return None
    return min(first, second, key=Version)


def read_action_pins(workflow_dir: Path) -> dict[str, str | None]:
    """``owner/repo`` to the version in its ``# vX.Y.Z`` comment, or None."""
    pins: dict[str, str | None] = {}
    for path in sorted([*workflow_dir.glob("*.yml"), *workflow_dir.glob("*.yaml")]):
        for name, version in _USES_RE.findall(path.read_text(encoding="utf-8")):
            found = version or None
            pins[name] = _lower(pins[name], found) if name in pins else found
    return pins


def _osv_ids(result: object) -> list[str]:
    """Advisory ids of one osv.dev batch result."""
    if not isinstance(result, dict) or "next_page_token" in result:
        raise _lookup_failed(f"{_OSV_URL}: unreadable or paged result {result!r}")
    try:
        return [vuln["id"] for vuln in result.get("vulns", [])]
    except (KeyError, TypeError) as error:
        raise _lookup_failed(f"{_OSV_URL}: result without advisory ids {result!r}") from error


def package_holes(where: str, pins: list[tuple[str, str]], fetch: Fetch) -> list[Hole]:
    """Ask osv.dev about every PyPI pin in one request."""
    queries = [
        {"package": {"name": name, "ecosystem": "PyPI"}, "version": version}
        for name, version in pins
    ]
    answer = fetch(_OSV_URL, {"queries": queries})
    results = answer.get("results") if isinstance(answer, dict) else None
    if not isinstance(results, list) or len(results) != len(pins):
        raise _lookup_failed(f"{_OSV_URL}: asked {len(pins)} questions, got {answer!r}")
    return [
        Hole(where, name, version, f"https://osv.dev/vulnerability/{advisory}")
        for (name, version), result in zip(pins, results, strict=True)
        for advisory in _osv_ids(result)
    ]


def _in_range(version: str, version_range: object) -> bool:
    """Whether ``version`` satisfies every clause of a range like ``>= 4.0.0, < 4.1.3``."""
    clauses = [_CLAUSE_RE.fullmatch(part) for part in str(version_range).split(",")]
    try:
        if not all(clauses):
            raise InvalidVersion(f"not a comparison: {version_range!r}")
        pinned = Version(version)
        return all([_OPERATORS[c[1]](pinned, Version(c[2])) for c in clauses])
    except InvalidVersion as error:
        raise _unjudgeable(
            f"cannot judge {version} against range {version_range!r}",
            "read the advisory by hand and teach this script the range form",
        ) from error


def _advisories(name: str, fetch: Fetch) -> list[tuple[str, list[object]]]:
    """``(link, vulnerable ranges)`` for each advisory the repository published."""
    url = f"https://{_GITHUB_HOST}/repos/{name}/security-advisories"
    url += f"?state=published&per_page={_PAGE_SIZE}"
    answer = fetch(url, None)
    if not isinstance(answer, list) or len(answer) >= _PAGE_SIZE:
        raise _lookup_failed(f"{url}: not a list, or a full page that may hide more")
    try:
        return [
            (a["html_url"], [v["vulnerable_version_range"] for v in a["vulnerabilities"]])
            for a in answer
        ]
    except (KeyError, TypeError) as error:
        raise _lookup_failed(f"{url}: unreadable advisory ({error!r})") from error


def action_holes(pins: dict[str, str | None], fetch: Fetch) -> list[Hole]:
    """Ask each action's repository for advisories that cover the pinned version."""
    holes: list[Hole] = []
    for name, pinned in pins.items():
        advisories = _advisories(name, fetch)
        if advisories and pinned is None:
            raise _unjudgeable(
                f"{name} has published advisories and a `uses:` line without a version",
                "add `# vX.Y.Z` after the pinned SHA on every `uses:` line of this action",
            )
        for link, ranges in advisories:
            # An advisory that names no range cannot be judged either.
            if any([_in_range(pinned, r) for r in ranges or [None]]):
                holes.append(Hole("workflows", name, pinned, link))
    return holes


def _nothing(message: str) -> HoleCheckError:
    return HoleCheckError("NOTHING_TO_CHECK", message, "check the path and how it was produced")


def _all_holes(
    requirements: list[Path], workflows: Path | None, fetch: Fetch
) -> Iterator[list[Hole]]:
    """The holes of each source in turn, so earlier finds are printed before a failure."""
    for path in requirements:
        try:
            pins = read_pins(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as error:
            raise _nothing(f"cannot read {path}: {error}") from error
        if not pins:
            raise _nothing(f"no `name==version` lines in {path}")
        yield package_holes(str(path), pins, fetch)
    if workflows is None:
        return
    actions = read_action_pins(workflows)
    if not actions:
        raise _nothing(f"no `uses:` lines in {workflows}")
    yield action_holes(actions, fetch)


def main(argv: list[str] | None = None, fetch: Fetch = fetch) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requirements", nargs="+", type=Path, help="uv pip compile output")
    parser.add_argument("--workflows", type=Path, help="directory of workflow files")
    args = parser.parse_args(argv)

    count = 0
    try:
        for holes in _all_holes(args.requirements, args.workflows, fetch):
            for hole in holes:
                print(f"{hole.where}: {hole.name} {hole.version} {hole.advisory}")
            count += len(holes)
    except HoleCheckError as error:
        print(error, file=sys.stderr)
        return 2
    print(f"known holes found: {count}")
    return 1 if count else 0


if __name__ == "__main__":
    sys.exit(main())
