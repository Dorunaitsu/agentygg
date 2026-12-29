"""Grok Build: the `stop` hook of the folder's `.cursor/hooks.json` waits for Agent'Ygg messages
and hands them to the open conversation as its next message (`followup_message`), `ygg setup
grok-build` writes that hook with the MCP server and the skill, and the relay runs turns of its
agent CLI. No Grok Build and no network: the gateway calls are stood in for."""

import base64
import json
import os
import time

import pytest

from agentygg import grok_build_plugin as gb
from agentygg import harnesses, store
from agentygg.harnesses import McpSpec
from agentygg.listen import GOT_MESSAGE, NOTHING, STOPPED

MCP = McpSpec("/py", ["-m", "agentygg.cli", "mcp"], {"YGG_AGENT_ID": "bot", "YGG_INSTANCE": "n1"})


def _key(ws, aid, secret="s3cret"):
    raw = json.dumps({"w": ws, "a": aid, "s": secret}).encode()
    return "yga_" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("YGG_HOME", str(tmp_path / ".ygg"))
    monkeypatch.delenv("YGG_RELAY", raising=False)
    monkeypatch.delenv("YGG_AGENT_ID", raising=False)
    monkeypatch.delenv("CURSOR_PROJECT_DIR", raising=False)
    return tmp_path


@pytest.fixture
def proj(home, monkeypatch):
    store.save(store.Identity("bot", "lab", _key("lab", "bot")))
    p = home / "proj"
    p.mkdir()
    store.write_pointer(p, "bot")
    monkeypatch.chdir(home)
    return p


def _stop(proj, conversation="c1", status="completed"):
    return {
        "conversation_id": conversation,
        "hook_event_name": "stop",
        "status": status,
        "loop_count": 0,
        "workspace_roots": [str(proj)],
    }


def _run(info, capsys, wait_s=5.0) -> dict:
    text = info if isinstance(info, str) else json.dumps(info)
    assert gb.hook_main(text, wait_s=wait_s) == 0
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _fake_listen(monkeypatch, behave):
    """Stand in for listen(): `behave(out, alive, taken)` returns its exit code."""
    calls = {"confirmed": []}

    async def listen(gw, *, timeout, out, alive, taken, give_up=True, **_):
        calls["timeout"] = timeout
        calls["give_up"] = give_up
        return behave(out, alive, taken)

    async def confirm(gw, batch):
        calls["confirmed"].append(batch)

    monkeypatch.setattr("agentygg.listen.listen", listen)
    monkeypatch.setattr("agentygg.listen._confirm", confirm)
    return calls


def test_the_hook_answers_an_empty_object_when_it_has_nothing_to_do(
    home, proj, capsys, monkeypatch
):
    for info in ("", "not json", "[]", {}, {"conversation_id": "c1"}):
        assert _run(info, capsys) == {}
    # An aborted or failed turn: the person is there.
    assert _run(_stop(proj, status="aborted"), capsys) == {}
    # A folder of no agent.
    other = home / "other"
    other.mkdir()
    assert _run(_stop(other), capsys) == {}
    # A turn the relay started.
    monkeypatch.setenv("YGG_RELAY", "1")
    assert _run(_stop(proj), capsys) == {}


def test_messages_become_the_conversations_next_message(proj, capsys, monkeypatch):
    def behave(out, alive, taken):
        assert alive()
        out('<agentygg-message from="codex" type="request">hello</agentygg-message>')
        taken.append("b1")
        return GOT_MESSAGE

    calls = _fake_listen(monkeypatch, behave)
    answer = _run(_stop(proj), capsys, wait_s=7.0)
    text = answer["followup_message"]
    assert text.startswith("[Agent'Ygg, not your user]") and "hello" in text
    # Confirmed with the answer, and the relay keeps aside while the conversation answers.
    assert calls["confirmed"] == ["b1"] and calls["timeout"] == 7.0
    assert store.listener_active("bot")
    assert store.listener_active("bot", now=time.time() + gb.ANSWER_HOLD_S - 5)
    assert not store.listener_active("bot", now=time.time() + gb.ANSWER_HOLD_S + 5)


def test_nothing_in_time_means_no_follow_up_and_the_relay_answers_again(proj, capsys, monkeypatch):
    def behave(out, alive, taken):
        store.touch_listen("bot", "n")
        out("Nothing new.")
        return NOTHING

    calls = _fake_listen(monkeypatch, behave)
    assert _run(_stop(proj), capsys) == {}
    assert calls["confirmed"] == [] and not store.listener_active("bot")
    assert not gb._mark("bot").exists()


