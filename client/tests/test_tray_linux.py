"""The Linux tray's D-Bus side without a bus (Ray, 2026-12-07: native in KDE, not the X11
fallback): the interfaces are valid D-Bus, the menu lays out the agents with their lights and
switches, and a click flips the switch."""

import sys

import pytest

if sys.platform == "win32":  # D-Bus is a Linux thing: dbus-fast does not even import there
    pytest.skip("the Linux tray", allow_module_level=True)
pytest.importorskip("dbus_fast")

from dbus_fast import Variant  # noqa: E402

from agentygg import tray, tray_linux  # noqa: E402


def _row(**kw):
    base = dict(
        agent_id="cc",
        name="Claude Code",
        harness="Claude Code",
        workspace="AgentYgg",
        messages_on=True,
        relay="running",
        relay_on=True,
        folders=["/tmp"],
        log="",
    )
    return tray.Row(**{**base, **kw})


def test_the_interfaces_are_valid_d_bus():
    tray_linux.StatusNotifierItem()
    tray_linux.DBusMenu(tray_linux.Menu())


def test_the_icon_is_argb_big_endian():
    for w, h, data in tray_linux.pixmaps():
        assert len(data) == w * h * 4


def test_the_menu_lays_out_each_agent_with_its_light_and_switches(monkeypatch):
    menu = tray_linux.Menu()
    menu.build([_row(), _row(agent_id="g", name="Grok", relay="", relay_on=False)])
    root, _props, kids = menu.layout()
    assert root == 0 and all(isinstance(k, Variant) for k in kids)
    labels = [menu.items[i].get("label") for i in menu.children[0]]
    assert labels[:2] == ["Claude Code  @cc", "Grok  @g"] and labels[-2:] == ["Console", "Quit"]
    first = menu.children[0][0]
    assert menu.items[first]["icon-data"] == tray_linux.led_png("green")
    sub = [menu.items[i] for i in menu.children[first]]
    assert sub[0] == {"label": "AgentYgg · Relay on", "enabled": False}
    assert sub[1]["toggle-state"] == 1 and sub[2]["enabled"] is True
    grok = [menu.items[i] for i in menu.children[menu.children[0][1]]]
    assert grok[2]["toggle-state"] == 0 and grok[2]["enabled"] is False  # no relay

    # Messages off: the relay switch has no effect then, so it is greyed (it keeps its state).
    menu.build([_row(messages_on=False)])
    relay = [menu.items[i] for i in menu.children[menu.children[0][0]]][2]
    assert relay["enabled"] is False and relay["toggle-state"] == 1
    menu.build([_row()])
    first = menu.children[0][0]

    flipped = []
    monkeypatch.setattr(tray, "toggle", lambda aid, sw: flipped.append((aid, sw)))
    assert menu.click(menu.children[first][1])
    assert flipped == [("cc", "messages")]
    assert not menu.click(menu.children[first][0])  # the info line does nothing


def test_removing_an_agent_takes_a_second_click(monkeypatch):
    menu = tray_linux.Menu()
    menu.build([_row()])
    agent = menu.children[0][0]
    trash = menu.children[agent][-1]
    assert menu.items[trash]["label"] == "Remove from this computer"
    assert not menu.click(trash)  # the first click only opens the submenu
    confirm, what = menu.children[trash]
    assert menu.items[what] == {"label": tray.FORGET_WHAT, "enabled": False}
    gone = []
    monkeypatch.setattr(tray, "forget", gone.append)
    assert menu.click(confirm) and gone == ["cc"]
