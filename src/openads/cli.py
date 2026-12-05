"""Command line: ``openads serve``, ``openads tools``, ``openads demo export``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from openads import __version__
from openads.config import Settings
from openads.profiles import PROFILES, select_tools
from openads.runtime import build_runtime

app = typer.Typer(
    help="OpenAds — ad ops, yield and troubleshooting for GAM and SpringServe.",
    no_args_is_help=True,
)
demo_app = typer.Typer(help="Demo-mode helpers.")
app.add_typer(demo_app, name="demo")


def _version(value: bool) -> None:
    if value:
        typer.echo(f"openads {__version__}")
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
    """OpenAds command line."""


@app.command()
def serve(
    profile: Annotated[str, typer.Option(help=f"Tool set: {', '.join(PROFILES)}")] = "all",
    transport: Annotated[str, typer.Option(help="stdio or http")] = "stdio",
    host: Annotated[str, typer.Option(help="HTTP bind address")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="HTTP port")] = 8765,
) -> None:
    """Run the MCP server (stdio for Claude Desktop / Claude Code)."""
    from openads.server import build_server

    settings = Settings.from_env()
    server = build_server(build_runtime(settings), profile)
    if transport == "stdio":
        server.run("stdio")
    elif transport == "http":
        server.run("streamable-http", host=host, port=port)
    else:
        raise typer.BadParameter("transport must be stdio or http")


@app.command()
def tools(
    profile: Annotated[str, typer.Option(help=f"Tool set: {', '.join(PROFILES)}")] = "all",
) -> None:
    """List the tools a profile exposes."""
    from openads.tools import all_tools

    rt = build_runtime(Settings.from_env())
    for spec in select_tools(all_tools(rt), profile):
        doc = (spec.fn.__doc__ or "").strip().splitlines()[0]
        flag = " [write]" if spec.write else ""
        typer.echo(f"{spec.name:30s}{flag:8s} {doc}")


@app.command()
def call(
    tool: Annotated[str, typer.Argument(help="Tool name")],
    args: Annotated[str, typer.Argument(help="JSON object of arguments")] = "{}",
) -> None:
    """Call one tool directly and print its JSON result (handy for scripts and debugging)."""
    from openads.tools import all_tools

    rt = build_runtime(Settings.from_env())
    specs = {s.name: s for s in all_tools(rt)}
    if tool not in specs:
        raise typer.BadParameter(f"unknown tool {tool!r}")
    result = specs[tool].fn(**json.loads(args))
    typer.echo(json.dumps(result, indent=2, default=str, ensure_ascii=False))


@demo_app.command("export")
def demo_export(
    directory: Annotated[Path, typer.Argument(help="Where to write the sample files")] = Path(
        "openads-demo"
    ),
) -> None:
    """Write the sample IO and DSP report CSVs that match the demo data."""
    from openads.connectors.demo.connector import default_end_date, get_world
    from openads.connectors.demo.fixtures import export

    settings = Settings.from_env()
    world = get_world(settings.demo_end_date or default_end_date())
    for p in export(world, directory):
        typer.echo(str(p))
