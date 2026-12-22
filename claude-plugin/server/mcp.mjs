// The plugin's MCP server (stdio, newline-delimited JSON-RPC), no dependencies. Tools: login, whoami, logout.
// Game tools (play the AI seat, advise from your own view, LAB-37) come next and use the same account.
import { createInterface } from "node:readline";
import { AccountError, finishDevice, load, logout, startDevice, whoami } from "./account.mjs";

let pending = null; // { url, code, done: Promise, result, error } while a login waits for approval

const TOOLS = [
  { name: "login",
    description: "Sign in to ultra-mtg with the player's Authentik account (device code). Returns a link and a code: "
      + "show both to the player, who approves in their browser. Then call whoami to see when it is done.",
    inputSchema: { type: "object", properties: {} } },
  { name: "whoami",
    description: "Who the plugin is signed in as: the player's Authentik user, their own Cockatrice account and the "
      + "AI seat (the Cockatrice account Claude plays as). Says so when a login is still waiting for approval.",
    inputSchema: { type: "object", properties: {} } },
  { name: "logout",
    description: "Forget the sign-in and the AI seat's password on this machine.",
    inputSchema: { type: "object", properties: {} } },
];

async function call(name) {
  if (name === "login") {
    if (pending && !pending.result && !pending.error) return { ...pick(pending), note: "Already waiting for this code." };
    const d = await startDevice();
    pending = { url: d.url, code: d.code };
    pending.done = finishDevice(d).then((r) => { pending.result = r; }, (e) => { pending.error = e; });
    return { ...pick(pending), note: "Open the link, sign in if asked, and approve the code. Then call whoami." };
  }
  if (name === "whoami") {
    if (pending?.error) { const e = pending.error; pending = null; throw e; }
    if (pending && !pending.result) return { waiting: true, ...pick(pending), note: "Not approved yet." };
    pending = null;
    if (!load()?.accessToken) return { signedIn: false, note: "Not signed in: call login." };
    return { signedIn: true, ...(await whoami()) };
  }
  if (name === "logout") { pending = null; logout(); return { signedIn: false }; }
  throw new AccountError(`No tool ${name}.`);
}

const pick = (p) => ({ url: p.url, code: p.code });

function reply(msg) { process.stdout.write(JSON.stringify(msg) + "\n"); }

async function handle(msg) {
  const { id, method, params } = msg;
  if (id === undefined) return; // a notification
  try {
    if (method === "initialize") {
      return reply({ jsonrpc: "2.0", id, result: {
        protocolVersion: params?.protocolVersion || "2025-06-18",
        capabilities: { tools: {} },
        serverInfo: { name: "ultra-mtg", version: "0.1.0" } } });
    }
    if (method === "ping") return reply({ jsonrpc: "2.0", id, result: {} });
    if (method === "tools/list") return reply({ jsonrpc: "2.0", id, result: { tools: TOOLS } });
    if (method === "tools/call") {
      try {
        const out = await call(params?.name);
        return reply({ jsonrpc: "2.0", id, result: { content: [{ type: "text", text: JSON.stringify(out, null, 2) }] } });
      } catch (e) {
        return reply({ jsonrpc: "2.0", id, result: { isError: true, content: [{ type: "text", text: String(e.message || e) }] } });
      }
    }
    reply({ jsonrpc: "2.0", id, error: { code: -32601, message: `Method not found: ${method}` } });
  } catch (e) {
    reply({ jsonrpc: "2.0", id, error: { code: -32603, message: String(e.message || e) } });
  }
}

createInterface({ input: process.stdin }).on("line", (line) => {
  if (!line.trim()) return;
  let msg;
  try { msg = JSON.parse(line); } catch { return reply({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } }); }
  handle(msg);
});
