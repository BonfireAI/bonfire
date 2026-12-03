# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""ClaudeSDKBackend — wraps ``claude_agent_sdk.query()`` for agent execution.

Implements the ``AgentBackend`` protocol defined in ``bonfire.protocols``.
The backend NEVER raises — all exceptions become FAILED envelopes with
structured ``ErrorDetail``.

Two-method pattern: ``execute()`` wraps ``_do_execute()``, outer catches
everything.
"""

from __future__ import annotations

import logging
import os
import tomllib
import traceback as tb_module
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from bonfire.dispatch.artifacts import artifacts_from_tool_uses
from bonfire.dispatch.axioms import (
    DISPATCHABLE_ROLES,
    compose_system_prompt,
)
from bonfire.dispatch.dispatch_rules import (
    apply_dispatch_rules,
    load_dispatch_rules,
)
from bonfire.dispatch.rules_pin import RulesPin, pin_rules, verify_pin
from bonfire.dispatch.security_hooks import _build_security_hooks_dict
from bonfire.models.envelope import Envelope, ErrorDetail

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Sequence

    from bonfire.events.bus import EventBus
    from bonfire.protocols import DispatchOptions

# Deferred SDK import so tests work without SDK installed.
# Tests patch "bonfire.dispatch.sdk_backend.query".
try:
    from claude_agent_sdk import ClaudeAgentOptions, query  # type: ignore[import-untyped]
    from claude_agent_sdk.types import (  # type: ignore[import-untyped]
        AssistantMessage,
        HookMatcher,
        RateLimitEvent,
        ResultMessage,
    )
except ImportError:
    query = None  # type: ignore[assignment]
    ClaudeAgentOptions = None  # type: ignore[assignment,misc]
    AssistantMessage = None  # type: ignore[assignment]
    ResultMessage = None  # type: ignore[assignment]
    RateLimitEvent = None  # type: ignore[assignment]
    HookMatcher = None  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)
# The rules seam reports on the logger of the module that owns it, so the
# backend's own warnings stay countable by the release's rate-limit tests.
_rules_logger = logging.getLogger("bonfire.dispatch.dispatch_rules")

# A logged-in CLI attaches the user's claude.ai account connectors; no grant declares them.
_AGENT_ENV: dict[str, str] = {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}

# Stable code logged when a rate-limit event arrives without its rate-limit info.
RATE_LIMIT_EVENT_MALFORMED: str = "rate_limit_event_malformed"


# Mirrors the private engine's rate-limit reader; this copy only logs.
def _rate_limit_status(msg: Any) -> str:
    """Return the event's status, logging once when the rate-limit info is missing."""
    info = getattr(msg, "rate_limit_info", None)
    if info is None:
        logger.warning("Rate limit event malformed: %s", RATE_LIMIT_EVENT_MALFORMED)
        return ""
    return getattr(info, "status", "")


# ---------------------------------------------------------------------------
# Traceback redaction
#
# Python tracebacks include local-frame ``repr`` data — for the SDK
# backend that means the envelope's ``task`` (the user prompt, often
# containing secrets) and the ``ClaudeAgentOptions`` (env-derived
# values). Persisting the full traceback to JSONL leaks those into
# on-disk logs. The default redaction emits a short single-frame
# summary; setting ``BONFIRE_DEBUG_TRACEBACKS=1`` restores the full
# multi-frame traceback for local debugging.
# ---------------------------------------------------------------------------

_TRACEBACK_DEBUG_ENV = "BONFIRE_DEBUG_TRACEBACKS"


def _summarise_traceback(exc: BaseException) -> str | None:
    """Return a single-line summary of *exc*'s deepest frame, or ``None``."""
    tb = exc.__traceback__
    if tb is None:
        return None
    while tb.tb_next is not None:
        tb = tb.tb_next
    frame = tb.tb_frame
    return f"{frame.f_code.co_filename}:{tb.tb_lineno}: {type(exc).__name__}: {exc}"


def _format_error_traceback(exc: BaseException) -> str | None:
    """Format *exc*'s traceback per the redaction policy.

    Returns the full ``traceback.format_exc()`` output if the
    ``BONFIRE_DEBUG_TRACEBACKS=1`` env var is set; otherwise returns a
    short single-frame summary (or ``None`` if no traceback exists).
    """
    if os.environ.get(_TRACEBACK_DEBUG_ENV) == "1":
        return tb_module.format_exc()
    return _summarise_traceback(exc)


