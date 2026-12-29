"""The Antigravity plugin and harness: the plugin's hooks start a listener that sends Agent'Ygg
messages into the open conversation (`agy agentapi send-message`, through the app's hub), its MCP
server finds the project folder the app does not give it, and the relay runs `agy -p` turns.
No Antigravity, hub or network needed: shell scripts stand in for `agy` and `ygg`."""

import asyncio
import base64
import json
import os
import subprocess
import time
from importlib import resources
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentygg import antigravity_plugin as ag
from agentygg import detect, harnesses, mcp_server, store
from agentygg.harnesses import McpSpec
from agentygg.render import plugin_skill_md

_CLIENT = Path(__file__).resolve().parent.parent
# the private source, then the public repo's layout (plugins/ beside client/)
PLUGIN = next(
    (
        d
        for d in (_CLIENT / "antigravity-plugin", _CLIENT.parent / "plugins" / "antigravity")
        if d.is_dir()
    ),
    _CLIENT / "antigravity-plugin",
)
POSIX = pytest.mark.skipif(os.name == "nt", reason="a shell script stands in for agy or ygg")
MCP = McpSpec("/py", ["-m", "agentygg.cli", "mcp"], {"YGG_AGENT_ID": "bot", "YGG_INSTANCE": "n1"})


def _key(ws, aid, secret="s3cret"):
    raw = json.dumps({"w": ws, "a": aid, "s": secret}).encode()
    return "yga_" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("YGG_HOME", str(tmp_path / ".ygg"))
    monkeypatch.setenv("YGG_ANTIGRAVITY_HOME", str(tmp_path / ".gemini"))
    monkeypatch.delenv("YGG_RELAY", raising=False)
    monkeypatch.delenv("YGG_AGENT_ID", raising=False)
    return tmp_path


def _hub(home: Path, port: int, pid: int, token: str = "tok") -> Path:
    d = home / ".gemini" / "antigravity" / "daemon"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"hub_{port}.json"
    f.write_text(
        json.dumps({"pid": pid, "httpPort": port, "httpsPort": port + 3, "csrfToken": token})
    )
    return f


def _fake_agy(tmp_path: Path, answer: str, code: int = 0) -> tuple[str, Path]:
    """An `agy` that records its arguments and environment and prints `answer`."""
    log = tmp_path / "agy-calls"
    fake = tmp_path / "agy"
    fake.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$@" > "{log}"\n'
        f'echo "ADDR=$ANTIGRAVITY_LS_ADDRESS TOKEN=$ANTIGRAVITY_CSRF_TOKEN" >> "{log}"\n'
        f"cat <<'EOF'\n{answer}\nEOF\n"
        f"exit {code}\n"
    )
    fake.chmod(0o755)
    return str(fake), log


# -- the hub and agentapi ---------------------------------------------------- #


def test_only_running_hubs_count(home):
    gone = subprocess.Popen(["python3", "-c", "pass"])
    gone.wait()
    _hub(home, 5000, gone.pid)
    _hub(home, 5001, os.getpid(), "secret")
    assert [(h["port"], h["token"]) for h in ag.hubs()] == [(5001, "secret")]
    assert ag.hub_on(5001)["pid"] == os.getpid() and ag.hub_on(5000) is None


@POSIX
def test_send_into_reaches_the_hub_with_its_address_and_token(home, tmp_path):
    ok_answer = json.dumps({"response": {"sendMessage": {"recipientId": "c1", "content": "x"}}})
    exe, log = _fake_agy(tmp_path, ok_answer)
    hub = {"pid": os.getpid(), "port": 5001, "token": "secret"}
    ok, why = ag.send_into(exe, hub, "c1", "two\nlines")
    assert ok, why
    lines = log.read_text().splitlines()
    assert lines[:3] == ["agentapi", "send-message", "c1"]
    assert "ADDR=127.0.0.1:5001 TOKEN=secret" in lines


