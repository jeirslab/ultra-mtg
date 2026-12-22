// Sign-in for the ultra-mtg Claude Code plugin (LAB-17): Authentik device code, kept tokens, and the player's
// AI seat (a second Cockatrice account the portal makes for them, /plugin/seat). No dependencies: Node 18+.
import { chmodSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

export const CONFIG = {
  auth: (process.env.ULTRA_MTG_AUTH || "https://auth.jeirslab.xyz").replace(/\/$/, ""),
  portal: (process.env.ULTRA_MTG_PORTAL || "https://ultra-mtg.jeirslab.xyz").replace(/\/$/, ""),
  clientId: process.env.ULTRA_MTG_CLIENT || "ultra-mtg-cli",
  file: process.env.ULTRA_MTG_FILE
    || join(process.env.XDG_CONFIG_HOME || process.env.APPDATA || join(homedir(), ".config"), "ultra-mtg", "plugin.json"),
};
const SCOPES = "openid profile groups offline_access";
const DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code";

export class AccountError extends Error {}

export function load(cfg = CONFIG) {
  try { return JSON.parse(readFileSync(cfg.file, "utf8")); } catch { return null; }
}

function save(state, cfg = CONFIG) {
  mkdirSync(dirname(cfg.file), { recursive: true, mode: 0o700 });
  writeFileSync(cfg.file, JSON.stringify(state, null, 2), { mode: 0o600 });
  chmodSync(cfg.file, 0o600); // the seat's password and the refresh token are in it
}

export function logout(cfg = CONFIG) { rmSync(cfg.file, { force: true }); }

async function form(url, data, http = fetch) {
  const r = await http(url, { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" },
                              body: new URLSearchParams(data).toString() });
  let body = {};
  try { body = await r.json(); } catch { /* not JSON */ }
  return { status: r.status, body };
}

// Step 1: a code for the player to approve in their browser.
export async function startDevice(cfg = CONFIG, http = fetch) {
  const { status, body } = await form(`${cfg.auth}/application/o/device/`, { client_id: cfg.clientId, scope: SCOPES }, http);
  if (status !== 200) throw new AccountError(`Authentik refused the sign-in (${status}): ${body.error || "no answer"}`);
  return { url: body.verification_uri_complete || body.verification_uri, code: body.user_code,
           deviceCode: body.device_code, interval: body.interval || 5, expiresIn: body.expires_in || 600 };
}

// Step 2: wait for the approval, keep the tokens, then get the AI seat from the portal.
export async function finishDevice(d, cfg = CONFIG, http = fetch, sleep = (s) => new Promise((r) => setTimeout(r, s * 1000))) {
  let interval = d.interval;
  for (const end = Date.now() + d.expiresIn * 1000; Date.now() < end;) {
    await sleep(interval);
    const { status, body } = await form(`${cfg.auth}/application/o/token/`,
                                        { client_id: cfg.clientId, grant_type: DEVICE_GRANT, device_code: d.deviceCode }, http);
    if (status === 200) {
      keepTokens(body, null, cfg);
      return seat(cfg, http);
    }
    if (body.error === "slow_down") interval += 5;
    else if (body.error !== "authorization_pending") throw new AccountError(`Sign-in refused: ${body.error || status}`);
  }
  throw new AccountError("The code expired before it was approved. Start the login again.");
}

function keepTokens(t, old, cfg) {
  save({ ...(old || {}), accessToken: t.access_token, refreshToken: t.refresh_token || old?.refreshToken,
         expiresAt: Date.now() + (t.expires_in || 300) * 1000 }, cfg);
}

// A live access token, refreshed when it is about to run out.
async function access(cfg, http, force = false) {
  const s = load(cfg);
  if (!s?.accessToken) throw new AccountError("Not signed in: run the ultra-mtg login first.");
  if (!force && s.expiresAt - 60_000 > Date.now()) return s.accessToken;
  const { status, body } = await form(`${cfg.auth}/application/o/token/`,
                                      { client_id: cfg.clientId, grant_type: "refresh_token", refresh_token: s.refreshToken || "" }, http);
  if (status !== 200) throw new AccountError("The sign-in has expired: run the ultra-mtg login again.");
  keepTokens(body, s, cfg);
  return body.access_token;
}

async function portal(cfg, http, method, path) {
  for (const force of [false, true]) {
    const r = await http(`${cfg.portal}${path}`, { method, headers: { Authorization: `Bearer ${await access(cfg, http, force)}` } });
    let body = {};
    try { body = await r.json(); } catch { /* not JSON */ }
    if (r.status === 401 && !force) continue; // a token Authentik already dropped: refresh once
    if (r.status !== 200) throw new AccountError(body.error || `The portal answered ${r.status}.`);
    return body;
  }
}

// Make (first time) or re-key the player's AI seat; the password is kept only in the plugin's file.
export async function seat(cfg = CONFIG, http = fetch) {
  const out = await portal(cfg, http, "POST", "/plugin/seat");
  const { password, ...rest } = out;
  save({ ...load(cfg), seat: { name: out.seat, password, server: out.server } }, cfg);
  return rest;
}

export async function whoami(cfg = CONFIG, http = fetch) {
  return portal(cfg, http, "GET", "/plugin/whoami");
}