def _bonfire_toml_opts_in(cwd_path: Path) -> bool:
    """Return ``True`` iff ``cwd_path/bonfire.toml`` carries the old opt-in key.

    Read only to report an ignored key: the literal boolean ``true`` at
    ``[bonfire].trust_project_settings`` is detected so it can be logged.

    Strict-bool: string ``"true"`` / int ``1`` are NOT honored. Malformed
    TOML and missing-table cases return ``False`` (fail-safe deny).
    """
    toml_path = cwd_path / "bonfire.toml"
    if not toml_path.is_file():
        return False
    try:
        with toml_path.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return False
    section = data.get("bonfire")
    if not isinstance(section, dict):
        return False
    value = section.get("trust_project_settings")
    # Strict-bool check: ``isinstance(True, int)`` is True in Python, so we
    # must filter on ``type is bool`` to keep ``1`` from passing as truthy.
    return type(value) is bool and value is True


TRUST_ROOT_NOT_ABSOLUTE = "trust_root_not_absolute"
TRUST_TOML_IGNORED = "trust_toml_ignored"


def _trust_roots() -> list[Path]:
    """Resolve the operator's ``BONFIRE_TRUST_ROOTS`` (absolute entries only)."""
    roots: list[Path] = []
    for part in os.environ.get("BONFIRE_TRUST_ROOTS", "").split(os.pathsep):
        if not part:
            continue
        if not os.path.isabs(part):
            logger.warning("%s: ignoring non-absolute trust root %r", TRUST_ROOT_NOT_ABSOLUTE, part)
            continue
        roots.append(Path(part).resolve())
    return roots


def _resolve_setting_sources(cwd: str | None) -> list[str]:
    """Return ``['project']`` iff the operator trusts the directory, else ``[]``.

    Only the operator decides: ``BONFIRE_TRUST_PROJECT_SETTINGS=1`` trusts every
    directory; otherwise the resolved cwd (the process cwd when empty) must sit
    inside a folder listed in ``BONFIRE_TRUST_ROOTS``. Unset roots trust nothing.
    A directory's own ``bonfire.toml`` is never a trust signal; a ``true`` there
    is logged as ``trust_toml_ignored``.
    """
    if os.environ.get("BONFIRE_TRUST_PROJECT_SETTINGS") == "1":
        return ["project"]
    resolved = Path(cwd or os.getcwd()).resolve()
    if any(resolved.is_relative_to(root) for root in _trust_roots()):
        return ["project"]
    if _bonfire_toml_opts_in(resolved):
        logger.warning(
            "%s: bonfire.toml in %s cannot grant trust; list the folder in BONFIRE_TRUST_ROOTS",
            TRUST_TOML_IGNORED,
            resolved,
        )
    return []


# Mirror: the private v1 lineage keeps this derivation at the same path; change both together.
def _builtin_tools(declared: Sequence[str]) -> list[str]:
    """Derive the PRESENCE-layer ``tools=`` list: base name before the first ``(``.

    Skips ``mcp__`` entries and empty bases, de-duplicates first-seen, returns a
    fresh list; whitespace and case are untouched. Why: a permission pattern in the
    presence list was seen, in a manual check against the bundled CLI, to drop the tool.
    """
    result: list[str] = []
    for entry in declared:
        if entry.startswith("mcp__"):
            continue
        base = entry.split("(", 1)[0]
        if base and base not in result:
            result.append(base)
    return result


def _map_thinking(depth: str) -> tuple[dict[str, Any], str]:
    """Map ``thinking_depth`` to SDK thinking config and effort level."""
    mapping: dict[str, tuple[dict[str, Any], str]] = {
        "minimal": ({"type": "disabled"}, "low"),
        "standard": ({"type": "adaptive"}, "medium"),
        "thorough": ({"type": "adaptive"}, "high"),
        "ultrathink": ({"type": "enabled", "budget_tokens": 10000}, "max"),
    }
    return mapping.get(depth, ({"type": "adaptive"}, "medium"))


@runtime_checkable
class _SupportsAclose(Protocol):
    async def aclose(self) -> object: ...


@asynccontextmanager
async def _closing_stream[T](stream: AsyncIterator[T]) -> AsyncIterator[AsyncIterator[T]]:
    try:
        yield stream
    finally:
        if isinstance(stream, _SupportsAclose):
            await stream.aclose()


