"""The two switches of an agent on this machine (Ray, 2026-12-07), set from the tray icon or
`ygg agent pause`: "messages here" off and nothing reaches the agent on this machine (its relay
and its live session take nothing, the messages wait on the server); "relay" off and only the
background relay steps aside (an open session still gets its messages). Local only: the
console's switch is the one that stops an agent everywhere."""

import asyncio
import shutil
import types

import pytest

from agentygg import cli, store
from agentygg import listen as lst
from agentygg.relay import Relay


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("YGG_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("YGG_INSTANCE", raising=False)
    monkeypatch.setattr(lst, "_LAST_OK", {})
    return tmp_path


def test_switches_are_on_until_turned_off_and_kept_on_disk(home):
    assert not store.is_off("bot", "messages") and not store.is_off("bot", "relay")
    store.set_off("bot", "messages", True)
    assert store.is_off("bot", "messages") and not store.is_off("bot", "relay")
    store.set_off("bot", "messages", False)
    assert not store.is_off("bot", "messages")
    with pytest.raises(ValueError):
        store.set_off("bot", "everything", True)
    with pytest.raises(LookupError):
        store.set_off("../x", "relay", True)


def _relay(home):
    return Relay(store.Identity("bot", "lab", "yga_x"), home, command=["true"], listen_check_s=0.01)


@pytest.mark.parametrize("switch", ["messages", "relay"])
def test_the_relay_lets_go_of_the_stream_when_switched_off(home, switch):
    relay = _relay(home)

    async def stream():
        yield {"kind": "hello"}
        await asyncio.sleep(3600)

    relay.gw.stream = stream

    async def go():
        task = asyncio.create_task(relay._stream_once())
        await asyncio.sleep(0.05)
        assert not task.done()
        store.set_off("bot", switch, True)
        return await asyncio.wait_for(task, 1)

    assert asyncio.run(go()) is True  # stepped aside: the server keeps the messages


def test_a_live_session_takes_nothing_while_messages_are_off_here(home):
    class Gw:
        identity = types.SimpleNamespace(agent_id="bot")
        nonce = "n1"
        polls = 0

        async def inbox(self, wait=0.0, ack=None):
            Gw.polls += 1
            return {"wakes": [{"envelope": {"id": "m", "payload": {"text": "hi"}}}]}

    store.set_off("bot", "messages", True)
    out = []
    code = asyncio.run(lst.listen(Gw(), timeout=0.2, out=out.append, pause_check_s=0.01))
    assert code == lst.NOTHING and Gw.polls == 0  # nothing taken: it waits on the server
    store.set_off("bot", "relay", True)
    store.set_off("bot", "messages", False)
    assert asyncio.run(lst.listen(Gw(), out=out.append)) == lst.GOT_MESSAGE  # relay off only


def test_ygg_agent_pause_and_resume(home, capsys):
    store.save(store.Identity("bot", "lab", "yga_x"))
    cli.main(["agent", "pause", "--agent", "bot"])
    assert store.is_off("bot", "messages") and "paused" in capsys.readouterr().out
    cli.main(["agent", "resume", "--agent", "bot"])
    assert not store.is_off("bot", "messages")
    cli.main(["agent", "pause", "--agent", "bot", "--relay"])
    assert store.is_off("bot", "relay") and not store.is_off("bot", "messages")
    cli.main(["agent", "resume", "--agent", "bot", "--relay"])
    assert not store.is_off("bot", "relay")


def test_an_agent_s_folders_are_the_ones_this_machine_connected(home, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    store.write_pointer(a, "bot")
    store.write_pointer(b, "other")
    assert store.folders("bot") == [str(a.resolve())]
    shutil.rmtree(a)
    assert store.folders("bot") == []  # a folder gone is not offered


def test_a_relay_whose_client_was_reinstalled_under_it_restarts(home):
    """Antigravity's relay, 2026-12-07: the client reinstalled under it, each reconnection failed
    with FileNotFoundError, logged as "connection lost" every minute for hours."""
    from agentygg.relay import RestartRequested

    relay = _relay(home)

    async def stream():
        raise FileNotFoundError("lib/python3.12/site-packages/certifi/cacert.pem")
        yield  # pragma: no cover

    relay.gw.stream = stream
    with pytest.raises(RestartRequested):
        asyncio.run(asyncio.wait_for(relay._reader(), 2))


def test_a_restart_asked_while_the_relay_waits_happens_now(home):
    """Claudeo, 2026-12-07: a detached `ygg relay restart` landed after its turn, and the relay
    only restarted at the end of the next turn."""
    from agentygg.relay import RestartRequested

    relay = _relay(home)

    async def stream():
        yield {"kind": "hello"}
        await asyncio.sleep(3600)

    relay.gw.stream = stream

    async def go():
        task = asyncio.create_task(relay._stream_once())
        await asyncio.sleep(0.05)
        assert not task.done()
        store.request_restart("bot")
        return await asyncio.wait_for(task, 1)

    with pytest.raises(RestartRequested):
        asyncio.run(go())
    assert not store.restart_requested("bot")


def test_a_message_from_a_poll_already_waiting_when_paused_is_not_delivered(home):
    """2026-12-07, on Ray's Mac: paused while the long poll was waiting, the message it brought
    was delivered anyway. Now it is neither shown nor confirmed: the server puts it back."""

    class Gw:
        identity = types.SimpleNamespace(agent_id="bot")
        nonce = "n1"
        acks: list = []

        async def inbox(self, wait=0.0, ack=None):
            Gw.acks.append(ack)
            if len(Gw.acks) == 1:
                store.set_off("bot", "messages", True)  # switched off during this poll
                return {
                    "wakes": [{"envelope": {"id": "m", "payload": {"text": "PING-XYZ"}}}],
                    "batch": "b1",
                }
            return {"wakes": [], "batch": ""}

    out = []
    code = asyncio.run(lst.listen(Gw(), timeout=0.3, out=out.append, pause_check_s=0.01))
    assert code == lst.NOTHING and not any("PING-XYZ" in o for o in out)
    store.set_off("bot", "messages", False)
    # Until its first poll, however slow the machine (50 ms was not enough on a busy CI runner).
    asyncio.run(lst.listen(Gw(), timeout=10, out=out.append, alive=lambda: len(Gw.acks) < 2))
    assert Gw.acks[1] == ""  # b1 never confirmed: the server hands it over again
