"""The Forge table (LAB-47): one Forge web server for the group, and AI-against-AI deck tests.

A small HTTP service on localhost, called by the portal only (forge.py), which has already checked who is asking:

  POST /open   {decks}                        start Forge if it is not running; {token, run}, the token for the link into it
  POST /stop                                  end the table (and any game on it)
  GET  /status                                {running, players, run}; run counts the starts
  POST /tests  {who, deck, opponents, games}  queue a test; an opponent null is a random Commander precon
  GET  /tests/<who>                           that player's latest test, its games so far included

A deck is {owner, name, commanders, main, side} (ai.py's cod_to_deck plus the owner). Forge lists the decks on its
disk to every player at the table, and reads them only when it starts. So /open restarts an empty table when decks
changed, and the table stops once nobody has been connected for a while, which also frees its memory and a host's
seat that was left behind. Decks go in one folder per owner, rewritten at each start; a deck made in Forge
itself lives outside those folders and stays. A deck with a card Forge has no rules for (a custom card, or one too
new) is left out whole: without the card it would be a different deck.

Run: forge_table.py <forge dir> <java> <state dir> <port> <table port>
"""
import glob
import http.server
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import zipfile

IDLE = 30 * 60       # seconds with nobody connected before the table stops
START_WAIT = 90
ARRIVE = 60          # seconds whoever opened the table has to connect before an empty one may be restarted
GAME_CAP = 300       # seconds before Forge calls a test game a draw
MAX_GAMES = 20
MAX_OPPONENTS = 3
MAX_BODY = 32 << 20  # every player's decks

SEEN = re.compile(r"WebHub: (#\d+) .*?(arrived from (?:this|another) machine\.|came back after \d+ s\.|left\.)\s*$")
TURN = re.compile(r"^Game Outcome: Turn (\d+)")
RESULT = re.compile(r"^Game Result: Game \d+ ended in (?:a Draw! Took (\d+) ms|(\d+) ms\. Ai\((\d+)\)-)")


class Refused(ValueError):
    pass


def card_names(cardsfolder: str) -> set:
    """Every name Forge accepts in a deck: the front face, or both halves of a split card."""
    known = set()
    for path in glob.glob(os.path.join(cardsfolder, "*.zip")):
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.endswith(".txt"):
                    text = z.read(n).decode("utf-8", "replace")
                    faces = re.findall(r"^Name:(.+?)\s*$", text, re.M)
                    if faces:
                        known.add(" // ".join(faces) if "AlternateMode:Split" in text else faces[0])
    return known


def line(text) -> str:
    """One line of a deck file: a line break in a name must not become a line of its own."""
    return " ".join(str(text).split())


def forge_name(card: str, known: set):
    """The name Forge has this card under, or None."""
    return next((n for n in (card, card.split(" // ")[0]) if n in known), None)


def unknown(deck: dict, known: set) -> list:
    """The deck's cards that Forge has no rules for."""
    return sorted({c for c in map(line, [*deck["commanders"], *deck["main"], *deck["side"]]) if not forge_name(c, known)})


def dck(deck: dict, known: set) -> str:
    """A deck as Forge's .dck text. Cockatrice may name a two-faced card by both faces, Forge by the front one."""
    out = ["[metadata]", "Name=" + line(deck["name"])]
    for section, cards in (("Commander", {c: 1 for c in deck["commanders"]}), ("Main", deck["main"]), ("Sideboard", deck["side"])):
        if cards:
            out.append(f"[{section}]")
            out += [f"{int(q)} {forge_name(line(c), known)}" for c, q in cards.items()]
    return "\n".join(out) + "\n"


def write_decks(folder: str, decks: list, known: set) -> None:
    """Replace the players' folders under `folder` (Forge's decks directory) with their decks."""
    kinds = {k: os.path.join(folder, k, "players") for k in ("commander", "constructed")}
    for path in kinds.values():
        shutil.rmtree(path, ignore_errors=True)
    for i, deck in enumerate(decks):
        if unknown(deck, known):
            continue
        owner = re.sub(r"[^\w-]", "_", str(deck["owner"]))
        path = os.path.join(kinds["commander" if deck["commanders"] else "constructed"], owner)
        os.makedirs(path, exist_ok=True)
        with open(os.path.join(path, f"{i}.dck"), "w", encoding="utf-8") as f:
            f.write(dck(deck, known))


