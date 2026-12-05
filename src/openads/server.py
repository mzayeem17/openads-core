"""MCP server entry point: builds an MCPServer with the tools for one persona profile."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from openads import __version__
from openads.profiles import select_tools
from openads.runtime import Runtime
from openads.tools import all_tools

INSTRUCTIONS = """\
OpenAds connects Google Ad Manager (display, web video) and SpringServe (video, CTV) behind one
vocabulary: revenue is {amount, currency}, rates are fractions, every report states its time zone.

How to use the tools:
- Every result starts with a "verdict". Lead your answer with it, then show the evidence.
- Prefer the workflow tools (revenue_summary, find_campaign, change_history, ...) over run_report.
- Write tools (pause_or_resume, ss_update_demand_priorities) are guarded: call with dry_run=true,
  show the user the diff, and only call again with dry_run=false and the confirm_token after the
  user explicitly approves. Never apply a write the user did not ask for.
- If list_accounts says the data is demo, say so: the numbers are synthetic.
"""


def build_server(rt: Runtime, profile: str = "all") -> MCPServer:
    server: MCPServer = MCPServer(
        name="openads",
        title="OpenAds",
        instructions=INSTRUCTIONS,
        version=__version__,
        website_url="https://github.com/mzayeem17/openads",
    )
    for spec in select_tools(all_tools(rt), profile):
        server.add_tool(
            spec.fn,
            name=spec.name,
            title=spec.title,
            annotations=ToolAnnotations(
                read_only_hint=not spec.write,
                destructive_hint=spec.write,
                idempotent_hint=not spec.write,
                open_world_hint=False,
            ),
        )
    return server
