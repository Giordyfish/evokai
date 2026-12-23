"""Which MCP tools ask before they run.

Turns, server runs, subagents and workflow steps all read this one property.
"""

from __future__ import annotations

import pytest

from evokai.mcp.client import McpTool


@pytest.mark.parametrize(
    ("read_only", "destructive", "asks"),
    [
        (None, None, True),  # no annotations: it may write
        (False, None, True),
        (None, False, True),  # not destructive says nothing about reading only
        (True, None, False),
        (True, False, False),
        (True, True, True),
        (False, True, True),
    ],
)
def test_only_a_tool_its_server_marks_read_only_runs_without_asking(
    read_only: bool | None, destructive: bool | None, asks: bool
) -> None:
    tool = McpTool(
        name="t", description="", input_schema={}, read_only=read_only, destructive=destructive
    )
    assert tool.mutating is asks
