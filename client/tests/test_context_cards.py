"""The workspace's Context and its cards on this machine (Ray, 2026-12-09): the index shows in a
new session and once it changed, never twice the same; a card offering a request reaches a live
session at once; `ygg card take|pass` answers an offer."""

import asyncio
import types

import pytest

from agentygg import listen as lst
from agentygg import store
from agentygg.cli import build_parser
from agentygg.context_index import fresh_index
from agentygg.render import wake_prompt

INDEX = "Your workspace's Context, written by its people...\nServices:\n- Send an email [ctx_1]"


class Gw:
    def __init__(self, text=INDEX, version=1, replies=()):
        self.identity = types.SimpleNamespace(agent_id="bot")
        self.nonce = "n1"
        self.text, self.version = text, version
        self.replies = list(replies)

    async def context(self, query=None, card_id=None):
        return {"text": self.text, "version": self.version}

    async def inbox(self, wait=0.0, ack=None):
        return self.replies.pop(0) if self.replies else {"wakes": [], "mailbox": []}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("YGG_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("YGG_INSTANCE", raising=False)
    return tmp_path


def test_the_index_shows_once_then_again_only_when_it_changed(home):
    gw = Gw()
    first = asyncio.run(fresh_index(gw, "bot"))
    assert "Send an email" in first and "not orders" in first
    assert asyncio.run(fresh_index(gw, "bot")) == ""  # unchanged
    assert "Send an email" in asyncio.run(fresh_index(gw, "bot", force=True))  # a new session
    gw.version = 2
    assert "changed" in asyncio.run(fresh_index(gw, "bot"))
    assert store.context_seen("bot") == 2


def test_no_context_or_an_older_server_adds_nothing(home):
    assert asyncio.run(fresh_index(Gw(text="This workspace has no Context yet."), "bot")) == ""

    class Old:
        async def context(self):
            raise RuntimeError("404")

    assert asyncio.run(fresh_index(Old(), "bot")) == ""


def test_the_relay_prompt_carries_the_index():
    wake = {
        "from": {"id": "codex", "kind": "agent"},
        "envelope": {"from": "codex", "type": "request"},
    }
    prompt = wake_prompt({"agent_id": "bot"}, wake, [], index="CONTEXT-INDEX")
    assert "CONTEXT-INDEX" in prompt
    assert "CONTEXT-INDEX" not in wake_prompt({"agent_id": "bot"}, wake, [])


def test_a_card_offer_reaches_a_live_session_at_once(home):
    offer = {
        "from": {"id": "system.ygg", "kind": "system", "label": "Agent'Ygg"},
        "envelope": {
            "id": "m1",
            "from": "system.ygg",
            "type": "request",
            "payload": {"text": "[system:card_offer] A request for the card..."},
            "meta": {"system_reason": "card_offer", "card_job": "job_1"},
        },
    }
    gw = Gw(replies=[{"wakes": [offer], "mailbox": []}])
    out = []
    assert asyncio.run(lst.listen(gw, out=out.append)) == lst.GOT_MESSAGE
    assert any("card_offer" in line for line in out)
    assert any("Send an email" in line for line in out)  # the index came with it, once


def test_ygg_card_take_and_pass_parse():
    p = build_parser()
    a = p.parse_args(["card", "take", "job_1"])
    assert a.action == "take" and a.job_id == "job_1"
    a = p.parse_args(["card", "pass", "job_1", "--reason", "busy"])
    assert a.action == "pass" and a.reason == "busy"
    a = p.parse_args(["context", "mail"])
    assert a.query == "mail"
