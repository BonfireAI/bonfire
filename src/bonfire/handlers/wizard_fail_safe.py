# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Fail-safe review body for the reviewer stage.

When the review agent emits no parseable verdict, the handler posts this
handler-authored body instead of the agent's text. The template and its
renderer live apart from the handler so that module stays under the file
budget.
"""

from __future__ import annotations

# Review-body H1 heading -- plain "Code Review" so bonfire does not
# stamp its cadre vocabulary onto a downstream repo's PR surface.
FAIL_SAFE_BODY_TEMPLATE = """## Code Review -- CHANGES REQUESTED (parse-failure fallback)

> **Parser fallback engaged.** The review agent did not emit a parseable `<verdict>` tag.
> This PR is blocked by fail-safe policy. This is NOT a substantive rejection
> by the reviewer -- it means the review output could not be validated.
>
> **To unblock:** re-run the review stage, or review the raw agent output below
> and post an approval manually if the diff is sound.

**Verdict:** REQUEST_CHANGES (fail-safe)
**Verdict source:** parser_fallback
**Parse-failure reason:** `{reason}`
**Model:** {model}
**Cost:** ${cost:.4f}

### Raw agent output
<details>
<summary>Click to expand ({char_count} chars)</summary>

```
{raw_output}
```

</details>

### What the developer should do
1. Read the raw output above.
2. If the agent's intent was clearly APPROVE or REQUEST_CHANGES, file a
   ticket to harden the axiom (the agent is emitting malformed verdicts).
3. Re-dispatch the review stage.
4. If this is a known persistent issue, post the approval manually via
   `gh pr review --comment` and document in the PR thread.

---
<verdict>REQUEST_CHANGES</verdict>
"""


def _render_fail_safe_body(
    *,
    reason: str,
    model: str,
    cost: float,
    raw_output: str,
) -> str:
    """Render the fail-safe review body. Handler-authored, not agent-authored.

    Uses placeholder-only formatting so agent output containing
    ``{reason}``-shaped braces does not trigger ``str.format`` KeyError or
    escape-hatch interpolation.
    """
    body = FAIL_SAFE_BODY_TEMPLATE.replace("{raw_output}", "___BONFIRE_RAW_OUTPUT_PLACEHOLDER___")
    body = body.format(
        reason=reason,
        model=model,
        cost=cost,
        char_count=len(raw_output),
    )
    safe_raw = raw_output if raw_output else "(empty response from agent)"
    return body.replace("___BONFIRE_RAW_OUTPUT_PLACEHOLDER___", safe_raw)