class Table:
    """The Forge web server, while it runs."""

    def __init__(self, command: list, cwd: str, home: str, known: set, idle: float = IDLE, wait: float = START_WAIT):
        self.command, self.cwd, self.home, self.known, self.idle, self.wait = command, cwd, home, known, idle, wait
        self.lock, self.proc, self.here, self.since, self.up = threading.Lock(), None, set(), 0.0, threading.Event()
        self.run, self.decks = 0, None

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def open(self, decks: list) -> str:
        with self.lock:
            if self.running() and not self.here and decks != self.decks and time.monotonic() - self.since > ARRIVE:
                self._end()
            if not self.running():
                self.decks = decks
                write_decks(os.path.join(self.home, ".forge", "decks"), decks, self.known)
                self.here, self.up, self.run = set(), threading.Event(), self.run + 1
                self.proc = subprocess.Popen(self.command, cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                             stderr=subprocess.STDOUT, text=True, errors="replace")
                threading.Thread(target=self._read, args=(self.proc, self.here, self.up), daemon=True).start()
            self.since = time.monotonic()  # whoever opened it needs time to arrive
            up, proc = self.up, self.proc
        if not up.wait(self.wait) or proc.poll() is not None:
            self.stop()
            raise Refused("Forge did not start. Try again in a minute, or tell an admin.")
        with open(os.path.join(self.home, ".forge", "preferences", "server.preferences"), encoding="utf-8") as f:
            return re.search(r"^WEB_JOIN_TOKEN=(\S+)", f.read(), re.M).group(1)

    def _read(self, proc, here, up) -> None:
        for text in proc.stdout:
            if "The web server has started on port" in text:
                up.set()
            elif m := SEEN.search(text):
                (here.discard if m.group(2) == "left." else here.add)(m.group(1))
                self.since = time.monotonic()
            if "[ERROR]" in text or "WebHub" in text:
                print("forge:", text.rstrip().split("?token=")[0], flush=True)
        proc.wait()  # the output closes just before the process is gone
        up.set()  # it ended: whoever waits for it looks again

    def _end(self) -> None:
        if self.running():
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.here = set()

    def stop(self) -> None:
        with self.lock:
            self._end()

    def stop_if_idle(self) -> bool:
        if self.running() and not self.here and time.monotonic() - self.since > self.idle:
            self.stop()
            return True
        return False


