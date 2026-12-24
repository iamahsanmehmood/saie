"""Allow `python -m saie` and `saie-mcp` to run the SAIE MCP server."""

from __future__ import annotations

import argparse
import inspect
from typing import Literal, cast

from su_mcp_bridge import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="saie-mcp",
        description="Run the SAIE Model Context Protocol (MCP) server.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse", "streamable-http"],
        default="stdio",
        help="MCP transport protocol (default: stdio)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host for HTTP transports (sse / streamable-http; default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Bind port for HTTP transports (sse / streamable-http; default: 8000)",
    )
    parser.add_argument(
        "--tools",
        choices=["short", "all"],
        help="List the most used tools and groups for the rest (short, the default), or every "
        "tool on its own (all). Default: [mcp] tools in saie.toml",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    """Entry point for `python -m saie` and the `saie-mcp` console script."""
    args = build_parser().parse_args(argv)
    from su_mcp_bridge.mcp_server.server import mcp

    mcp.tool_list = args.tools

    transport = cast(Literal["stdio", "sse", "streamable-http"], args.transport)
    if transport == "stdio":
        mcp.run(transport="stdio")
        return

    sig = inspect.signature(mcp.run)
    accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if accepts_kwargs:
        mcp.run(transport=transport, host=args.host, port=args.port)
    else:
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        mcp.run(transport=transport)


if __name__ == "__main__":
    main()
