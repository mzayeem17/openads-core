"""MCP server: one OpenAds product, the tools for one persona profile."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from openads_core.product import CREDIT, Product
from openads_core.profiles import select_tools
from openads_core.runtime import Runtime
from openads_core.tools import all_tools

COMMON_INSTRUCTIONS = """\
Money is {amount, currency}, rates are fractions, and every report states its time zone.

How to use the tools:
- Every result starts with a "verdict". Lead your answer with it, then show the evidence.
- Prefer the workflow tools (revenue_summary, diagnose_revenue_drop, find_campaign, ...) over
  the raw report tools.
- Write tools are guarded: call with dry_run=true, show the user the diff, and only call again
  with dry_run=false and the confirm_token after the user explicitly approves. Never apply a
  write the user did not ask for.
- If list_accounts says the data is demo, say so: the numbers are synthetic.
"""


def build_server(product: Product, rt: Runtime, profile: str = "all") -> MCPServer:
    server: MCPServer = MCPServer(
        name=product.name,
        title=product.title,
        instructions=f"{product.instructions.strip()}\n\n{COMMON_INSTRUCTIONS}\n{CREDIT}\n",
        version=product.version,
    )
    for spec in select_tools(all_tools(product, rt), profile, product.profiles):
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
