"""Interface components in answers: fifty parts in nine groups, opened by the agent when needed.

``catalog`` holds their data as models, ``service`` the two tools and the checks, ``compute`` what
is never taken from the model, ``text`` the same thing in words. See ``docs/components.md``.
"""

from __future__ import annotations

from evokai.tools.components.catalog import COMPONENTS, GROUP_NAMES, GROUPS

__all__ = ["COMPONENTS", "GROUPS", "GROUP_NAMES"]