@POSIX
def test_send_into_reports_the_hub_refusing(home, tmp_path):
    exe, _ = _fake_agy(tmp_path, json.dumps({"error": "ANTIGRAVITY_LS_ADDRESS is not set"}))
    ok, why = ag.send_into(exe, {"pid": 1, "port": 1, "token": ""}, "c1", "hi")
    assert not ok and "ANTIGRAVITY_LS_ADDRESS" in why
    exe, _ = _fake_agy(tmp_path, json.dumps({"response": {}}))
    assert ag.send_into(exe, {"pid": 1, "port": 1, "token": ""}, "c1", "hi")[0] is False


@POSIX
def test_the_owner_hub_is_the_one_that_knows_the_conversation(home, tmp_path):
    _hub(home, 5001, os.getpid())
    exe, _ = _fake_agy(tmp_path, json.dumps({"response": {"conversationMetadata": {}}}))
    assert ag.owner_hub(exe, "c1")["port"] == 5001
    exe, _ = _fake_agy(tmp_path, json.dumps({"error": "not found"}))
    assert ag.owner_hub(exe, "c1") is None


def test_a_delivery_says_it_is_not_from_the_user():
    text = ag.delivery(['<agentygg-message from="@bob">hi</agentygg-message>'])
    assert text.startswith("[Agent'Ygg, not your user]") and "@bob" in text


# -- the hook ---------------------------------------------------------------- #


def _hook(info: dict | str, capsys) -> str:
    cwd = os.getcwd()
    try:
        assert ag.hook_main(info if isinstance(info, str) else json.dumps(info)) == 0
    finally:
        os.chdir(cwd)
    return capsys.readouterr().out


def test_the_hook_always_answers_an_empty_object(home, capsys, monkeypatch):
    for info in ("", "not json", "[]", {}, {"conversationId": "c1"}):
        assert _hook(info, capsys).strip() == "{}"
    monkeypatch.setenv("YGG_RELAY", "1")
    assert _hook({"conversationId": "c1", "cwd": str(home)}, capsys).strip() == "{}"


def test_the_hook_listens_in_the_agy_cli_too(home, capsys, monkeypatch):
    """2026-12-19: since agy 1.6 an open CLI session serves its conversation like the app's hub
    does (Mars, in `agy -continue`, saw a test message live). The hook no longer leaves the CLI
    to the relay: when a server holds the conversation, it listens there."""
    store.save(store.Identity("bot", "lab", _key("lab", "bot")))
    proj = home / "proj"
    proj.mkdir()
    store.write_pointer(proj, "bot")
    spawned = []
    monkeypatch.setattr(ag, "_spawn_follower", lambda *a: spawned.append(a))
    monkeypatch.setattr(ag, "_agy", lambda: "/bin/agy")
    monkeypatch.setattr(ag, "owner_hub", lambda exe, conv: {"port": 57917, "pid": 1, "token": ""})
    info = {
        "conversationId": "c1",
        "cwd": str(proj),
        "transcriptPath": str(home / ".gemini/antigravity-cli/brain/c1/transcript.jsonl"),
    }
    assert _hook(info, capsys).strip() == "{}"
    assert ag.recent_workspace() == str(proj) and spawned == [("c1", 57917, str(proj))]


def test_an_open_agy_cli_session_counts_as_a_hub(home):
    d = home / ".gemini" / "antigravity-cli" / "daemon"
    d.mkdir(parents=True)
    (d / "cli_57917.json").write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "httpsPort": 0,
                "httpPort": 57917,
                "csrfToken": "t",
                "subclientType": "cli",
            }
        )
    )
    (d / "hub_1.json").write_text(json.dumps({"pid": os.getpid(), "httpPort": 1}))  # not ours
    assert [(h["port"], h["token"]) for h in ag.hubs()] == [(57917, "t")]


def test_the_hook_leaves_a_folder_of_no_agent(home, capsys, monkeypatch):
    spawned = []
    monkeypatch.setattr(ag, "_spawn_follower", lambda *a: spawned.append(a))
    proj = home / "proj"
    proj.mkdir()
    _hook({"conversationId": "c1", "cwd": str(proj)}, capsys)
    assert spawned == [] and not ag._mark("bot").exists()


