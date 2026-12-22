---
name: login
description: Sign in to ultra-mtg (the friends' Cockatrice server) so Claude can play there. Use when the player asks to log in, connect or set up ultra-mtg, or when an ultra-mtg tool says it is not signed in.
---

1. Call the `login` tool of the ultra-mtg MCP server. It returns a `url` and a `code`.
2. Show the player both, as a clickable link and the code on its own line. Tell them to open it, sign in with their
   ultra-mtg account if asked, and approve the code. An account that is still waiting for the owner's approval
   cannot sign in yet; say so if the approval page refuses them.
3. Ask them to say when they have approved it, then call `whoami`. While it says `waiting`, they have not approved
   yet. When it says `signedIn`, tell them who they are signed in as, their own Cockatrice account (if any) and
   the AI seat: the Cockatrice account Claude plays as, which they can invite to a game.

A 403 means the account is not in the group that may play; the server's owner adds it. Do not print the contents
of the plugin's saved file: it holds the AI seat's password.
