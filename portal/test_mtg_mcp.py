"""Run by the mtg-mcp check (nix/mtg-mcp.nix), which has fastmcp; the portal check does not."""
import asyncio
import unittest
from unittest import mock

from fastmcp import Client, FastMCP
from mcp.shared.exceptions import McpError

import mtg_mcp


def run(mcp, *calls):
    async def go():
        async with Client(mcp) as c:
            return [await c.call_tool(name) for name in calls]
    return asyncio.run(go())


class McpTest(unittest.TestCase):
    def test_upstream_server_lists_its_tools(self):
        from mtg_mcp_server.server import mcp

        async def go():
            async with Client(mcp) as c:
                return {t.name for t in await c.list_tools()}
        names = asyncio.run(go())
        self.assertTrue({"scryfall_search_cards", "moxfield_decklist", "commander_overview"} <= names, names)

    def test_whoami_reads_only_the_signed_in_player(self):
        mcp, seen = FastMCP("t"), []
        mtg_mcp.add_whoami(mcp, {}, data=lambda _cfg, who: seen.append(who) or {"moxfield_user": "m"})
        with self.assertRaises(Exception):
            run(mcp, "whoami")
        with mock.patch.object(mtg_mcp, "username", lambda: "ann"):
            self.assertEqual(run(mcp, "whoami")[0].data, {"username": "ann", "moxfield_user": "m"})
        self.assertEqual(seen, ["ann"])

    def test_deck_tests_ask_the_portal_as_the_player(self):
        mcp, seen = FastMCP("t"), []

        def call(_cfg, who, path, body=None):
            seen.append((who, path, body))
            return {"test": {"state": "waiting"}} if body else {"test": None}
        mtg_mcp.add_deck_tests(mcp, {}, call)

        async def go():
            async with Client(mcp) as c:
                await c.call_tool("start_deck_test", {"deck_id": 7, "random_precons": 2})
                await c.call_tool("start_deck_test", {"deck_id": 7, "opponent_deck_ids": [8], "games": 3})
                return (await c.call_tool("deck_test_result")).data
        with self.assertRaises(Exception):
            asyncio.run(go())
        self.assertEqual(seen, [])
        with mock.patch.object(mtg_mcp, "username", lambda: "ann"):
            self.assertEqual(asyncio.run(go()), {"state": "none"})
        self.assertEqual(seen, [("ann", "forge/tests", {"deck": 7, "opponents": [None, None], "games": 5}),
                                ("ann", "forge/tests", {"deck": 7, "opponents": [8], "games": 3}), ("ann", "forge", None)])

    def test_rate_limit_is_per_player(self):
        mcp = FastMCP("t")

        @mcp.tool
        def ping() -> str:
            return "pong"

        mtg_mcp.add_limits(mcp, per_user=0.001, burst=3, total=100, total_burst=100)
        who = ["ann"]
        with mock.patch.object(mtg_mcp, "username", lambda: who[0]):
            with self.assertRaises(McpError):
                run(mcp, *["ping"] * 10)
            who[0] = "bob"
            self.assertEqual(run(mcp, "ping")[0].data, "pong")

    def test_throttle_spares_the_mcp_endpoint(self):
        sent = []

        async def app(scope, receive, send):
            sent.append(200)

        async def send(message):
            if "status" in message:
                sent.append(message["status"])

        t = mtg_mcp.Throttle(app, rate=1, burst=2, clock=lambda: 0.0)

        async def go():
            for path in ["/register"] * 3 + ["/mcp"]:
                await t({"type": "http", "path": path}, None, send)
        asyncio.run(go())
        self.assertEqual(sent, [200, 200, 429, 200])


if __name__ == "__main__":
    unittest.main()