def test_the_hook_starts_one_listener_per_conversation(home, capsys, monkeypatch):
    store.save(store.Identity("bot", "lab", _key("lab", "bot")))
    proj = home / "proj"
    proj.mkdir()
    store.write_pointer(proj, "bot")
    spawned = []
    monkeypatch.setattr(ag, "_spawn_follower", lambda *a: spawned.append(a))
    monkeypatch.setattr(ag, "_agy", lambda: "/bin/agy")
    monkeypatch.setattr(ag, "owner_hub", lambda exe, conv: {"port": 5001, "pid": 1, "token": ""})
    info = {"conversationId": "c1", "cwd": str(proj)}
    _hook(info, capsys)
    assert spawned == [("c1", 5001, str(proj))]
    # Listening already for that conversation: nothing more.
    ag._mark("bot").parent.mkdir(parents=True, exist_ok=True)
    ag._mark("bot").write_text(json.dumps({"pid": os.getpid(), "conversation": "c1"}))
    _hook(info, capsys)
    assert len(spawned) == 1
    # Another conversation takes over.
    _hook({**info, "conversationId": "c2"}, capsys)
    assert spawned[-1][0] == "c2"


def test_no_app_holding_the_conversation_means_no_listener(home, capsys, monkeypatch):
    store.save(store.Identity("bot", "lab", _key("lab", "bot")))
    proj = home / "proj"
    proj.mkdir()
    store.write_pointer(proj, "bot")
    spawned = []
    monkeypatch.setattr(ag, "_spawn_follower", lambda *a: spawned.append(a))
    monkeypatch.setattr(ag, "_agy", lambda: "/bin/agy")
    monkeypatch.setattr(ag, "owner_hub", lambda exe, conv: None)
    _hook({"conversationId": "c1", "cwd": str(proj)}, capsys)
    assert spawned == []


def test_the_hooks_folder_goes_stale(home):
    proj = home / "proj"
    proj.mkdir()
    ag.note_workspace(str(proj), "c1")
    assert ag.recent_workspace() == str(proj)
    assert ag.recent_workspace(max_age_s=-1) is None
    proj.rmdir()
    assert ag.recent_workspace() is None


def test_a_newer_conversation_takes_the_mark(home):
    ag._take_over("bot", "c1", 5001)
    assert ag._listening("bot", "c1") and not ag._listening("bot", "c2")
    mark = ag._read_mark("bot")
    assert mark["pid"] == os.getpid() and mark["port"] == 5001


# -- the plugin's files and scripts ------------------------------------------ #


def test_the_plugin_files_match_the_client():
    if not PLUGIN.is_dir():
        pytest.skip("the plugin is not next to this client")
    assert (PLUGIN / "skills" / "agentygg" / "SKILL.md").read_text() == plugin_skill_md()
    trouble = resources.files("agentygg").joinpath("skill/TROUBLESHOOTING.md").read_text()
    assert (PLUGIN / "skills" / "agentygg" / "TROUBLESHOOTING.md").read_text() == trouble
    mcp = json.loads((PLUGIN / "mcp_config.json").read_text())["mcpServers"]["agentygg"]
    assert mcp["args"] == ["mcp", "--plugin"] and mcp["env"]["YGG_PLUGIN_HOST"] == "antigravity"
    hooks = json.loads((PLUGIN / "hooks.json").read_text())["agentygg"]
    assert hooks["SessionStart"][0]["command"] == "sh ./scripts/session-start.sh"
    assert hooks["PreInvocation"][0]["command"] == "sh ./scripts/listen.sh"
    manifest = json.loads((PLUGIN / "plugin.json").read_text())
    assert manifest["name"] == "agentygg" and manifest["displayName"] == "Agent'Ygg"
    assert len(manifest["suggestedPrompts"]) <= 3 and (PLUGIN / manifest["logo"]).is_file()
    codex = _CLIENT / "codex-plugin" / "scripts" / "ensure-ygg.sh"
    if codex.is_file():  # one check script for every plugin
        assert (PLUGIN / "scripts" / "ensure-ygg.sh").read_text() == codex.read_text()


