"""The card chat with the endpoint faked by a local HTTP server."""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import card_chat
import custom_cards as cc

GOOSE = {"name": "Late Goose", "cost": "{1}{U}", "types": ["Legendary", "Creature"], "subs": ["Goose"], "keywords": ["Flying"],
         "text": "Honk.", "pt": "1/2", "flavor": "Traffic.", "art": "https://evil.example/x.png", "variantOf": "Sol Ring"}
HI = [{"you": True, "text": "a late goose"}]


class Chat(unittest.TestCase):
    def setUp(self):
        self.answer, self.asked, test = json.dumps({"reply": "Here.", "cards": [GOOSE]}), [], self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                test.asked.append((self.path, self.headers["Authorization"], json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                out = json.dumps({"choices": [{"message": {"content": test.answer}}]}).encode()
                self.send_response(200 if test.answer is not None else 500)
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *_a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        folder = tempfile.mkdtemp()
        with open(os.path.join(folder, "chat-key"), "w") as f:
            f.write("k\n")
        os.environ["CREDENTIALS_DIRECTORY"] = folder
        self.addCleanup(os.environ.pop, "CREDENTIALS_DIRECTORY")
        self.chat = card_chat.CardChat({"cardChat": {"url": f"http://127.0.0.1:{srv.server_address[1]}/v1", "model": "m"}})

    def test_answer(self):
        out = self.chat.reply("eve", HI, {"name": "Draft Duck"}, [{"name": "My Moose", "types": ["Creature"]}])
        self.assertEqual(out["text"], "Here.")
        self.assertEqual(out["cards"], [{k: GOOSE[k] for k in card_chat.FIELDS}])        # no art, no variantOf
        path, auth, body = self.asked[0]
        self.assertEqual((path, auth, body["model"]), ("/v1/chat/completions", "Bearer k", "m"))
        self.assertIn("My Moose", body["messages"][0]["content"])
        self.assertIn("Draft Duck", body["messages"][0]["content"])
        self.assertEqual(body["messages"][1:], [{"role": "user", "content": "a late goose"}])

    def test_conversation(self):
        log = [{"text": "greeting"}, *HI, {"text": "Here.", "cards": [GOOSE]}, {"you": True, "text": "cheaper"}]
        got = card_chat.conversation(log, None, [])
        self.assertEqual([m["role"] for m in got], ["system", "user", "assistant", "user"])
        self.assertEqual(json.loads(got[2]["content"])["cards"][0]["name"], "Late Goose")
        for bad in (None, [], "x", [1], [{"text": "only an answer"}], [{"you": True, "text": " "}]):
            with self.assertRaises(cc.CardError):
                card_chat.conversation(bad, None, [])

    def test_odd_answers(self):
        self.assertEqual(card_chat.parse("Just words."), ("Just words.", []))
        text, cards = card_chat.parse(json.dumps({"reply": "Two.", "cards": [GOOSE, {"name": "Bad", "cost": "two"}, 7]}))
        self.assertEqual(len(cards), 1)
        self.assertIn("did not fit", text)
        for bad in ("", '{"reply": "cut off}', '{"reply": 1, "cards": 5}'):
            with self.assertRaises(cc.CardError):
                card_chat.parse(bad)

    def test_failure_and_limits(self):
        self.answer = None
        for _ in range(2):                                                               # and a failure frees the player
            with self.assertRaisesRegex(cc.CardError, "did not answer"):
                self.chat.reply("eve", HI, None, [])
        self.chat.busy.add("eve")
        with self.assertRaisesRegex(cc.CardError, "still answering"):
            self.chat.reply("eve", HI, None, [])
        self.chat.busy.clear()
        self.chat.sent["eve"] = [card_chat.time.monotonic()] * card_chat.PER_HOUR
        with self.assertRaisesRegex(cc.CardError, "hour"):
            self.chat.reply("eve", HI, None, [])


if __name__ == "__main__":
    unittest.main()
