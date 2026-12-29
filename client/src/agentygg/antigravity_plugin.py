"""The Antigravity plugin's listener: Agent'Ygg messages straight into an open Antigravity
conversation.

Antigravity's hooks cannot wake a conversation, but the app's local hub (`agy --hub`, which the
desktop app runs) takes a message for any conversation it holds: `agy agentapi send-message
<conversation> <text>` runs a turn on it at once, and the person sees it live (checked
2026-11-29, agy 1.5.16, hub 2.36.0). So the plugin's `SessionStart` and `PreInvocation` hooks
run `ygg listen --antigravity`: it reads the conversation from the hook's input and, once per
conversation, starts a listener in the background (a hook must return within its timeout). The
listener follows the folder's agent for as long as the hub lives and sends each delivery into
that conversation.

One conversation listens per agent: the newest one. A conversation that starts (or is used
again) takes the messages over; the previous listener stops. While one listens, the agent's
relay on this machine steps aside (`store.listener_active`); when the app closes, the relay
answers again.

The `agy` CLI does the same since 1.6: an open CLI session serves its conversation on a local
port (`antigravity-cli/daemon/cli_<port>.json`, the hub's fields) and `agy agentapi
send-message` runs a turn there that the person sees live (checked 2026-12-19, agy 1.6.1, on an
`agy -continue` session). An older CLI writes no such file: there the relay answers in turns of
their own, as for any harness.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from agentygg import store
from agentygg.codex_plugin import CODEX_LEAD

# What leads each delivery: it reaches the agent as a user turn, so it says plainly that the
# person did not write it, and how to answer (the same words as in Codex).
LEAD = CODEX_LEAD
AGENTAPI_TIMEOUT_S = 60.0
# A delivery counts once the conversation's hub is still there this long after.
SETTLE_S = 1.0
HUB_POLL_S = 5.0


def hub_dirs() -> list[tuple[Path, str]]:
    """Where a hub says how to reach it: the app's `daemon/hub_<port>.json`, and an open `agy`
    CLI session's `daemon/cli_<port>.json`."""
    base = Path(os.environ.get("YGG_ANTIGRAVITY_HOME") or Path.home() / ".gemini")
    return [
        (base / "antigravity" / "daemon", "hub_*.json"),
        (base / "antigravity-ide" / "daemon", "hub_*.json"),
        (base / "antigravity-cli" / "daemon", "cli_*.json"),
    ]


def hubs() -> list[dict]:
    """The hubs that are running: their port, token and pid, newest file first."""
    found = []
    for d, pattern in hub_dirs():
        with contextlib.suppress(OSError):
            for f in sorted(d.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True):
                try:
                    data = json.loads(f.read_text())
                except (OSError, ValueError):
                    continue
                pid, port = data.get("pid"), data.get("httpPort")
                if isinstance(pid, int) and isinstance(port, int) and store.pid_alive(pid):
                    found.append({"pid": pid, "port": port, "token": data.get("csrfToken") or ""})
    return found


def hub_on(port: int) -> dict | None:
    return next((h for h in hubs() if h["port"] == port), None)