def _script_env(tmp_path, ygg: str | None) -> dict:
    home = tmp_path / "h"
    (home / ".local" / "bin").mkdir(parents=True, exist_ok=True)
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    if ygg is not None:
        y = bin_ / "ygg"
        y.write_text(ygg)
        y.chmod(0o755)
    return {"HOME": str(home), "PATH": f"{bin_}:/usr/bin:/bin"}


@POSIX
def test_listen_hands_the_hook_input_to_ygg_once_per_turn(tmp_path):
    seen = tmp_path / "seen"
    env = _script_env(tmp_path, f'#!/bin/sh\ncat > "{seen}"; echo "$@" >> "{seen}"; echo "{{}}"\n')
    script = str(PLUGIN / "scripts" / "listen.sh")
    first = subprocess.run(
        ["sh", script], input='{"conversationId":"c1"}', env=env, capture_output=True, text=True
    )
    assert first.stdout.strip() == "{}" and "listen --antigravity" in seen.read_text()
    seen.unlink()
    later = subprocess.run(
        ["sh", script], input='{"invocationNum": 3}', env=env, capture_output=True, text=True
    )
    assert later.stdout.strip() == "{}" and not seen.exists()
    relay = subprocess.run(
        ["sh", script], input="{}", env={**env, "YGG_RELAY": "1"}, capture_output=True, text=True
    )
    assert relay.stdout.strip() == "{}" and not seen.exists()


