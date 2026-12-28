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

    def test_deck_tools_ask_the_portal_as_the_player(self):
        mcp, seen = FastMCP("t"), []
        answers = {"me": {"settings": {"moxfield_user": "m"}, "moxfield": "Last sync"}, "subscriptions": {"subscriptions": []},
                   "decks/7": {"id": 7, "name": "D", "cards": [
                       {"name": "Sol Ring", "qty": 1, "commander": False, "side": True, "set": "cmm", "number": "703", "type": "Artifact", "cost": "{1}"}]},
                   "printings?name=Sol+Ring": {"name": "Sol Ring", "own": [{"img": "/feed/a.jpg"}], "real": []},
                   "printings": {"name": "Sol Ring", "art": "/api/cards/art/x.jpg", "image": "aGk="}}

        def call(_cfg, who, path, body=None, method=None):
            seen.append((who, path, body, method))
            return answers.get(path, {"message": "ok"})
        mtg_mcp.add_decks(mcp, {"baseUrl": "https://m"}, call)

        async def go(tool, **args):
            async with Client(mcp) as c:
                return await c.call_tool(tool, args)
        with self.assertRaises(Exception):
            asyncio.run(go("edit_deck", deck_id=7, name="x"))
        self.assertEqual(seen, [])
        with mock.patch.object(mtg_mcp, "username", lambda: "ann"):
            asyncio.run(go("search_decks", commander="Krenko, Mob Boss", bracket=3))
            self.assertEqual(seen.pop()[1], "decks/search?commander=Krenko%2C+Mob+Boss&bracket=3&sort=views&page=1")
            asyncio.run(go("spellbook_estimate_bracket", commanders=["Baral"], decklist=["Sol Ring"]))
            self.assertEqual(seen.pop(), ("ann", "decks/bracket", {"cards": ["Baral", "Sol Ring"]}, None))
            self.assertEqual(asyncio.run(go("read_deck", deck_id=7)).data["cards"], [
                {"name": "Sol Ring", "qty": 1, "zone": "side", "printing": "cmm:703", "type": "Artifact", "cost": "{1}"}])
            asyncio.run(go("edit_deck", deck_id=7, cards=[{"name": "Sol Ring", "printing": "neo:1"}]))
            self.assertEqual(seen[-1], ("ann", "decks/7", {"cards": [{"name": "Sol Ring", "printing": "neo:1"}]}, None))
            asyncio.run(go("add_deck_from_link", link="https://moxfield.com/decks/a", keep_synced=True))
            self.assertEqual(seen[-1][1:3], ("decks", {"link": "https://moxfield.com/decks/a", "sync": True}))
            asyncio.run(go("set_deck_profiles", archidekt_user="a"))  # the other one stays
            self.assertEqual(seen[-1], ("ann", "settings", {"moxfield_user": "m", "archidekt_user": "a"}, "PUT"))
            asyncio.run(go("follow_creator", name="c", follow=False))
            self.assertEqual(seen[-1], ("ann", "subscriptions", {"site": "moxfield", "name": "c"}, "DELETE"))
            self.assertEqual(asyncio.run(go("card_printings", name="Sol Ring")).data["own"], [{"img": "https://m/feed/a.jpg"}])
            out = asyncio.run(go("own_card_art", name="Sol Ring", art="https://x.example/a.png"))
            self.assertEqual([c.type for c in out.content], ["text", "image"])
            self.assertEqual(seen[-1][2], {"name": "Sol Ring", "art_url": "https://x.example/a.png", "full_card": False, "shown_name": "", "flavor": "", "save": False})

    def test_owned_cards_ask_the_portal_as_the_player(self):
        mcp, seen = FastMCP("t"), []
        mtg_mcp.add_decks(mcp, {}, lambda _cfg, who, path, body=None, method=None: seen.append((who, path, body)) or {"ok": 1})

        async def go():
            async with Client(mcp) as c:
                await c.call_tool("search_my_cards", {"colors": "WU", "max_mv": 0})
                await c.call_tool("check_owned", {"deck_id": 7})
                await c.call_tool("check_owned", {"cards": [{"name": "Sol Ring"}]})
        with self.assertRaises(Exception):
            asyncio.run(go())
        self.assertEqual(seen, [])
        with mock.patch.object(mtg_mcp, "username", lambda: "ann"):
            asyncio.run(go())
        self.assertEqual(seen, [("ann", "owned/cards?colors=WU&max_mv=0&page=1", None), ("ann", "owned/check", {"deck": 7}),
                                ("ann", "owned/check", {"cards": [{"name": "Sol Ring"}]})])

    def test_our_bracket_estimate_replaces_upstreams(self):
        from mtg_mcp_server.server import mcp
        mtg_mcp.add_decks(mcp, {}, lambda *_a, **_k: {"bracket": 3, "bracketWhy": "1 Game Changer (Mana Drain)"})

        async def go():
            async with Client(mcp) as c:
                return await c.call_tool("spellbook_estimate_bracket", {"commanders": ["Baral"], "decklist": ["Mana Drain"]})
        with mock.patch.object(mtg_mcp, "username", lambda: "ann"):
            self.assertEqual(asyncio.run(go()).data["bracket"], 3)

    def test_cards_are_drawn_and_uploaded_as_the_player(self):
        from starlette.testclient import TestClient
        mcp, seen, now = FastMCP("t"), [], [0.0]

        def call(_cfg, who, path, body=None):
            seen.append((who, path, body))
            return {"art": "/api/cards/art/x.jpg", "image": "aGk=", "card": {"id": "c1"}}
        mtg_mcp.add_cards(mcp, {"baseUrl": "https://m"}, call, lambda _cfg, who, data: {"art": f"{who}:{len(data)}"}, lambda: now[0])

        async def go(tool, **args):
            async with Client(mcp) as c:
                return await c.call_tool(tool, args)
        card = {"name": "Goose", "type_line": "Creature"}
        with self.assertRaises(Exception):
            asyncio.run(go("preview_card", **card))
        with mock.patch.object(mtg_mcp, "username", lambda: "ann"):
            out = asyncio.run(go("preview_card", **card, art="https://x.example/a.png"))
            self.assertEqual([c.type for c in out.content], ["text", "image"])
            self.assertEqual((seen[-1][2]["art_url"], seen[-1][2]["save"]), ("https://x.example/a.png", False))
            asyncio.run(go("save_card", **card, art="/api/cards/art/x.jpg"))
            self.assertEqual((seen[-1][:2], seen[-1][2]["art"], seen[-1][2]["save"]), (("ann", "cards/ai"), "/api/cards/art/x.jpg", True))
            asyncio.run(go("preview_card", **card, art_file={"download_url": "https://f.example/1", "file_id": "f"}))
            self.assertEqual(seen[-1][2]["art_url"], "https://f.example/1")
            links = [asyncio.run(go("art_upload_link")).data["command"].split("https://m")[1] for _ in range(2)]
            web = TestClient(mcp.http_app())
            self.assertEqual(web.post(links[0], content=b"abc").status_code, 404)  # a new link replaces the old one
            self.assertEqual(web.post(links[1], content=b"abc").json(), {"art": "ann:3"})
            self.assertEqual(web.post(links[1], content=b"abc").status_code, 404)
            late = asyncio.run(go("art_upload_link")).data["command"].split("https://m")[1]
            now[0] = 901
            self.assertEqual(web.post(late, content=b"abc").status_code, 404)

    def test_upstream_size_limit_keeps_the_picture(self):
        from mtg_mcp_server.server import mcp
        mtg_mcp.add_cards(mcp, {"baseUrl": "https://m"}, lambda *_: {"art": "a", "image": "aGkh" * 100_000, "card": {"id": "c1"}})

        @mcp.tool(output_schema=None)
        def long_text() -> str:
            return "x" * 200_000

        async def go():
            async with Client(mcp) as c:
                card = {"name": "Goose", "type_line": "Creature"}
                return [await c.call_tool(t, card) for t in ("preview_card", "save_card")] + [await c.call_tool("long_text")]
        with mock.patch.object(mtg_mcp, "username", lambda: "ann"):
            preview, save, text = asyncio.run(go())
        for out in (preview, save):
            self.assertEqual([c.type for c in out.content], ["text", "image"])
        self.assertLess(len(text.content[0].text), 100_001)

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

    def test_consent_takes_one_click_and_explains_a_used_sign_in(self):
        import base64
        import hashlib
        import html
        import re

        from fastmcp.server.auth.oidc_proxy import OIDCConfiguration
        from key_value.aio.stores.memory import MemoryStore
        from starlette.testclient import TestClient
        idp = "https://idp.example"
        found = OIDCConfiguration(issuer=idp, authorization_endpoint=idp + "/a", token_endpoint=idp + "/t", jwks_uri=idp + "/j",
                                  response_types_supported=["code"], subject_types_supported=["public"],
                                  id_token_signing_alg_values_supported=["RS256"])
        back = "https://claude.ai/api/mcp/auth_callback"
        with mock.patch.object(mtg_mcp.SignIn, "get_oidc_configuration", return_value=found):
            auth = mtg_mcp.SignIn(config_url=idp, client_id="c", client_secret="s" * 32, base_url="https://mtg.example",
                                  allowed_client_redirect_uris=[back], consent_csp_policy=mtg_mcp.CONSENT_CSP, client_storage=MemoryStore())
        web = TestClient(FastMCP("t", auth=auth).http_app(), base_url="https://mtg.example", follow_redirects=False)
        client = web.post("/register", json={"redirect_uris": [back], "token_endpoint_auth_method": "none"}).json()["client_id"]
        to = web.get("/authorize", params={"response_type": "code", "client_id": client, "redirect_uri": back, "state": "x",
                                           "code_challenge": "c" * 43, "code_challenge_method": "S256"}).headers["location"]
        page = web.get(to).text
        script = re.search("<script>(.*?)</script>", page, re.S)[1]
        self.assertIn(f"script-src 'sha256-{base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()}'", html.unescape(page))
        form = {**dict(re.findall(r'name="(txn_id|csrf_token)" value="([^"]+)"', page)), "action": "approve"}
        first = web.post(to, data=form)
        self.assertEqual((first.status_code, first.headers["location"].split("?")[0]), (302, idp + "/a"))
        asyncio.run(auth._transaction_store.delete(key=form["txn_id"]))  # what a finished sign-in does
        again = web.post(to, data=form)
        self.assertEqual(again.status_code, 400)
        self.assertIn("finished or has expired", again.text)


if __name__ == "__main__":
    unittest.main()
