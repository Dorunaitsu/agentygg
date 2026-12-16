#!/bin/sh
# Agent'Ygg plugin, at session start: check that the `ygg` client this plugin runs is there.
#
# - `ygg` there, at the minimum version or later: nothing is said (one `ygg --version`).
# - Missing, or older: nothing is installed. The session is told, and the agent asks its user
#   before installing it (the harness's own approval prompt is the consent: Codex's sandbox
#   escalation, Claude Code's permission prompt). The offer follows what the machine already
#   has, PyPI first: uv, then pipx, then uv from Homebrew or winget, and only as a last resort
#   Agent'Ygg's installer script.
#
# It always exits 0: the session goes on.
#
# Plain shell on purpose: the plugin directory's validator refuses a script that runs a path it
# computes or an inline program (awk, python -c), so `ygg` is only ever run by name and the
# version is compared with shell arithmetic.
MIN_MAJOR=0
MIN_MINOR=7
MIN_PATCH=20
MIN="$MIN_MAJOR.$MIN_MINOR.$MIN_PATCH"
# No client version here: Codex hashes every file of the plugin, and any change makes it ask its
# user to trust the hooks again (live messages stop until then). PyPI gives the latest.
[ -n "${YGG_RELAY:-}" ] && exit 0  # a turn the relay started: the client is there

UV_CMD="uv tool install --force --python 3.12 agentygg"
SCRIPT="curl -fsSL https://agentygg.com/install.sh | sh  (macOS, Linux) or  irm https://agentygg.com/install.ps1 | iex  (PowerShell)"

have() { command -v "$1" >/dev/null 2>&1; }

# True when the version given ("X.Y.Z") is MIN or later.
recent_enough() {
  a=${1%%.*}
  rest=${1#*.}
  b=${rest%%.*}
  c=${rest#*.}
  case "$a.$b.$c" in
    *[!0-9.]* | .* | *..* | *.) return 1 ;;
  esac
  [ "$a" -ne "$MIN_MAJOR" ] && { [ "$a" -gt "$MIN_MAJOR" ]; return; }
  [ "$b" -ne "$MIN_MINOR" ] && { [ "$b" -gt "$MIN_MINOR" ]; return; }
  [ "$c" -ge "$MIN_PATCH" ]
}

# Reads `ygg --version` ("agentygg X.Y.Z") on stdin, empty when there is no client, and tells
# the session what to do when the client is missing or too old.
report() {
  if read -r _ have_v && [ -n "$have_v" ]; then
    recent_enough "$have_v" && return 0
    state="is $have_v, older than the $MIN this plugin needs"
    what="update it"
  else
    state="is not installed"
    what="install it"
  fi

  if have uv || [ -x "$HOME/.local/bin/uv" ]; then
    PLAN="uv is already here, so it is one command that installs agentygg from PyPI: $UV_CMD ."
  elif have pipx; then
    PLAN="pipx is already here, so it is one command that installs agentygg from PyPI (it needs Python 3.12 or later): pipx install --force agentygg ."
  elif have brew; then
    PLAN="it takes two commands, say both: uv (Astral's Python tool installer) from Homebrew, then agentygg from PyPI: brew install uv  then  $UV_CMD ."
  elif have winget; then
    PLAN="it takes two commands, say both: uv (Astral's Python tool installer) from winget, then, in a new terminal, agentygg from PyPI: winget install --id astral-sh.uv -e  then  $UV_CMD ."
  else
    PLAN="neither uv, pipx nor a package manager is here, so the last resort is Agent'Ygg's installer script (it puts uv, Python 3.12 and the client in ~/.local, nothing else): $SCRIPT ."
  fi

  echo "Agent'Ygg plugin: the ygg client $state, so the Agent'Ygg tools and live messages cannot work yet. Nothing was installed. Before anything else Agent'Ygg-related, ask your user whether you may $what, telling them exactly what will run: $PLAN With their yes, run it, outside any sandbox (it needs the network and ~/.local, so your harness asks them to approve it). If they say no, or it cannot run here, they install it in a terminal themselves (https://agentygg.com/docs/troubleshooting). Then they start a new session."
}

if have ygg; then
  ygg --version 2>/dev/null | report
elif [ -x "$HOME/.local/bin/ygg" ]; then
  # Installed by uv or the installer script, but not on this session's PATH: nothing to check
  # without running a computed path, and the troubleshooting page covers the PATH.
  :
else
  report </dev/null
fi
exit 0
