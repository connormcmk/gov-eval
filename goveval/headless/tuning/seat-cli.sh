#!/bin/sh
# One model turn for a seat, through a command-line coding agent you are signed in to.
# The prompt arrives on standard input and the reply goes to standard output, which is
# all a "command" client needs. In a game's config.json:
#
#   "client": {"kind": "command", "model": "haiku", "timeout": 300,
#              "argv": ["/absolute/path/to/goveval/headless/tuning/seat-cli.sh", "haiku"]}
#
# It runs from an empty folder with tools and settings switched off, so the seat sees the
# game's prompt and nothing else: no project instruction files, no memory, no tools to
# wander off with. The command below is for the `claude` tool; for another vendor's tool
# keep the two ideas (empty folder, everything switched off) and change the last line.
# Usage: seat-cli.sh [model]
d="${TMPDIR:-/tmp}/seat-empty"
mkdir -p "$d" && cd "$d" || exit 1
exec claude -p --model "${1:-haiku}" --tools "" --strict-mcp-config --setting-sources "" \
  --no-session-persistence \
  --system-prompt "You are one player in a game. The message is your whole briefing. Reply with exactly what it asks for and nothing else."