class Tests:
    """Deck tests, one at a time. Each player's latest is kept until the service restarts."""

    def __init__(self, command: list, cwd: str, home: str, known: set, precons: list):
        self.command, self.cwd, self.home, self.known, self.precons = command, cwd, home, known, precons
        self.lock, self.latest, self.queue = threading.Lock(), {}, queue.Queue()

    def add(self, who: str, deck: dict, opponents: list, games: int) -> dict:
        if type(games) is not int or not 1 <= games <= MAX_GAMES:
            raise Refused(f"Choose 1 to {MAX_GAMES} games.")
        if not 1 <= len(opponents) <= MAX_OPPONENTS:
            raise Refused(f"Choose 1 to {MAX_OPPONENTS} opponents.")
        if not all(d is None or d["commanders"] for d in [deck, *opponents]) or deck is None:
            raise Refused("Only Commander decks can be tested, and each needs its commander marked.")
        for d in [deck, *opponents]:
            if d and (cards := unknown(d, self.known)):
                raise Refused(f"Forge has no rules for {', '.join(cards[:5])}, so it cannot play {line(d['name'])}.")
        with self.lock:
            if self.latest.get(who, {}).get("state") in ("waiting", "running"):
                raise Refused("Your last test is still going. Wait for it to finish.")
            test = self.latest[who] = {"state": "waiting", "deck": line(deck["name"]), "opponents": [], "games": games, "results": []}
        self.queue.put((test, deck, opponents))
        return test

    def work(self) -> None:
        while True:
            test, deck, opponents = self.queue.get()
            try:
                self.run(test, deck, opponents)
            except Exception as ex:  # noqa: BLE001 - one bad test must not end the worker
                print(f"forge test: {ex!r}", file=sys.stderr, flush=True)
                test["state"] = "failed"

    def run(self, test: dict, deck: dict, opponents: list) -> None:
        folder = os.path.join(self.home, ".forge", "decks", "commander")
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder)
        files = []
        for i, d in enumerate([deck, *opponents]):
            files.append(f"d{i}.dck")
            text = dck(d, self.known) if d else ""
            if not d:
                with open(random.choice(self.precons), encoding="utf-8") as f:
                    text = f.read()
            with open(os.path.join(folder, files[-1]), "w", encoding="utf-8") as f:
                f.write(text)
            if i:
                test["opponents"].append(re.search(r"^Name=(.*)$", text, re.M).group(1))
        test["state"] = "running"
        proc = subprocess.Popen([*self.command, "sim", "-d", *files, "-f", "Commander", "-n", str(test["games"]), "-q", "-c", str(GAME_CAP)],
                                cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        # Forge ends a slow game itself; this is for a Forge that hangs.
        limit = threading.Timer(120 + test["games"] * (GAME_CAP + 30), proc.kill)
        limit.start()
        turn, tail = 0, ""
        try:
            for text in proc.stdout:
                tail = (tail + text)[-2000:]
                if m := TURN.match(text):
                    turn = int(m.group(1))
                elif m := RESULT.match(text):
                    # Player 1 is the deck under test.
                    test["results"].append({"winner": None if m.group(1) else int(m.group(3)) - 1, "turns": turn,
                                            "seconds": round(int(m.group(1) or m.group(2)) / 1000)})
            proc.wait()
        finally:
            limit.cancel()
        done = len(test["results"]) == test["games"]
        if not done:
            print(f"forge test: {len(test['results'])} of {test['games']} games; the end of the output:\n{tail}", file=sys.stderr, flush=True)
        test["state"] = "done" if done else "failed"


def handler(table: Table, tests: Tests):
    class Handler(http.server.BaseHTTPRequestHandler):
        def _answer(self, act) -> None:
            try:
                code, out = 200, act()
            except Refused as ex:
                code, out = 400, {"error": str(ex)}
            except Exception as ex:  # noqa: BLE001 - one bad request must not kill the server
                print(f"forge table: {self.path}: {ex!r}", file=sys.stderr, flush=True)
                code, out = 500, {"error": "The Forge table had a problem. Try again, or tell an admin."}
            body = json.dumps(out).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/status":
                return self._answer(lambda: {"running": table.running(), "players": len(table.here), "run": table.run})
            if self.path.startswith("/tests/"):
                return self._answer(lambda: {"test": tests.latest.get(urllib.parse.unquote(self.path.removeprefix("/tests/")))})
            self.send_error(404)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 <= n <= MAX_BODY:
                return self.send_error(413)
            data = self.rfile.read(n)
            if self.path == "/open":
                return self._answer(lambda: {"token": table.open(json.loads(data)["decks"]), "run": table.run})
            if self.path == "/stop":
                return self._answer(lambda: table.stop() or {})
            if self.path == "/tests":
                return self._answer(lambda: {"test": tests.add(**json.loads(data))})
            self.send_error(404)

        def log_message(self, *_):
            pass
    return Handler


def main(forge: str, java: str, state: str, port: str, table_port: str) -> None:  # pragma: no cover
    known = card_names(os.path.join(forge, "res", "cardsfolder"))
    if len(known) < 20000:
        sys.exit(f"forge table: only {len(known)} card names in {forge}")

    def jvm(home, heap, *more):
        return [java, "-Xmx" + heap, "-XX:+UseSerialGC", "-Djava.awt.headless=true", "-Duser.home=" + home, "-Dfile.encoding=UTF-8", *more]
    homes = [os.path.join(state, h) for h in ("table", "test")]
    for h in homes:
        os.makedirs(h, exist_ok=True)
    # keepOpen: Forge would otherwise quit 15 seconds after the last phone locked its screen. IDLE decides here.
    table = Table(jvm(homes[0], "1500m", f"-Dforge.web.port={table_port}", "-Dforge.web.noBrowser=true", "-Dforge.web.noConsole=true",
                      "-Dforge.web.keepOpen=true", "-jar", os.path.join(forge, "forge-web.jar")), forge, homes[0], known)
    tests = Tests(jvm(homes[1], "1500m", "-XX:ActiveProcessorCount=2", "-jar", os.path.join(forge, "forge-sim.jar")), forge, homes[1], known,
                  glob.glob(os.path.join(forge, "res", "quest", "commanderprecons", "*.dck")))
    threading.Thread(target=tests.work, daemon=True).start()

    def watch():
        while True:
            time.sleep(60)
            table.stop_if_idle()
    threading.Thread(target=watch, daemon=True).start()
    http.server.ThreadingHTTPServer(("127.0.0.1", int(port)), handler(table, tests)).serve_forever()


if __name__ == "__main__":  # pragma: no cover
    main(*sys.argv[1:])
