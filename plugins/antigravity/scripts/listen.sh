#!/bin/sh
# Agent'Ygg plugin for Antigravity, at the start of a conversation and of each turn: make sure
# a listener sends this folder's Agent'Ygg messages into the conversation (`ygg listen
# --antigravity` starts one in the background, once per conversation, and returns at once).
# The later model calls of a turn skip it. It always answers "{}" and exits 0.
[ -n "${YGG_RELAY:-}" ] && { echo '{}'; exit 0; }  # a turn the relay started
IN="$(cat)"
if printf '%s' "$IN" | grep -Eq '"invocationNum": *[1-9]'; then echo '{}'; exit 0; fi
YGG="$(command -v ygg 2>/dev/null || true)"
[ -z "$YGG" ] && [ -x "$HOME/.local/bin/ygg" ] && YGG="$HOME/.local/bin/ygg"
[ -z "$YGG" ] && { echo '{}'; exit 0; }
printf '%s' "$IN" | "$YGG" listen --antigravity 2>/dev/null || echo '{}'
