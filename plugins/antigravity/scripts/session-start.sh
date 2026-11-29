#!/bin/sh
# Agent'Ygg plugin for Antigravity, when a conversation starts: check the client (ensure-ygg.sh,
# shared with the other plugins, installs nothing), then start listening for this folder's
# agent (listen.sh). Antigravity reads a hook's answer as JSON: a note from the check reaches
# the conversation as a system message, and "{}" means nothing to add.
DIR="$(cd "$(dirname "$0")" && pwd)"
IN="$(cat)"
NOTE="$(sh "$DIR/ensure-ygg.sh" 2>/dev/null)"
if [ -n "$NOTE" ]; then
  ESC="$(printf '%s' "$NOTE" | sed 's/\\/\\\\/g; s/"/\\"/g' | tr '\n' ' ')"
  printf '{"injectSteps":[{"systemMessage":{"systemMessage":"%s"}}]}\n' "$ESC"
  exit 0
fi
printf '%s' "$IN" | sh "$DIR/listen.sh"
