import asyncio
import json
from pathlib import Path
import sys
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class StdioIntegrationTests(unittest.TestCase):
    def test_official_sdk_client_can_discover_and_read(self):
        root = Path(__file__).resolve().parents[1] / "examples" / "knowledge"
        async def exercise():
            parameters = StdioServerParameters(
                command=sys.executable,
                args=["-m", "markdown_knowledge_mcp", "--root", str(root), "--stdio"],
            )
            async with stdio_client(parameters) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    listing = await session.list_tools()
                    self.assertEqual({tool.name for tool in listing.tools},
                                     {"search_knowledge", "read_section", "refresh_index"})
                    search = await session.call_tool("search_knowledge", {"query": "borrowing field kit"})
                    self.assertFalse(search.is_error)
                    result = search.structured_content
                    if result is None:
                        result = json.loads(search.content[0].text)
                    self.assertEqual(len(result["matches"]), 2)
                    match = next(item for item in result["matches"] if item["path"] == "equipment-policy.md")
                    read = await session.call_tool("read_section", {"section_id": match["section_id"]})
                    self.assertFalse(read.is_error)
                    self.assertIn("14 days", read.content[0].text)
                    refresh = await session.call_tool("refresh_index", {})
                    self.assertFalse(refresh.is_error)
                    self.assertEqual(refresh.structured_content["documents"], 2)
        asyncio.run(asyncio.wait_for(exercise(), 20))