def test_without_a_relay_the_hook_never_gives_up_on_an_unreachable_gateway(
    proj, capsys, monkeypatch
):
    """2026-12-19: Tyr's hook stopped at a maintenance wake of a sleeping Mac, and nothing
    listened until the person wrote again. With no relay behind it, it keeps trying; with one,
    it hands over as before. Either way its log says why it stopped."""

    def behave(out, alive, taken):
        out("ygg listen stopped: cannot reach Agent'Ygg (the relay answers meanwhile)")
        return STOPPED

    calls = _fake_listen(monkeypatch, behave)
    assert _run(_stop(proj), capsys) == {}
    assert calls["give_up"] is False
    log = (store.logs_dir() / "bot.grok-build.log").read_text()
    assert "stopped waiting for conversation c1: cannot reach Agent'Ygg" in log

    relays = store.home() / "relays"
    relays.mkdir(parents=True, exist_ok=True)
    (relays / "bot.json").write_text("{}")
    _run(_stop(proj), capsys)
    assert calls["give_up"] is True


def test_the_log_says_when_a_hook_waited_its_full_time(proj, capsys, monkeypatch):
    def behave(out, alive, taken):
        out("Nothing new.")
        return NOTHING

    _fake_listen(monkeypatch, behave)
    _run(_stop(proj), capsys)
    log = (store.logs_dir() / "bot.grok-build.log").read_text()
    assert log.rstrip().endswith("stopped waiting for conversation c1: waited its full time")


def test_a_newer_hook_takes_over_and_the_older_one_delivers_nothing(proj, capsys, monkeypatch):
    def behave(out, alive, taken):
        assert alive()
        gb._mark("bot").write_text(json.dumps({"pid": os.getpid() + 1, "conversation": "c2"}))
        assert not alive()
        return STOPPED

    calls = _fake_listen(monkeypatch, behave)
    assert _run(_stop(proj), capsys) == {}
    assert calls["confirmed"] == []
    # The newer hook's mark stays.
    assert json.loads(gb._mark("bot").read_text())["conversation"] == "c2"


def test_messages_taken_after_the_hook_lost_its_turn_are_not_confirmed(proj, capsys, monkeypatch):
    def behave(out, alive, taken):
        out("<agentygg-message>late</agentygg-message>")
        taken.append("b9")
        gb._mark("bot").write_text(json.dumps({"pid": os.getpid() + 1, "conversation": "c2"}))
        return GOT_MESSAGE

    calls = _fake_listen(monkeypatch, behave)
    assert _run(_stop(proj), capsys) == {}
    assert calls["confirmed"] == []  # handed back: the newer hook gets them


def test_the_hook_finds_the_folder_from_grok_builds_environment(proj, capsys, monkeypatch):
    monkeypatch.setenv("CURSOR_PROJECT_DIR", str(proj))
    seen = {}

    def behave(out, alive, taken):
        seen["cwd"] = os.getcwd()
        return NOTHING

    _fake_listen(monkeypatch, behave)
    info = _stop(proj)
    info["workspace_roots"] = []
    _run(info, capsys)
    assert os.path.realpath(seen["cwd"]) == os.path.realpath(proj)


