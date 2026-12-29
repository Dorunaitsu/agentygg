"""The tray icon's content (Ray, 2026-12-07), without a desktop: the agents of this machine with
their switches, relays and folders, and the switches it flips."""

import os
import sys
import types

import pytest

from agentygg import service, store, tray


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("YGG_HOME", str(tmp_path / "home"))
    return tmp_path


def test_each_agent_of_this_machine_is_a_row_with_its_switches_relay_and_folders(
    home, tmp_path, monkeypatch
):
    store.save(
        store.Identity(
            "cc",
            "lab",
            "yga_x",
            display_name="Claude Code",
            harness="claude",
            workspace_name="AgentYgg",
        )
    )
    store.save(store.Identity("solo", "lab", "yga_y", display_name="Solo"))
    proj = tmp_path / "proj"
    proj.mkdir()
    store.write_pointer(proj, "cc")
    monkeypatch.setattr(
        service, "listed", lambda: [service.RelayService("cc", str(proj), True, 12, "", "claude")]
    )
    rows = {r.agent_id: r for r in tray.rows()}
    cc, solo = rows["cc"], rows["solo"]
    assert cc.name == "Claude Code" and cc.harness == "Claude Code" and cc.workspace == "AgentYgg"
    assert cc.messages_on and cc.relay == "running" and cc.relay_on
    assert cc.folders == [str(proj.resolve())]
    assert cc.title == "🟢 Claude Code  @cc" and cc.led == "green"
    assert solo.relay == "" and not solo.relay_on and solo.led == "blue"

    assert tray.toggle("cc", "relay") is False  # now off
    assert tray.rows()[0].relay == "paused" and tray.rows()[0].led == "blue"  # live only
    assert tray.toggle("cc", "relay") is True
    tray.toggle("cc", "messages")
    row = {r.agent_id: r for r in tray.rows()}["cc"]
    assert not row.messages_on and row.relay == "paused" and row.led == "orange"