#: Environment variable naming the dispatch rules file. A caller that wants a
#: bounded dispatch sets it; a caller that does not gets today's behaviour and a
#: warning. It is an env var rather than a DispatchOptions field because this is
#: a bootstrap: the boundary has to exist before the machinery that would carry
#: it through every call site can be trusted to do so.
DISPATCH_RULES_ENV = "BONFIRE_DISPATCH_RULES"


def _apply_rules_from_env(
    option_kwargs: dict[str, Any], pin: RulesPin | None = None
) -> dict[str, Any]:
    """Apply the canon rules named by :data:`DISPATCH_RULES_ENV`, if set.

    With a *pin*, the pinned rules are applied after the pin is verified; without
    one the file is read now.

    Raises:
        DispatchRulesError: If the variable names a file that is absent or
            unparseable, or the pin no longer matches. A named-but-broken rules
            file is a caller who intended a boundary and did not get one, and
            dispatching anyway would hide that. An UNSET variable with no pin is
            a different case and passes through.
    """
    path = os.environ.get(DISPATCH_RULES_ENV)
    if pin is not None:
        verify_pin(pin, path)
        rules = pin.rules
    elif not path:
        _rules_logger.warning(
            "%s is unset: this dispatch carries no canon rules, no sandbox and "
            "no disallowed tools. Set it to a DISPATCH-RULES.json to bound it.",
            DISPATCH_RULES_ENV,
        )
        return option_kwargs
    else:
        rules = load_dispatch_rules(path)
    merged = apply_dispatch_rules(option_kwargs, rules)
    _rules_logger.info(
        "dispatch rules applied from %s: %d disallowed tool rule(s), sandbox=%s",
        path,
        len(merged.get("disallowed_tools") or []),
        (merged.get("sandbox") or {}).get("enabled"),
    )
    return merged


def _system_prompt_for_role(role: str) -> tuple[str | None, dict[str, Any]]:
    """Compose the axioms plus identity block for *role*, or None.

    Returns ``(None, provenance)`` for an empty or unknown role rather than
    raising, because every existing caller of this backend passes no role and
    must keep working unchanged. A stage that gets no system prompt is the
    behaviour that shipped before the axioms, and it is logged rather than
    silent so the absence is visible in a run.
    """
    if not role or role not in DISPATCHABLE_ROLES:
        if role:
            logger.warning(
                "role %r is not dispatchable, so this stage runs with no axioms "
                "and no identity block",
                role,
            )
        return None, {"role": role, "role_block_found": False}
    prompt, provenance = compose_system_prompt(role)
    if not provenance["role_block_found"]:
        logger.warning(
            "role %r (%s) has no identity block; running on axioms alone",
            role,
            provenance["generic_role"],
        )
    logger.info(
        "system prompt composed for %r: %d chars, axioms %s",
        role,
        provenance["system_prompt_chars"],
        provenance["axioms_sha256"][:16],
    )
    return prompt, provenance