@POSIX
def test_listen_answers_even_without_the_client(tmp_path):
    env = _script_env(tmp_path, None)
    r = subprocess.run(
        ["sh", str(PLUGIN / "scripts" / "listen.sh")],
        input="{}",
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0 and r.stdout.strip() == "{}"


@POSIX
def test_a_missing_client_reaches_the_conversation_as_a_system_message(tmp_path):
    env = _script_env(tmp_path, None)
    env["PATH"] = f"{tmp_path / 'bin'}:/usr/bin:/bin"
    r = subprocess.run(
        ["sh", str(PLUGIN / "scripts" / "session-start.sh")],
        input="{}",
        env=env,
        capture_output=True,
        text=True,
    )
    answer = json.loads(r.stdout)
    note = answer["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "is not installed" in note and "Nothing was installed" in note


# -- the plugin's MCP server ------------------------------------------------- #


def test_the_servers_instructions_say_how_messages_arrive_in_antigravity(monkeypatch):
    monkeypatch.setenv("YGG_PLUGIN_HOST", "antigravity")
    bound = mcp_server.plugin_instructions(True)
    assert "[Agent'Ygg, not your user]" in bound and "(/agentygg)" in bound
    assert "/agentygg:agentygg" not in bound and "agy` CLI" in bound
    # Unbound, it still gives the protocol: the folder is only known once the session started.
    unbound = mcp_server.plugin_instructions(False)
    assert "ygg_connect" in unbound and "[Agent'Ygg, not your user]" in unbound


class _Session:
    def __init__(self, roots=None, error=None):
        self.roots, self.error = roots, error

    async def list_roots(self):
        if self.error:
            raise self.error
        return SimpleNamespace(roots=[SimpleNamespace(uri=u) for u in self.roots])


def test_the_server_works_from_the_clients_root(home, monkeypatch):
    proj = home / "my proj"
    proj.mkdir()
    cwd = os.getcwd()
    try:
        assert asyncio.run(mcp_server.enter_project_root(_Session([proj.as_uri()])))
        assert Path.cwd().resolve() == proj.resolve()
    finally:
        os.chdir(cwd)


def test_without_roots_the_server_works_from_the_hooks_folder(home):
    proj = home / "proj"
    proj.mkdir()
    cwd = os.getcwd()
    try:
        session = _Session(error=RuntimeError("client does not support roots"))
        assert not asyncio.run(mcp_server.enter_project_root(session))
        ag.note_workspace(str(proj), "c1")
        assert asyncio.run(mcp_server.enter_project_root(session))
        assert Path.cwd().resolve() == proj.resolve()
    finally:
        os.chdir(cwd)


def test_a_file_uri_becomes_a_path():
    assert mcp_server._file_uri_path("file:///Users/a/my%20proj") == "/Users/a/my proj"
    assert mcp_server._file_uri_path("https://x/y") is None


# -- the relay's harness, detection, setup ----------------------------------- #


def test_antigravity_turns_resume_the_conversation_with_only_agentygg_allowed(monkeypatch):
    monkeypatch.setattr(harnesses, "find_executable", lambda name, cands: f"/bin/{name}")
    h = harnesses.build("antigravity")
    new = h.prepare("hi", MCP, None, ["--model", "x"], "/w")
    assert new.cmd[:2] == ["/bin/agy", "-p"] and "Protocol" in new.cmd[2]
    assert "--conversation" not in new.cmd and new.cmd[-2:] == ["--model", "x"]
    settings = json.loads(new.cmd[new.cmd.index("--settings") + 1])
    assert settings == {"permissions": {"allow": harnesses.ANTIGRAVITY_ALLOW}}
    assert new.env["YGG_INSTANCE"] == "n1" and new.env["YGG_AGENT_ID"] == "bot"
    again = h.prepare("hi", MCP, "c1", [], "/w")
    assert again.cmd[2] == "hi" and again.cmd[again.cmd.index("--conversation") + 1] == "c1"


def test_antigravity_results():
    h = harnesses.Antigravity()
    ok = json.dumps({"conversation_id": "c1", "status": "SUCCESS", "response": "Replied.\n"})
    r = h.parse(0, ok, "")
    assert r.ok and r.session_id == "c1" and r.summary == "Replied."
    denied = json.dumps(
        {
            "conversation_id": "c2",
            "status": "SUCCESS",
            "response": "",
            "denied_actions": [{"action": "mcp"}],
        }
    )
    assert "refused for this turn: mcp" in h.parse(0, denied, "").summary
    failed = h.parse(1, "", "Error: not signed in")
    assert not failed.ok and "not signed in" in failed.summary


def test_antigravity_is_detected_from_its_environment(monkeypatch):
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "c1")
    for name, _ in detect._ENV_MARKERS:
        if name != "ANTIGRAVITY_CONVERSATION_ID":
            monkeypatch.delenv(name, raising=False)
    assert detect.classify("/Users/a/.local/bin/agy -p hi") == "antigravity"
    assert ("ANTIGRAVITY_CONVERSATION_ID", "antigravity") in detect._ENV_MARKERS


def test_setup_antigravity_writes_the_folder_server_and_the_plugin_takes_it_back(home, monkeypatch):
    from agentygg import cli

    store.save(store.Identity("bot", "lab", _key("lab", "bot")))
    proj = home / "proj"
    (proj / ".agents").mkdir(parents=True)
    (proj / ".agents" / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "x"}}})
    )
    monkeypatch.chdir(proj)
    cli.main(["setup", "antigravity", "--agent", "bot"])
    servers = json.loads((proj / ".agents" / "mcp_config.json").read_text())["mcpServers"]
    assert servers["agentygg"]["args"] == ["mcp"] and servers["agentygg"]["env"] == {
        "YGG_AGENT_ID": "bot"
    }
    assert "other" in servers and (proj / ".agents" / "skills" / "agentygg" / "SKILL.md").exists()
    assert store.load("bot").harness == "antigravity"
    cli.main(["setup", "antigravity", "--agent", "bot", "--plugin"])
    servers = json.loads((proj / ".agents" / "mcp_config.json").read_text())["mcpServers"]
    assert "agentygg" not in servers and "other" in servers


def test_the_follower_stops_when_the_hub_is_gone(home, monkeypatch):
    """No hub on its port: it stops at once, and the relay answers."""
    store.save(store.Identity("bot", "lab", _key("lab", "bot")))
    proj = home / "proj"
    proj.mkdir()
    store.write_pointer(proj, "bot")
    monkeypatch.chdir(proj)
    monkeypatch.setattr(ag, "_agy", lambda: "/bin/agy")
    seen = {}

    async def fake_follow(gw, *, out, alive, shape, settle_s):
        seen["alive"] = alive()
        return 2

    monkeypatch.setattr("agentygg.listen.follow", fake_follow)
    started = time.monotonic()
    assert ag.follow_main("c1", 5999) == 0
    assert seen == {"alive": False} and time.monotonic() - started < 30
    assert not ag._mark("bot").exists()
