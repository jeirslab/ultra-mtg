#!/usr/bin/env python3
"""A bot in Webatrice: one long-lived browser per bot (BOT=name); `bot.py send 'code'` runs Python inside it (README.md)."""
import contextlib, io, os, select, shlex, socket, subprocess, sys, time, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
USER = os.environ.get("BOT", "ultra-bot")
SOCK = os.path.join(HERE, USER + ".sock")
SSH_CTL = f"/tmp/{USER}-ssh"
PORT = 28417 + int(os.environ.get("BOT_PORT_OFFSET", (USER.rsplit("-", 1)[-1] if USER[-1].isdigit() else "1"))) - 1
# BOT_BASE points at a portal that needs no tunnel (a local one); BOT_CHROMIUM_ARGS is for its self-signed servatrice.
BASE = os.environ.get("BOT_BASE") or f"http://127.0.0.1:{PORT}"


def tunnel(up=True):
    if os.environ.get("BOT_BASE"):
        return
    check = subprocess.run(["ssh", "-S", SSH_CTL, "-O", "check" if up else "exit", "x"], capture_output=True)
    if up and check.returncode:
        subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-f", "-M", "-S", SSH_CTL, "-N",
                        "-L", f"{PORT}:127.0.0.1:8080", "root@10.1.1.218"], check=True)


def take_order(ctx, page, helpers):
    """What an admin asked for on the portal's Bots page: sit down in that game with that deck."""
    if page.get_by_role("button", name="Leave game").count():
        return  # still at a table; the order waits
    r = ctx.request.post(BASE + "/api/bot/order", data={}, headers={"x-authentik-username": USER})
    order = r.ok and r.json()["order"]
    if order:
        print(f"order: {order}", flush=True)
        helpers.login()
        helpers.join_game(order["game"])
        helpers.choose_deck(order["deck"])
        helpers.ready()
        print("seated", flush=True)


def serve():
    from playwright.sync_api import sync_playwright
    sys.path.insert(0, HERE)
    import helpers
    tunnel()
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    with sync_playwright() as p:
        args = os.environ.get("BOT_CHROMIUM_ARGS", "")
        browser = p.chromium.launch(args=shlex.split(args))
        ctx = browser.new_context(viewport={"width": 1600, "height": 900}, ignore_https_errors=bool(args))
        # The header goes to the portal only; on every request it breaks the CORS of third-party fonts.
        ctx.route(BASE + "/**", lambda r: r.continue_(headers={**r.request.headers, "x-authentik-username": USER}))
        page = ctx.new_page()
        ns = {k: v for k, v in vars(helpers).items() if not k.startswith("_")}
        helpers.init(page, BASE, HERE, USER)
        ns["page"] = page
        old = os.umask(0o077)  # the socket runs code: owner only
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(SOCK)
        os.umask(old)
        srv.listen()
        print("ready", flush=True)
        ns["_stop"] = False
        asked = 0
        while not ns["_stop"]:
            if not select.select([srv], [], [], 0)[0]:
                page.wait_for_timeout(200)  # keeps Playwright's route handler and events running while idle
                if time.time() - asked > 5:
                    asked = time.time()
                    try:
                        take_order(ctx, page, helpers)
                    except Exception:
                        traceback.print_exc(limit=-3)
                continue
            conn, _ = srv.accept()
            with conn:
                code = conn.makefile("r").read()
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    try:
                        if code.strip() == "quit":
                            ns["_stop"] = True
                        else:
                            try:
                                r = eval(compile(code, "<send>", "eval"), ns)
                                if r is not None:
                                    print(r)
                            except SyntaxError:
                                exec(code, ns)
                    except Exception:
                        traceback.print_exc(limit=-3, file=out)
                with contextlib.suppress(OSError):
                    conn.sendall(out.getvalue().encode())
        browser.close()
    os.unlink(SOCK)
    tunnel(False)


def send(code):
    c = socket.socket(socket.AF_UNIX)
    c.connect(SOCK)
    c.sendall(code.encode())
    c.shutdown(socket.SHUT_WR)
    sys.stdout.write(c.makefile("r").read())


if __name__ == "__main__":
    if sys.argv[1:2] == ["serve"]:
        serve()
    elif sys.argv[1:2] == ["send"]:
        send(sys.argv[2] if len(sys.argv) > 2 else sys.stdin.read())
    else:
        sys.exit("usage: bot.py serve | send '<python>' | send quit")