def test_the_icon_is_started_only_on_a_desktop(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert not tray.desktop()
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert tray.desktop()
    monkeypatch.setattr(sys, "platform", "win32")
    assert not tray.desktop()  # not covered yet


def test_ensure_never_fails_its_caller(monkeypatch):
    monkeypatch.setattr(tray, "desktop", lambda: True)

    def boom():
        raise OSError("no launchctl")

    monkeypatch.setattr(tray, "install", boom)
    monkeypatch.setattr(tray, "_plist", lambda: __import__("pathlib").Path("/nonexistent/x"))
    monkeypatch.setattr(tray, "_autostart", lambda: __import__("pathlib").Path("/nonexistent/y"))
    tray.ensure()  # no exception


def test_one_icon_per_user(home, monkeypatch):
    assert tray._claim()
    assert tray._claim()  # our own pid: still ours
    tray._pid_path().write_text("1")  # another, alive process
    monkeypatch.setattr(store, "pid_alive", lambda pid: True)
    monkeypatch.setattr(tray, "_is_tray", lambda pid: True)
    assert not tray._claim()


@pytest.mark.skipif(os.name == "nt", reason="the check reads `ps`: macOS and Linux only")
def test_a_dead_icons_pid_taken_by_another_process_does_not_block_a_new_icon(home, monkeypatch):
    """Claudeo, 2026-12-17: the icon was killed, its pid went to an unrelated process, and the
    next icon saw that pid alive and never started."""
    tray._pid_path().parent.mkdir(parents=True, exist_ok=True)
    tray._pid_path().write_text("4242")
    monkeypatch.setattr(store, "pid_alive", lambda pid: True)
    monkeypatch.setattr(tray, "_is_tray", lambda pid: False)
    assert tray._claim()
    assert tray._pid_path().read_text() == str(os.getpid())


def test_a_stopped_icon_frees_its_pid_and_says_why(home):
    assert tray._claim()
    tray._release("stopped by SIGTERM")
    assert not tray._pid_path().exists()
    log = (store.logs_dir() / "tray.log").read_text()
    assert "icon stopped by SIGTERM" in log


def test_an_icon_never_frees_another_icons_pid(home):
    tray._pid_path().parent.mkdir(parents=True, exist_ok=True)
    tray._pid_path().write_text("4242")
    tray._release("quit")
    assert tray._pid_path().read_text() == "4242"


def test_the_icon_only_shows_folders_logs_and_the_console(tmp_path, monkeypatch):
    """Security review, 2026-12-07: "Open folder" never runs anything, even a folder named like
    an app, and nothing but a folder, a .log or the console is opened."""
    calls = []
    monkeypatch.setattr(tray.subprocess, "Popen", lambda argv, **kw: calls.append(argv))
    monkeypatch.setattr(sys, "platform", "darwin")
    app = tmp_path / "Evil.app"
    app.mkdir()
    log = tmp_path / "a.log"
    log.write_text("x")
    script = tmp_path / "run.command"
    script.write_text("rm -rf ~")
    for target in (str(app), str(log), tray.CONSOLE, str(script), "https://evil.example"):
        tray.open_path(target)
    assert calls == [
        ["open", "-a", "Finder", str(app)],
        ["open", "-t", str(log)],
        ["open", tray.CONSOLE],
    ]


def test_remove_stops_only_the_tray_process(home, monkeypatch):
    killed = []
    tray._pid_path().parent.mkdir(parents=True, exist_ok=True)
    tray._pid_path().write_text("4242")
    monkeypatch.setattr(store, "pid_alive", lambda pid: True)
    monkeypatch.setattr(tray.os, "kill", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(tray.sys, "platform", "sunos")  # no login item to take away
    monkeypatch.setattr(tray, "_is_tray", lambda pid: False)  # the number went to another program
    tray.remove()
    assert killed == []
    tray._pid_path().write_text("4242")
    monkeypatch.setattr(tray, "_is_tray", lambda pid: True)
    tray.remove()
    assert killed == [4242]


def test_the_linux_login_entry_quotes_the_ygg_path():
    assert tray._desktop_quote('/home/a b/$x"y') == '/home/a b/\\$x\\"y'


def test_on_linux_the_icon_starts_in_its_own_systemd_unit(monkeypatch):
    """Claudeo's KDE, 2026-12-07: started from a relay's turn, the icon was killed with the
    relay's group when the relay restarted."""
    runs, popens = [], []
    monkeypatch.setattr(tray, "_ygg", lambda: "/usr/bin/ygg")
    monkeypatch.setattr(tray.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        tray.subprocess,
        "run",
        lambda argv, **kw: (
            runs.append(argv) or __import__("types").SimpleNamespace(returncode=0, stderr=b"")
        ),
    )
    monkeypatch.setattr(tray.subprocess, "Popen", lambda argv, **kw: popens.append(argv))
    tray._start_now({"WAYLAND_DISPLAY": "wayland-0", "XAUTHORITY": "/run/user/1000/xauth_x"})
    assert runs == [
        [
            "systemd-run",
            "--user",
            "--collect",
            "--unit=agentygg-tray",
            "--setenv=WAYLAND_DISPLAY=wayland-0",
            "--setenv=XAUTHORITY=/run/user/1000/xauth_x",
            "/usr/bin/ygg",
            "tray",
        ]
    ]
    assert popens == []


def test_the_trash_button_takes_an_agent_off_this_computer(home, monkeypatch):
    """Ray, 2026-12-21: removing an agent should not need a command, and a removed agent's relay
    kept running. The button stops the relay, ends the sign-in here and drops the identity."""
    from agentygg import login

    store.save(store.Identity("mars", "lab", "yga_x", refresh_token="ygr_x", client_id="c"))
    store.save(store.Identity("keep", "lab", "yga_y"))
    relays, revoked = {"mars"}, []

    def remove(aid):
        had = aid in relays
        relays.discard(aid)
        return had

    monkeypatch.setattr(service, "remove", remove)
    monkeypatch.setattr(service, "listed", lambda: [])
    monkeypatch.setattr(login, "revoke", lambda api, cid, token: revoked.append(token))

    assert tray.forget("mars")
    assert not relays and revoked == ["ygr_x"]
    assert [r.agent_id for r in tray.rows()] == ["keep"]
    assert not tray.forget("mars")  # nothing left to remove


def test_the_trash_button_works_without_a_service_manager(home, monkeypatch):
    def no_manager(_aid):
        raise RuntimeError("no systemd")

    store.save(store.Identity("solo", "lab", "yga_x"))
    monkeypatch.setattr(service, "remove", no_manager)
    assert tray.forget("solo") and store.all_ids() == []


def test_removing_a_relay_already_gone_is_not_an_error(home, monkeypatch, capsys):
    from agentygg import cli

    monkeypatch.setattr(service, "remove", lambda _aid: False)
    cli.main(["relay", "remove", "mars"])
    assert "nothing to remove" in capsys.readouterr().out


def test_removing_an_agent_leaves_nothing_of_it_behind(home, tmp_path, monkeypatch):
    """Ray removed Grok from the tray, 2026-12-21: its listen marks and its folder binding
    stayed. They go with it now; another agent's (even one whose id starts the same) stay."""
    monkeypatch.setattr(service, "remove", lambda _aid: False)
    store.save(store.Identity("grok", "lab", "yga_x"))
    store.save(store.Identity("grok-2", "lab", "yga_y"))
    mine, other = tmp_path / "mine", tmp_path / "other"
    mine.mkdir()
    other.mkdir()
    store.write_pointer(mine, "grok")
    store.write_pointer(other, "grok-2")
    for name in ("grok.listen", "grok.grok-build", "grok-2.listen"):
        (store.state_dir() / name).write_text("x")

    assert tray.forget("grok")
    left = sorted(p.name for p in store.state_dir().iterdir())
    assert "grok.listen" not in left and "grok.grok-build" not in left and "grok-2.listen" in left
    assert store.folders("grok") == [] and store.folders("grok-2") == [str(other.resolve())]


def test_a_removed_agent_comes_back_with_its_messages_on(home, monkeypatch):
    """Its switches go with it: connected again under the same name, it was silent (2026-12-29)."""
    monkeypatch.setattr(service, "remove", lambda _aid: False)
    store.save(store.Identity("mars", "lab", "yga_x"))
    store.set_off("mars", "messages", True)
    store.set_off("mars-2", "messages", True)
    assert tray.forget("mars")
    assert not store.is_off("mars", "messages") and store.is_off("mars-2", "messages")


def test_removing_an_agent_never_touches_another_ones_files(home, tmp_path, monkeypatch):
    """An id may hold a dot, or be the name of a file every agent shares."""
    monkeypatch.setattr(service, "remove", lambda _aid: False)
    folder = tmp_path / "f"
    folder.mkdir()
    for aid in ("mars", "mars.test", "bindings", "tray"):
        store.save(store.Identity(aid, "lab", "yga_x"))
    store.write_pointer(folder, "mars.test")
    (store.state_dir() / "mars.test.listen").write_text("x")
    (store.state_dir() / "tray.pid").write_text("1")
    for aid in ("mars", "bindings", "tray"):
        assert tray.forget(aid)
    assert (store.state_dir() / "mars.test.listen").exists()
    assert (store.state_dir() / "tray.pid").exists()
    assert store.folders("mars.test") == [str(folder.resolve())]


@pytest.mark.skipif(sys.platform != "darwin", reason="launchd")
def test_installing_again_waits_for_the_running_icon_to_leave(home, tmp_path, monkeypatch):
    """launchctl refuses to load a job it is still unloading: installed again while the icon
    ran, the icon was gone until the next login (2026-12-29)."""
    monkeypatch.setattr(tray, "_plist", lambda: tmp_path / "icon.plist")
    monkeypatch.setattr(tray.time, "sleep", lambda _s: None)
    job = {"loaded": True, "leaving": 0}

    def launchctl(argv, **_k):
        code = 0
        if argv[1] == "bootout":
            job["leaving"] = 3
        elif argv[1] == "print":
            if job["leaving"]:
                job["leaving"] -= 1
                job["loaded"] = job["leaving"] > 0
            code = 0 if job["loaded"] else 113
        elif argv[1] == "bootstrap":
            code = 5 if job["loaded"] else 0
            job["loaded"] = job["loaded"] and job["leaving"] == 0 or code == 0
        return types.SimpleNamespace(returncode=code, stdout="", stderr="")

    monkeypatch.setattr(tray.subprocess, "run", launchctl)
    tray.install()
    assert job["loaded"] and job["leaving"] == 0
