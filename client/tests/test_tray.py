"""The tray icon's content (Ray, 2026-12-07), without a desktop: the agents of this machine with
their switches, relays and folders, and the switches it flips."""

import sys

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
    assert not tray._claim()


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
