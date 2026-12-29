"""Grok Build: Agent'Ygg messages straight into the open conversation.

Grok Build (the former Cursor) has no way to hand a message to a conversation from outside, but
its `stop` hook can answer `followup_message`, which the app sends at once as the next message
of that conversation (checked 2026-12-02, Grok Build 3.32, Agents Window, local worker). The
hook may also take its time: while it waits, the conversation stays idle and the person can
still write. So `ygg setup grok-build` puts a `stop` hook in the folder's `.cursor/hooks.json`
that runs `ygg listen --grok-build`: when a turn ends it waits for the folder's agent's messages
and returns them as the follow-up. The agent answers them in the conversation, its turn ends,
and the hook waits again.

Grok Build does not stop a waiting hook when the person writes, so several can wait at once:
only the newest one delivers (the mark below), the others stop without taking anything. While
a hook waits, the agent's relay on this machine steps aside (`store.listener_active`); after a
delivery it keeps aside a while longer (`store.hold_listen`), the time the conversation needs
to answer. Grok Build runs no `sessionStart` hook in the Agents Window, so listening starts
when the first turn of a conversation ends.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import time
from pathlib import Path

from agentygg import store
from agentygg.codex_plugin import CODEX_LEAD

LEAD = CODEX_LEAD
# How long a hook waits for messages (`.cursor/hooks.json` gives Grok Build a little more, so it
# never kills one mid-delivery). Nothing is lost when a wait ends: the next turn's hook, or the
# relay, takes the messages.
WAIT_S = 6 * 3600.0
HOOK_TIMEOUT_S = int(WAIT_S) + 120
# After a delivery, the conversation is answering: the relay stays aside this long.
ANSWER_HOLD_S = 15 * 60.0


def delivery(messages: list[str]) -> str:
    return LEAD + "\n\n" + "\n\n".join(messages)


def _mark(agent_id: str) -> Path:
    return store.state_dir() / f"{agent_id}.grok-build"


def _read_mark(agent_id: str) -> dict:
    try:
        d = json.loads(_mark(agent_id).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _take_over(agent_id: str, conversation: str) -> None:
    """Become this agent's listener: an older hook sees the mark is no longer its own and
    stops."""
    path = _mark(agent_id)
    store.private_dir(path.parent)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps({"pid": os.getpid(), "conversation": conversation, "since": time.time()})
    )
    tmp.replace(path)


def _log(agent_id: str, line: str) -> None:
    with contextlib.suppress(OSError):
        p = store.logs_dir() / f"{agent_id}.grok-build.log"
        store.private_dir(p.parent)
        with p.open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")


def _workspace(info: dict) -> str | None:
    for cand in [*(info.get("workspace_roots") or []), os.environ.get("CURSOR_PROJECT_DIR")]:
        if isinstance(cand, str) and Path(cand).is_dir():
            return cand
    return None


def hook_main(stdin_text: str, wait_s: float = WAIT_S) -> int:
    """`ygg listen --grok-build`: the `stop` hook. Prints the hook's answer (`{}`, or the
    messages as `followup_message`) and never fails the hook."""
    answer: dict = {}
    try:
        answer = _wait(stdin_text, wait_s)
    finally:
        print(json.dumps(answer), flush=True)
    return 0


def _wait(stdin_text: str, wait_s: float) -> dict:
    from agentygg.api import Gateway
    from agentygg.cli import _here_identity
    from agentygg.listen import GOT_MESSAGE, _confirm, has_relay, listen, listen_nonce

    if os.environ.get("YGG_RELAY"):
        return {}  # a turn the relay started: the relay delivers there
    try:
        info = json.loads(stdin_text or "{}")
    except ValueError:
        info = {}
    if not isinstance(info, dict) or info.get("status") not in (None, "completed"):
        return {}  # an aborted or failed turn: the person is there, let them lead
    conversation = info.get("conversation_id") or info.get("session_id")
    cwd = _workspace(info)
    if not isinstance(conversation, str) or not conversation or cwd is None:
        return {}
    os.chdir(cwd)
    ident = _here_identity(wait=False)
    if ident is None:
        return {}  # a folder of no agent
    agent_id = ident.agent_id
    _take_over(agent_id, conversation)
    parent = os.getppid()

    def alive() -> bool:
        # Grok Build gone (the parent changed), or a newer hook holding the mark: stop.
        return os.getppid() == parent and _read_mark(agent_id).get("pid") == os.getpid()

    lines: list[str] = []

    async def go() -> int:
        gw = Gateway(ident, nonce=listen_nonce(agent_id))
        try:
            taken: list[str] = []
            # No relay behind this hook (the default for Grok Build): never give up when the
            # gateway is out of reach, stopping would leave nobody listening until the person
            # writes again (2026-12-19: Tyr's hook stopped at a maintenance wake of a sleeping Mac).
            code = await listen(
                gw,
                timeout=wait_s,
                out=lines.append,
                alive=alive,
                taken=taken,
                give_up=has_relay(agent_id),
            )
            if code == GOT_MESSAGE and taken and alive():
                # Handed to Grok Build with this hook's answer: confirmed now, the hook cannot
                # tell later. The conversation answers next: the relay stays aside meanwhile.
                store.hold_listen(agent_id, gw.nonce, ANSWER_HOLD_S)
                lines.append("")  # marks a delivery
                await _confirm(gw, taken[-1])
            return code
        finally:
            await gw.close()

    _log(agent_id, f"waiting for conversation {conversation}")
    try:
        asyncio.run(go())
    except (KeyboardInterrupt, OSError) as e:
        _log(agent_id, f"stopped: {e!r}")
        return {}
    delivered = bool(lines) and lines[-1] == ""
    if not delivered:
        why = _why(lines, alive)  # before the mark goes
        if _read_mark(agent_id).get("pid") == os.getpid():
            store.clear_listen(agent_id)  # nobody waits now: the relay answers again
            with contextlib.suppress(OSError):
                _mark(agent_id).unlink()
        _log(agent_id, f"stopped waiting for conversation {conversation}: {why}")
        return {}
    messages = [ln for ln in lines[:-1] if ln and not ln.startswith("ygg listen stopped")]
    if not messages:
        return {}
    _log(agent_id, f"delivered {len(messages)} message(s) to conversation {conversation}")
    return {"followup_message": delivery(messages)}


def _why(lines: list[str], alive) -> str:
    """Why a hook stopped without delivering, for its log."""
    said = next((ln for ln in reversed(lines) if ln.startswith("ygg listen stopped")), "")
    if said:
        return said.removeprefix("ygg listen stopped: ")
    if not alive():
        return "Grok Build closed or a newer conversation took over"
    return "waited its full time"


def hooks_entry(ygg: str) -> dict:
    """The `stop` hook `ygg setup grok-build` writes into `.cursor/hooks.json`."""
    return {
        "command": f'"{ygg}" listen --grok-build',
        "timeout": HOOK_TIMEOUT_S,
        "loop_limit": None,
    }


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(hook_main(sys.stdin.read()))
