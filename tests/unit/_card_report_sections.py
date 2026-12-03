# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Card section headings for fake stage reports, shared by the pipeline tests."""

# The warrior card's hand-on sections, so a checked card accepts the first report.
_WARRIOR_SECTIONS = "\n\n## changes\n\n## tests_status\n\n## next\n"

# Every section of every card, so a checked card of any role accepts the first report.
_EVERY_CARD_SECTION = (
    "\n\n## changes\n\n## tests_status\n\n## findings\n\n## open_questions"
    "\n\n## contract\n\n## tests_added\n\n## summary_line\n\n## resolved"
    "\n\n## knowledge\n\n## asked\n\n## built\n\n## proven\n\n## open"
    "\n\n## message\n\n## handoff\n\n## next\n"
)
