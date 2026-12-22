#!/usr/bin/env node
// The same sign-in from a terminal: node cli.mjs login | whoami | logout
import { AccountError, finishDevice, load, logout, startDevice, whoami } from "./account.mjs";

const cmd = process.argv[2];
try {
  if (cmd === "login") {
    const d = await startDevice();
    console.log(`Open ${d.url}\nand approve the code ${d.code}. Waiting...`);
    const me = await finishDevice(d);
    console.log(`Signed in as ${me.user}. Your AI seat is the Cockatrice account ${me.seat}.`);
  } else if (cmd === "whoami") {
    console.log(load()?.accessToken ? JSON.stringify(await whoami(), null, 2) : "Not signed in: node cli.mjs login");
  } else if (cmd === "logout") {
    logout();
    console.log("Signed out on this machine.");
  } else {
    console.log("usage: node cli.mjs login | whoami | logout");
    process.exitCode = 2;
  }
} catch (e) {
  console.error(e instanceof AccountError ? e.message : e);
  process.exitCode = 1;
}
