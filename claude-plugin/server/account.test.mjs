// node --test: the sign-in against a fake Authentik and portal, and the MCP server's handshake.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { finishDevice, load, startDevice, whoami } from "./account.mjs";

const cfg = () => ({ auth: "https://auth.test", portal: "https://portal.test", clientId: "cli",
                     file: join(mkdtempSync(join(tmpdir(), "umtg-")), "plugin.json") });
const json = (status, body) => ({ status, json: async () => body });

function fakeServers() {
  const seen = [];
  let polls = 0, tokenN = 0, rejectToken = null;
  const http = async (url, opts) => {
    const body = Object.fromEntries(new URLSearchParams(opts.body || ""));
    seen.push({ url, method: opts.method, body, auth: opts.headers?.Authorization });
    if (url.endsWith("/application/o/device/")) {
      assert.equal(body.scope, "openid profile groups offline_access");
      return json(200, { device_code: "dc", user_code: "ABCD-EFGH", verification_uri: "https://auth.test/device", interval: 1, expires_in: 60 });
    }
    if (url.endsWith("/application/o/token/")) {
      if (body.grant_type.endsWith("device_code") && polls++ < 2) return json(400, { error: "authorization_pending" });
      tokenN += 1;
      return json(200, { access_token: `at${tokenN}`, refresh_token: `rt${tokenN}`, expires_in: 300 });
    }
    if (url === "https://portal.test/plugin/seat" || url === "https://portal.test/plugin/whoami") {
      if (opts.headers.Authorization === `Bearer ${rejectToken}`) return json(401, { error: "expired" });
      const me = { user: "alice", name: "Alice", cockatrice: "Ally", seat: "Ally-ai", server: { host: "play.test", port: 443 } };
      return json(200, opts.method === "POST" ? { ...me, password: "s3cret" } : me);
    }
    return json(404, {});
  };
  return { http, seen, reject: (t) => { rejectToken = t; } };
}

test("device login keeps the tokens and the AI seat, private to the user", async () => {
  const c = cfg(), f = fakeServers();
  const d = await startDevice(c, f.http);
  assert.deepEqual([d.url, d.code], ["https://auth.test/device", "ABCD-EFGH"]);
  const me = await finishDevice(d, c, f.http, async () => {});
  assert.equal(me.seat, "Ally-ai");
  assert.equal(me.password, undefined, "the password is not handed back to the caller");
  const s = load(c);
  assert.deepEqual(s.seat, { name: "Ally-ai", password: "s3cret", server: { host: "play.test", port: 443 } });
  assert.equal(s.accessToken, "at1");
  assert.equal(statSync(c.file).mode & 0o777, 0o600);
  assert.equal(f.seen.find((x) => x.url.endsWith("/plugin/seat")).auth, "Bearer at1");
});

test("a token the portal refuses is refreshed once", async () => {
  const c = cfg(), f = fakeServers();
  await finishDevice(await startDevice(c, f.http), c, f.http, async () => {});
  f.reject("at1");
  assert.equal((await whoami(c, f.http)).user, "alice");
  assert.equal(load(c).accessToken, "at2");
  assert.equal(load(c).seat.password, "s3cret", "a refresh keeps the seat");
});

test("the MCP server answers initialize and lists its tools", async () => {
  const p = spawn(process.execPath, [new URL("./mcp.mjs", import.meta.url).pathname],
                  { env: { ...process.env, ULTRA_MTG_FILE: cfg().file } });
  const lines = [];
  p.stdout.on("data", (b) => lines.push(...b.toString().split("\n").filter(Boolean)));
  const send = (m) => p.stdin.write(JSON.stringify(m) + "\n");
  send({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "0" } } });
  send({ jsonrpc: "2.0", method: "notifications/initialized" });
  send({ jsonrpc: "2.0", id: 2, method: "tools/list" });
  send({ jsonrpc: "2.0", id: 3, method: "tools/call", params: { name: "whoami", arguments: {} } });
  for (let i = 0; i < 50 && lines.length < 3; i++) await new Promise((r) => setTimeout(r, 50));
  p.kill();
  const [init, list, who] = lines.map((l) => JSON.parse(l));
  assert.equal(init.result.serverInfo.name, "ultra-mtg");
  assert.deepEqual(list.result.tools.map((t) => t.name), ["login", "whoami", "logout"]);
  assert.match(who.result.content[0].text, /Not signed in/);
});
