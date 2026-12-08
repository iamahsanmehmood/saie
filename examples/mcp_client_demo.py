"""Minimal runnable MCP client example for SAIE.

Spawns `saie-mcp` over stdio (using the active Python interpreter: `python -m saie`),
discovers all registered MCP tools, and calls `execute_ruby` to demonstrate that
raw Ruby execution is disabled by default.

No running SketchUp instance or API key is required for this script.

Run:
    python examples/mcp_client_demo.py
"""

from __future__ import annotations

import asyncio
import sys

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def main() -> None:
    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "saie"],
    )

    async with (
        stdio_client(server_params) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()

        tools_response = await session.list_tools()
        tool_names = [tool.name for tool in tools_response.tools]
        print(f"Connected to SAIE MCP server. Registered tools: {len(tool_names)}")
        print("First 10 tools:", ", ".join(tool_names[:10]))

        # Calling execute_ruby without opting in returns a clear error without
        # requiring SketchUp to be running.
        result = await session.call_tool("execute_ruby", {"code": "1 + 1"})
        print("\nexecute_ruby('1 + 1') response (default config):")
        for item in result.content:
            print(getattr(item, "text", str(item)))


if __name__ == "__main__":
    asyncio.run(main())