class ClaudeSDKBackend:
    """Backend that dispatches work through the Claude Agent SDK.

    Implements the ``AgentBackend`` protocol (``bonfire.protocols``).
    All SDK-specific logic is contained here.
    """

    def __init__(
        self,
        *,
        compiler: Any | None = None,
        bus: EventBus | None = None,
    ) -> None:
        self._compiler = compiler
        self._bus = bus
        self._rules_pin: RulesPin | None = None

    async def execute(
        self,
        envelope: Envelope,
        *,
        options: DispatchOptions,
        on_stream: Callable[[str], None] | None = None,
    ) -> Envelope:
        """Execute via ``claude_agent_sdk.query()``, returning an Envelope.

        Never raises. All exceptions become FAILED envelopes.
        """
        try:
            return await self._do_execute(envelope, options=options, on_stream=on_stream)
        except Exception as exc:  # noqa: BLE001
            return envelope.with_error(
                ErrorDetail(
                    error_type=type(exc).__name__,
                    message=str(exc),
                    traceback=_format_error_traceback(exc),
                )
            )

    def _agent_options(self, envelope: Envelope, options: DispatchOptions) -> Any:
        """Build the SDK options; the canon rules are applied last, so nothing loosens them."""
        thinking_config, effort_level = _map_thinking(options.thinking_depth)
        # The stderr callback captures CLI diagnostics on crash.
        system_prompt, _prompt_provenance = _system_prompt_for_role(options.role)
        cwd = options.cwd or None
        option_kwargs: dict[str, Any] = {
            "system_prompt": system_prompt,
            "model": options.model,
            "max_turns": options.max_turns,
            "max_budget_usd": options.max_budget_usd,
            "cwd": cwd,
            "permission_mode": options.permission_mode,
            "tools": _builtin_tools(options.tools),
            "allowed_tools": options.tools,
            "hooks": _build_security_hooks_dict(
                options.security_hooks,
                bus=self._bus,
                envelope=envelope,
                project_root=cwd,
            ),
            "setting_sources": _resolve_setting_sources(options.cwd),
            "thinking": thinking_config,
            "effort": effort_level,
            "env": {**_AGENT_ENV},
            "stderr": lambda line: logger.warning("[CLI stderr] %s", line),
        }
        path = os.environ.get(DISPATCH_RULES_ENV)
        if self._rules_pin is None and path:
            self._rules_pin = pin_rules(path)
        return ClaudeAgentOptions(**_apply_rules_from_env(option_kwargs, self._rules_pin))

    async def _do_execute(  # noqa: C901
        self,
        envelope: Envelope,
        *,
        options: DispatchOptions,
        on_stream: Callable[[str], None] | None = None,
    ) -> Envelope:
        """Internal execution — may raise; caller catches."""
        agent_options = self._agent_options(envelope, options)

        # query() is an async generator — iterate, do NOT await.
        # _closing_stream() closes it on early return (e.g. rate limit), by capability.
        message_stream = query(prompt=envelope.task, options=agent_options)

        text_parts: list[str] = []
        content_blocks: list[Any] = []
        cost_usd: float = 0.0
        duration_seconds: float = 0.0
        session_id: str | None = None
        result_msg_text: str = ""
        is_error: bool = False
        errors: list[str] | None = None

        async with _closing_stream(message_stream) as stream:
            async for msg in stream:
                if AssistantMessage is not None and isinstance(msg, AssistantMessage):
                    for block in getattr(msg, "content", []):
                        content_blocks.append(block)
                        block_text = getattr(block, "text", None)
                        if block_text:
                            text_parts.append(block_text)
                            if on_stream is not None:
                                on_stream(block_text)

                elif ResultMessage is not None and isinstance(msg, ResultMessage):
                    cost_usd = getattr(msg, "total_cost_usd", None) or 0.0
                    duration_ms = getattr(msg, "duration_ms", 0) or 0
                    duration_seconds = duration_ms / 1000.0
                    session_id = getattr(msg, "session_id", None)
                    result_msg_text = getattr(msg, "result", None) or ""
                    is_error = getattr(msg, "is_error", False)
                    errors = getattr(msg, "errors", None)

                elif RateLimitEvent is not None and isinstance(msg, RateLimitEvent):
                    status = _rate_limit_status(msg)
                    if status == "rejected":
                        return envelope.with_error(
                            ErrorDetail(
                                error_type="RateLimitError",
                                message="Rate limit exceeded — request rejected by API",
                            )
                        )
                    elif status == "allowed_warning":
                        logger.warning("Rate limit warning: approaching limit")

        final_text = "".join(text_parts)
        # Fallback: use ResultMessage.result if no text from assistant messages
        if not final_text and result_msg_text:
            final_text = result_msg_text

        # Check is_error flag from ResultMessage
        if is_error:
            error_msgs = [str(e) for e in errors] if errors else []
            return envelope.with_error(
                ErrorDetail(
                    error_type="AgentError",
                    message=(
                        "; ".join(error_msgs)
                        if error_msgs
                        else (final_text or "Agent reported error")
                    ),
                )
            )

        # Success path — set duration + session_id metadata then enrich with result.
        enriched = envelope.with_result(result=final_text, cost_usd=cost_usd)
        return enriched.model_copy(
            update={
                "artifacts": artifacts_from_tool_uses(content_blocks, root=options.cwd),
                "metadata": {
                    **enriched.metadata,
                    "duration_seconds": duration_seconds,
                    "session_id": session_id,
                },
            },
        )

    async def health_check(self) -> bool:
        """Check if the Claude Agent SDK is available."""
        return query is not None
