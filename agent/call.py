"""Use the agent's tools by hand, through MCP, exactly like the agent will.

    python agent/call.py                                         # list the tools
    python agent/call.py list_services reason="first look"
    python agent/call.py get_logs service=orders errors_only=true reason="orders are failing"
    python agent/audit.py                                        # see what was recorded
"""

import asyncio
import os
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

SERVER = StdioServerParameters(command=sys.executable, env=dict(os.environ),
                               args=[str(Path(__file__).with_name("server.py"))])


async def main(args):
    async with Client(SERVER) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        if not args:
            for tool in tools.values():
                kind = "looks  " if tool.annotations.read_only_hint else "CHANGES"
                print(f"\n{kind}  {tool.name}  ({', '.join(tool.input_schema['properties'])})")
                print(f"         {tool.description.strip().splitlines()[0]}")
            return 0

        name, *pairs = args
        if name not in tools or not all("=" in pair for pair in pairs):
            print(__doc__)
            return 2
        result = await client.call_tool(name, dict(pair.split("=", 1) for pair in pairs))
        print("\n".join(part.text for part in result.content))
        return 1 if result.is_error else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
