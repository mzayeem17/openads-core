"""MCP server: one OpenAds product, the tools for one persona profile."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.prompts import Prompt
from mcp_types import ToolAnnotations

from openads_core.connectors.base import ConnectorError
from openads_core.guard import WriteBlocked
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


def explained(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Pass the reason for a refusal or a bad argument on to the model.

    The SDK hides the text of unexpected exceptions ("Error executing tool x"). A refused write,
    a wrong argument or a connector failure is something the model should read and act on, so
    those are raised as ``ToolError`` with their message. Anything else stays hidden.
    """

    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except WriteBlocked as exc:
            raise ToolError(f"Write refused: {exc}") from exc
        except (ValueError, ConnectorError, FileNotFoundError) as exc:
            raise ToolError(str(exc)) from exc

    return run


def build_server(product: Product, rt: Runtime, profile: str = "all") -> MCPServer:
    server: MCPServer = MCPServer(
        name=product.name,
        title=product.title,
        instructions=f"{product.instructions.strip()}\n\n{COMMON_INSTRUCTIONS}\n{CREDIT}\n",
        version=product.version,
    )
    specs = select_tools(all_tools(product, rt), profile, product.profiles)
    if not rt.guard.enabled:
        # Read-only by default: without OPENADS_ENABLE_WRITES=1 the model has no write tools.
        specs = [s for s in specs if not s.write]
    for spec in specs:
        server.add_tool(
            explained(spec.fn),
            name=spec.name,
            title=spec.title,
            annotations=ToolAnnotations(
                read_only_hint=not (spec.write or spec.sends),
                destructive_hint=spec.write,
                idempotent_hint=not (spec.write or spec.sends),
                open_world_hint=spec.sends,
            ),
        )
    names = {s.name for s in specs}
    for name, title, needs, body in PROMPTS:
        if needs <= names:
            server.add_prompt(
                Prompt.from_function(_prompt_fn(body), name=name, title=title, description=title)
            )
    return server


# MCP prompts for common jobs (docs/02-design.md); each needs its tools in the profile.
PROMPTS: tuple[tuple[str, str, set[str], str], ...] = (
    (
        "morning_revenue_check",
        "Morning revenue check",
        {"morning_summary", "run_alerts"},
        "Run morning_summary for yesterday and run_alerts. Lead with the verdict, then the "
        "revenue bridge, the top movers and the partner mix shift. If anything is outside its "
        "normal range, run diagnose_revenue_drop on it. Do not send anything to Slack or email "
        "unless I ask.",
    ),
    (
        "weekly_partner_review",
        "Weekly partner review",
        {"weekly_partner_review"},
        "Run weekly_partner_review for the week ending yesterday. Lead with the verdict, then a "
        "table of partners with revenue, change, share shift, eCPM, timeout and error rates, and "
        "the flags with one action each.",
    ),
    (
        "monthly_publisher_scorecard",
        "Monthly publisher scorecard",
        {"publisher_scorecard"},
        "Run publisher_scorecard for last month. Lead with the grades, then explain what moved "
        "each grade and what to do first.",
    ),
)


def _prompt_fn(body: str) -> Callable[[], str]:
    def fn() -> str:
        return body

    return fn