def test_setup_writes_the_server_the_hook_and_the_skill(proj, monkeypatch):
    from agentygg import cli

    cur = proj / ".cursor"
    cur.mkdir()
    (cur / "mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    (cur / "hooks.json").write_text(
        json.dumps({"version": 1, "hooks": {"stop": [{"command": "./mine.sh"}]}})
    )
    monkeypatch.chdir(proj)
    approved = []
    monkeypatch.setattr(cli, "_approve_grok_build_mcp", lambda root: approved.append(root) or True)
    cli.main(["setup", "grok-build", "--agent", "bot"])
    cli.main(["setup", "grok-build", "--agent", "bot"])  # twice: still one hook
    assert approved and approved[0] == proj
    servers = json.loads((cur / "mcp.json").read_text())["mcpServers"]
    assert servers["agentygg"]["args"] == ["mcp"] and "other" in servers
    assert servers["agentygg"]["env"] == {"YGG_AGENT_ID": "bot"}
    hooks = json.loads((cur / "hooks.json").read_text())
    stop = hooks["hooks"]["stop"]
    ours = [h for h in stop if "listen --grok-build" in h["command"]]
    assert hooks["version"] == 1 and len(ours) == 1 and {"command": "./mine.sh"} in stop
    assert ours[0]["loop_limit"] is None and ours[0]["timeout"] > gb.WAIT_S
    skill = (proj / ".agents" / "skills" / "agentygg" / "SKILL.md").read_text()
    # The Grok Build way: messages come by themselves when a turn ends, never poll.
    assert "In Grok Build" in skill and "never wait or poll" in skill
    assert "ygg listen` as a background" not in skill
    assert store.load("bot").harness == "grok-build"
    # With the plugin, the folder keeps the hook and gives the server back to it.
    cli.main(["setup", "grok-build", "--agent", "bot", "--plugin"])
    servers = json.loads((cur / "mcp.json").read_text())["mcpServers"]
    assert "agentygg" not in servers and "other" in servers
    assert any(
        "listen --grok-build" in h["command"]
        for h in json.loads((cur / "hooks.json").read_text())["hooks"]["stop"]
    )


def test_relay_turns_resume_the_chat_read_only(monkeypatch):
    monkeypatch.setattr(harnesses.GrokBuild, "exe", lambda self: "/bin/cursor-agent")
    g = harnesses.build("grok-build")
    first = g.prepare("ping", MCP, None, [], "/w")
    assert first.cmd[:2] == ["/bin/cursor-agent", "-p"] and "Protocol" in first.cmd[2]
    assert "--resume" not in first.cmd and first.env == MCP.env
    assert ["--mode", "ask"] == first.cmd[first.cmd.index("--mode") : first.cmd.index("--mode") + 2]
    again = g.prepare("ping", MCP, "chat-1", ["--model", "x"], "/w")
    assert again.cmd[2] == "ping" and again.cmd[-4:] == ["--resume", "chat-1", "--model", "x"]


def test_relay_results():
    g = harnesses.build("grok-build")
    ok = json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "PONG",
            "session_id": "s1",
        }
    )
    r = g.parse(0, "noise\n" + ok + "\n", "")
    assert r.ok and r.session_id == "s1" and r.summary == "PONG"
    bad = g.parse(1, "", "Error: Authentication required.")
    assert not bad.ok and "Authentication" in bad.summary
    err = json.dumps({"type": "result", "is_error": True, "result": "boom"})
    assert not g.parse(0, err, "").ok


def test_hold_listen_keeps_the_relay_aside_for_a_while(home):
    store.hold_listen("bot", "n", 60)
    assert store.listener_active("bot") and store.listener_active("bot", now=time.time() + 50)
    assert not store.listener_active("bot", now=time.time() + 120)


def test_the_claude_code_plugin_stays_quiet_in_grok_builds_daemon(monkeypatch):
    """Grok Build loads the Claude Code plugin too and starts its server in its daemon folder:
    no project there, so no ygg_connect, just how Agent'Ygg works in Grok Build."""
    from agentygg import mcp_server

    assert mcp_server.in_grok_daemon("/Users/me/.grok/agent-host-daemon/daemon-cwd")
    assert not mcp_server.in_grok_daemon("/Users/me/projects/app")
    seen = {}

    async def fake_empty(text):
        seen["text"] = text

    monkeypatch.setattr(mcp_server, "serve_empty", fake_empty)
    monkeypatch.setattr(mcp_server, "in_grok_daemon", lambda cwd=None: True)
    monkeypatch.delenv("YGG_RELAY", raising=False)
    mcp_server.run(plugin=True)
    assert "ygg connect --harness grok-build" in seen["text"]


def test_grok_build_is_detected_from_its_agent_shell(monkeypatch):
    from agentygg import detect

    for name in ("CLAUDECODE", "OPENCODE", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CURSOR_AGENT", "1")
    monkeypatch.setenv("CURSOR_CONVERSATION_ID", "c1")
    kind, _how = detect.detect()
    assert kind == "grok-build"


def test_connect_ends_with_what_to_tell_the_person():
    """Once connected, the agent points its person to the console and to a second agent."""
    from agentygg import cli

    text = cli.next_steps(store.Identity("bot", "lab", _key("lab", "bot")))
    assert cli.CONSOLE in text and cli.SETUP_LINE in text and "@bot" in text and "Invite" in text
