"""Command line for an OpenAds product: ``serve``, ``tools``, ``call``."""

import inspect
import json
import os
from typing import Annotated

import typer

from openads_core.config import Settings
from openads_core.connectors.base import ConnectorError
from openads_core.product import CREDIT, Product
from openads_core.profiles import PROFILES, select_tools
from openads_core.runtime import Runtime, build_runtime


def make_cli(product: Product) -> typer.Typer:
    """A typer app for ``product``; the product's ``extend_cli`` can add commands."""
    app = typer.Typer(help=f"{product.title} — {CREDIT}", no_args_is_help=True)
    names = ", ".join({**PROFILES, **product.profiles})

    def runtime() -> Runtime:
        return build_runtime(product, Settings.from_env(product.mode_env))

    def _version(value: bool) -> None:
        if value:
            typer.echo(f"{product.name} {product.version}")
            raise typer.Exit()

    @app.callback()
    def main(
        version: Annotated[
            bool,
            typer.Option(
                "--version", callback=_version, is_eager=True, help="Show the version and exit."
            ),
        ] = False,
    ) -> None:
        """Command line."""

    @app.command()
    def serve(
        profile: Annotated[str, typer.Option(help=f"Tool set: {names}")] = "all",
        transport: Annotated[str, typer.Option(help="stdio or http")] = "stdio",
        host: Annotated[str, typer.Option(help="HTTP bind address")] = "127.0.0.1",
        port: Annotated[int, typer.Option(help="HTTP port")] = 8765,
    ) -> None:
        """Run the MCP server (stdio for Claude Desktop / Claude Code)."""
        from openads_core.server import build_server

        server = build_server(product, runtime(), profile)
        if transport == "stdio":
            server.run("stdio")
        elif transport == "http":
            from openads_core.files import REMOTE_ENV
            from openads_core.http import serve_http

            os.environ[REMOTE_ENV] = "1"  # callers are remote: no reading files off this machine
            try:
                serve_http(server, host, port)
            except ValueError as exc:
                raise typer.BadParameter(str(exc)) from exc
        else:
            raise typer.BadParameter("transport must be stdio or http")

    @app.command()
    def tools(profile: Annotated[str, typer.Option(help=f"Tool set: {names}")] = "all") -> None:
        """List the tools a profile exposes."""
        from openads_core.tools import all_tools

        for spec in select_tools(all_tools(product, runtime()), profile, product.profiles):
            doc = (spec.fn.__doc__ or "").strip().splitlines()[0]
            flag = " [write]" if spec.write else ""
            typer.echo(f"{spec.name:30s}{flag:8s} {doc}")

    @app.command()
    def call(
        tool: Annotated[str, typer.Argument(help="Tool name")],
        args: Annotated[str, typer.Argument(help="JSON object of arguments")] = "{}",
    ) -> None:
        """Call one tool directly and print its JSON result (handy for scripts and debugging)."""
        from openads_core.tools import all_tools

        specs = {s.name: s for s in all_tools(product, runtime())}
        if tool not in specs:
            raise typer.BadParameter(f"unknown tool {tool!r}")
        try:
            kwargs = json.loads(args)
        except json.JSONDecodeError as exc:
            raise typer.BadParameter(f"args is not valid JSON: {exc}") from exc
        if not isinstance(kwargs, dict):
            raise typer.BadParameter('args must be a JSON object, e.g. \'{"platform": "gam"}\'')
        fn = specs[tool].fn
        accepted = list(inspect.signature(fn).parameters)
        unknown = sorted(set(kwargs) - set(accepted))
        if unknown:
            raise typer.BadParameter(
                f"{tool} has no argument {', '.join(unknown)}. "
                f"It takes: {', '.join(accepted) or 'nothing'}"
            )
        try:
            result = fn(**kwargs)
        except (ValueError, TypeError, LookupError, OSError, ConnectorError) as exc:
            # The same reasons a model would get over MCP, as one line and not a stack trace.
            typer.echo(f"{tool} failed: {exc}", err=True)
            raise typer.Exit(1) from exc
        typer.echo(json.dumps(result, indent=2, default=str, ensure_ascii=False))

    def _run(tool: str, **kwargs: object) -> dict[str, object]:
        from openads_core.tools import all_tools

        specs = {s.name: s for s in all_tools(product, runtime())}
        if tool not in specs:
            raise typer.BadParameter(f"{product.title} has no {tool} tool")
        out: dict[str, object] = specs[tool].fn(**kwargs)
        return out

    @app.command()
    def morning(
        day: Annotated[str, typer.Option(help="yesterday or YYYY-MM-DD")] = "yesterday",
        platform: Annotated[str, typer.Option(help="gam, springserve or all")] = "all",
        send: Annotated[bool, typer.Option(help="Post to the configured Slack / email")] = False,
    ) -> None:
        """Print the morning yield summary (optionally send it; for cron)."""
        out = _run("morning_summary", day=day, platform=platform, send=send)
        typer.echo(str(out["slack_text"]))
        if send:
            typer.echo(json.dumps(out["delivery"], indent=2))

    @app.command()
    def alerts(
        day: Annotated[str, typer.Option(help="yesterday or YYYY-MM-DD")] = "yesterday",
        rules: Annotated[str | None, typer.Option(help="TOML rules file")] = None,
        platform: Annotated[str, typer.Option(help="gam, springserve or all")] = "all",
        send: Annotated[bool, typer.Option(help="Post new alerts to Slack / email")] = False,
    ) -> None:
        """Check alert rules (optionally send new alerts; for cron). Exit code 1 if any fired."""
        out = _run("run_alerts", day=day, rules=rules, platform=platform, send=send)
        typer.echo(str(out["message"]))
        if send:
            typer.echo(json.dumps(out["delivery"], indent=2))
        if out["alerts"]:
            raise typer.Exit(1)

    if product.extend_cli:
        product.extend_cli(app)
    return app
