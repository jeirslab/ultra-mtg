#!/bin/sh
# BOT=ultra-bot-2 ./start.sh ; PW is how to run a Python that has Playwright.
cd "$(dirname "$0")"
log="${BOT:-ultra-bot}.log"
nohup ${PW:-$HOME/nexus/.claude-home/skills/playwright/scripts/pw run} "$PWD/bot.py" serve >"$log" 2>&1 &
for i in $(seq 60); do command grep -q '^ready' "$log" 2>/dev/null && { echo "ready: ${BOT:-ultra-bot}"; exit 0; }; sleep 1; done
cat "$log"; exit 1