def agentapi(exe: str, hub: dict, *args: str) -> tuple[bool, dict | str]:
    """Run `agy agentapi <args>` against `hub`: (True, its answer) or (False, why)."""
    env = {
        **os.environ,
        "ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{hub['port']}",
        "ANTIGRAVITY_CSRF_TOKEN": hub["token"],
    }
    try:
        r = subprocess.run(
            [exe, "agentapi", *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=AGENTAPI_TIMEOUT_S,
            env=env,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    try:
        data = json.loads(r.stdout or "{}")
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if r.returncode != 0 or data.get("error"):
        return False, str(data.get("error") or r.stderr.strip() or r.stdout.strip())[-300:]
    return True, data


def owner_hub(exe: str, conversation: str) -> dict | None:
    """The running hub that holds `conversation`, if any."""
    for hub in hubs():
        ok, _ = agentapi(exe, hub, "get-conversation-metadata", conversation)
        if ok:
            return hub
    return None


def send_into(exe: str, hub: dict, conversation: str, text: str) -> tuple[bool, str]:
    """Hand `text` to the conversation: True when the hub took it."""
    ok, data = agentapi(exe, hub, "send-message", conversation, text)
    if not ok:
        return False, str(data)
    if not isinstance(data, dict) or "sendMessage" not in (data.get("response") or {}):
        return False, f"unexpected answer: {json.dumps(data)[:200]}"
    return True, ""


def delivery(messages: list[str]) -> str:
    return LEAD + "\n\n" + "\n\n".join(messages)


def _mark(agent_id: str) -> Path:
    return store.state_dir() / f"{agent_id}.antigravity"


def _read_mark(agent_id: str) -> dict:
    try:
        d = json.loads(_mark(agent_id).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _take_over(agent_id: str, conversation: str, port: int) -> None:
    """Become this agent's listener: a previous one sees the mark is no longer its own and
    stops."""
    path = _mark(agent_id)
    store.private_dir(path.parent)
    path.write_text(
        json.dumps(
            {"pid": os.getpid(), "conversation": conversation, "port": port, "since": time.time()}
        )
    )


def _listening(agent_id: str, conversation: str) -> bool:
    mark = _read_mark(agent_id)
    pid = mark.get("pid")
    return (
        mark.get("conversation") == conversation and isinstance(pid, int) and store.pid_alive(pid)
    )


def _log(agent_id: str, line: str) -> None:
    with contextlib.suppress(OSError):
        p = store.logs_dir() / f"{agent_id}.antigravity.log"
        store.private_dir(p.parent)
        with p.open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")


def _agy() -> str:
    from agentygg import harnesses

    return harnesses.Antigravity().exe()


def _spawn_follower(conversation: str, port: int, cwd: str) -> None:
    """The listener, in the background: the hook returns at once."""
    cmd = [sys.executable, "-m", "agentygg.cli", "listen", "--antigravity-follow", conversation]
    cmd += ["--hub-port", str(port)]
    kw: dict = {
        "cwd": cwd,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)  # noqa: S603 - our own interpreter and client


# Where the newest conversation runs, for the plugin's MCP server. The Antigravity app starts one
# server for all its conversations, in the plugin's folder, before any of them, and gives it no
# MCP roots (checked 2026-11-29): the folder the hooks saw last is its project, even from an
# earlier day (the app reopens on it).
WORKSPACE_FRESH_S = 7 * 24 * 3600.0


def _workspace_file() -> Path:
    return store.state_dir() / "antigravity-workspace.json"


def note_workspace(cwd: str, conversation: str) -> None:
    with contextlib.suppress(OSError):
        path = _workspace_file()
        store.private_dir(path.parent)
        path.write_text(json.dumps({"cwd": cwd, "conversation": conversation, "at": time.time()}))


def recent_workspace(max_age_s: float = WORKSPACE_FRESH_S) -> str | None:
    """The folder of the conversation the hooks saw last, if recent and still there."""
    try:
        data = json.loads(_workspace_file().read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or time.time() - float(data.get("at") or 0) > max_age_s:
        return None
    cwd = data.get("cwd")
    return cwd if isinstance(cwd, str) and Path(cwd).is_dir() else None


def hook_main(stdin_text: str) -> int:
    """`ygg listen --antigravity`: the plugin's `SessionStart` and `PreInvocation` hook. It
    prints the hook's answer (`{}`: nothing to add to the conversation) and never fails it."""
    try:
        _ensure(stdin_text)
    finally:
        print("{}", flush=True)
    return 0


def _ensure(stdin_text: str) -> None:
    from agentygg.cli import _here_identity

    if os.environ.get("YGG_RELAY"):
        return  # a turn the relay started: the relay delivers there
    try:
        info = json.loads(stdin_text or "{}")
    except ValueError:
        info = {}
    if not isinstance(info, dict):
        return
    conversation = info.get("conversationId") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
    if not isinstance(conversation, str) or not conversation:
        return
    cwd = info.get("cwd")
    if not (isinstance(cwd, str) and Path(cwd).is_dir()):
        paths = info.get("workspacePaths") or []
        cwd = paths[0] if paths and Path(str(paths[0])).is_dir() else None
    if not cwd:
        return
    note_workspace(cwd, conversation)
    os.chdir(cwd)
    ident = _here_identity(wait=False)
    if ident is None:
        return  # a folder of no agent: the next hook looks again
    if _listening(ident.agent_id, conversation):
        return
    try:
        exe = _agy()
    except FileNotFoundError as e:
        _log(ident.agent_id, f"no agy to deliver with: {e}")
        return
    hub = owner_hub(exe, conversation)
    if hub is None:
        # An app that is gone, or an `agy` CLI older than 1.6: the relay answers.
        _log(ident.agent_id, f"no running Antigravity app or CLI holds conversation {conversation}")
        return
    _spawn_follower(conversation, hub["port"], cwd)
    _log(ident.agent_id, f"started listening for conversation {conversation}")


class _Gone(Exception):
    pass


def follow_main(conversation: str, port: int) -> int:
    """`ygg listen --antigravity-follow`: follow this folder's agent and send each delivery into
    the conversation, while the hub lives and no newer conversation took over."""
    from agentygg.api import Gateway
    from agentygg.cli import _here_identity
    from agentygg.listen import follow, listen_nonce

    ident = _here_identity(wait=False)
    if ident is None:
        return 0
    agent_id = ident.agent_id
    try:
        exe = _agy()
    except FileNotFoundError:
        return 0
    _take_over(agent_id, conversation, port)
    checked = {"at": 0.0, "hub": hub_on(port)}

    def hub() -> dict | None:
        if time.monotonic() - checked["at"] > HUB_POLL_S:
            checked["at"], checked["hub"] = time.monotonic(), hub_on(port)
        return checked["hub"]

    def alive() -> bool:
        return _read_mark(agent_id).get("pid") == os.getpid() and hub() is not None

    def out(text: str) -> None:
        h = hub()
        if h is None:
            raise _Gone("the Antigravity app closed")
        ok, why = send_into(exe, h, conversation, text)
        if not ok:
            # The messages are taken: keep them in the (private) log, stop listening, and let
            # the relay answer what comes next.
            _log(agent_id, f"the hub refused a delivery for {conversation}: {why}\n{text}")
            raise _Gone(why)

    def _term(*_):
        raise KeyboardInterrupt

    with contextlib.suppress(ValueError, OSError):
        signal.signal(signal.SIGTERM, _term)  # stopped: clean up, so the relay answers at once
    _log(agent_id, f"listening for conversation {conversation} (hub {port})")

    async def go() -> int:
        gw = Gateway(ident, nonce=listen_nonce(agent_id))
        try:
            return await follow(gw, out=out, alive=alive, shape=delivery, settle_s=SETTLE_S)
        finally:
            await gw.close()

    try:
        asyncio.run(go())
    except (KeyboardInterrupt, _Gone) as e:
        if isinstance(e, _Gone):
            _log(agent_id, f"stopped: {e}")
    finally:
        store.clear_listen(agent_id)  # the relay answers again at once
        if _read_mark(agent_id).get("pid") == os.getpid():
            with contextlib.suppress(OSError):
                _mark(agent_id).unlink()
        _log(agent_id, f"stopped listening for conversation {conversation}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(hook_main(sys.stdin.read()))
