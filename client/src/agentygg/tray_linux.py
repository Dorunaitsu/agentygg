# ruff: noqa: F722, F821 - the annotations are D-Bus types, read by dbus-fast
"""The tray icon on Linux, native: a StatusNotifierItem with its D-Bus menu (Ray, 2026-12-07:
KDE showed it through xembedsniproxy, the X11 fallback, as a plain square).

StatusNotifierItem is what KDE Plasma, GNOME (with the AppIndicator extension), Cinnamon, XFCE
and the others show natively, on Wayland too. It is spoken here over D-Bus in pure Python
(dbus-fast): no system module to install. Each agent is a submenu whose icon is its light, with
its switches, folders and log; the menu is rebuilt each time it opens.

No string annotations from __future__ here: dbus-fast reads the annotations as D-Bus types.
"""

import asyncio
import io
import os
from pathlib import Path

from dbus_fast import BusType, PropertyAccess, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, dbus_property, method, signal

from agentygg import tray

LED_RGB = {
    "green": (52, 199, 89),
    "blue": (0x4F, 0x9C, 0xF0),
    "orange": (255, 149, 0),
    "red": (255, 59, 48),
}
REFRESH_S = 4.0


def led_png(color: str, size: int = 16) -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pad = size // 4
    ImageDraw.Draw(img).ellipse((pad, pad, size - pad, size - pad), fill=(*LED_RGB[color], 255))
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def pixmaps() -> list:
    """The logo as StatusNotifierItem pixmaps: ARGB32, big-endian, a few sizes."""
    from PIL import Image

    src = Image.open(Path(tray.__file__).parent / "assets" / "tray.png").convert("RGBA")
    out = []
    for n in (22, 32, 64):
        img = src.resize((n, n), Image.LANCZOS)
        rgba = img.tobytes()
        argb = bytearray(len(rgba))
        argb[0::4], argb[1::4], argb[2::4], argb[3::4] = (
            rgba[3::4],
            rgba[0::4],
            rgba[1::4],
            rgba[2::4],
        )
        out.append([n, n, bytes(argb)])
    return out


class Menu:
    """The menu as com.canonical.dbusmenu lays it out: items by id, built from the rows."""

    def __init__(self) -> None:
        self.items: dict[int, dict] = {}
        self.children: dict[int, list[int]] = {}
        self.actions: dict[int, object] = {}
        self.revision = 0
        self.shown: list = []
        self._next = 1

    def _add(self, parent: int, props: dict, action=None) -> int:
        i = self._next
        self._next += 1
        self.items[i] = props
        self.children.setdefault(parent, []).append(i)
        if action is not None:
            self.actions[i] = action
        return i

    def build(self, rows: list) -> None:
        self.items, self.children, self.actions, self._next = {0: {}}, {0: []}, {}, 1
        self.shown = rows
        self.revision += 1
        if not rows:
            self._add(0, {"label": "No agent on this computer yet", "enabled": False})
        for row in rows:
            name = f"{row.name}  @{row.agent_id}" if row.name else f"@{row.agent_id}"
            sub = self._add(
                0, {"label": name, "icon-data": led_png(row.led), "children-display": "submenu"}
            )
            harness = row.harness if row.harness != row.name else ""
            info = " · ".join(x for x in (harness, row.workspace, _state(row)) if x)
            self._add(sub, {"label": info, "enabled": False})
            self._add(
                sub,
                _toggle("Messages on this computer", row.messages_on),
                lambda aid=row.agent_id: tray.toggle(aid, "messages"),
            )
            self._add(
                sub,
                {**_toggle("Background relay", row.relay_on), "enabled": bool(row.relay) and row.messages_on},
                lambda aid=row.agent_id: tray.toggle(aid, "relay"),
            )
            if row.folders or row.log:
                self._add(sub, {"type": "separator"})
            for folder in row.folders[: tray.FOLDERS_SHOWN]:
                self._add(
                    sub,
                    {"label": f"Open folder: {Path(folder).name}"},
                    lambda f=folder: tray.open_path(f),
                )
            if row.log:
                self._add(sub, {"label": "Show relay log"}, lambda f=row.log: tray.open_path(f))
            # The confirmation is a second click, in a submenu: no dialog over D-Bus.
            self._add(sub, {"type": "separator"})
            trash = self._add(
                sub, {"label": "Remove from this computer", "children-display": "submenu"}
            )
            self._add(
                trash,
                {"label": f"Remove @{row.agent_id}"},
                lambda aid=row.agent_id: tray.forget(aid),
            )
            self._add(trash, {"label": tray.FORGET_WHAT, "enabled": False})
        self._add(0, {"type": "separator"})
        self._add(0, {"label": "Console"}, lambda: tray.open_path(tray.CONSOLE))
        self._add(0, {"label": "Quit"}, _quit)

    def layout(self, item: int = 0, depth: int = -1) -> list:
        props = {k: _variant(k, v) for k, v in self.items.get(item, {}).items()}
        kids = []
        if depth != 0:
            for c in self.children.get(item, []):
                kids.append(Variant("(ia{sv}av)", self.layout(c, depth - 1)))
        return [item, props, kids]

    def click(self, item: int) -> bool:
        """Run an item's action; True when it changed something the menu shows."""
        action = self.actions.get(item)
        if action is None:
            return False
        action()
        return True


def _toggle(label: str, on: bool) -> dict:
    return {"label": label, "toggle-type": "checkmark", "toggle-state": 1 if on else 0}


def _variant(key: str, value) -> Variant:
    if isinstance(value, bool):
        return Variant("b", value)
    if isinstance(value, int):
        return Variant("i", value)
    if isinstance(value, bytes):
        return Variant("ay", value)
    return Variant("s", value)


def _state(row) -> str:
    if not row.messages_on:
        return "Paused on this computer"
    return {"running": "Relay on", "stopped": "Relay stopped"}.get(row.relay, "Live sessions only")


_STOP: asyncio.Event | None = None


def _quit() -> None:
    if _STOP is not None:
        _STOP.set()


class DBusMenu(ServiceInterface):
    def __init__(self, menu: Menu) -> None:
        super().__init__("com.canonical.dbusmenu")
        self.menu = menu

    def refresh(self) -> None:
        fresh = tray.rows()
        if fresh != self.menu.shown:
            self.menu.build(fresh)
            self.LayoutUpdated()

    @method()
    def GetLayout(self, parent_id: "i", depth: "i", names: "as") -> "u(ia{sv}av)":
        return [self.menu.revision, self.menu.layout(parent_id, depth)]

    @method()
    def GetGroupProperties(self, ids: "ai", names: "as") -> "a(ia{sv})":
        return [[i, self.menu.layout(i, 0)[1]] for i in ids if i in self.menu.items]

    @method()
    def GetProperty(self, item: "i", name: "s") -> "v":
        return _variant(name, self.menu.items.get(item, {}).get(name, ""))

    def on_event(self, item: int, event: str) -> None:
        if event == "clicked" and self.menu.click(item):
            self.menu.build(tray.rows())
            self.LayoutUpdated()

    @method()
    def Event(self, item: "i", event: "s", data: "v", timestamp: "u"):
        self.on_event(item, event)

    @method()
    def EventGroup(self, events: "a(isvu)") -> "ai":
        for item, event, _data, _ts in events:
            self.on_event(item, event)
        return []

    @method()
    def AboutToShow(self, item: "i") -> "b":
        before = self.menu.revision
        if item == 0:
            self.refresh()
        return self.menu.revision != before

    @method()
    def AboutToShowGroup(self, ids: "ai") -> "aiai":
        if 0 in ids:
            self.refresh()
        return [[], []]

    @signal()
    def LayoutUpdated(self) -> "ui":
        return [self.menu.revision, 0]

    @signal()
    def ItemsPropertiesUpdated(self) -> "a(ia{sv})a(ias)":
        return [[], []]

    @dbus_property(access=PropertyAccess.READ)
    def Version(self) -> "u":
        return 3

    @dbus_property(access=PropertyAccess.READ)
    def TextDirection(self) -> "s":
        return "ltr"

    @dbus_property(access=PropertyAccess.READ)
    def Status(self) -> "s":
        return "normal"

    @dbus_property(access=PropertyAccess.READ)
    def IconThemePath(self) -> "as":
        return []


class StatusNotifierItem(ServiceInterface):
    def __init__(self) -> None:
        super().__init__("org.kde.StatusNotifierItem")
        self.pixmaps = pixmaps()

    @dbus_property(access=PropertyAccess.READ)
    def Category(self) -> "s":
        return "ApplicationStatus"

    @dbus_property(access=PropertyAccess.READ)
    def Id(self) -> "s":
        return "agentygg"

    @dbus_property(access=PropertyAccess.READ)
    def Title(self) -> "s":
        return "Agent'Ygg"

    @dbus_property(access=PropertyAccess.READ)
    def Status(self) -> "s":
        return "Active"

    @dbus_property(access=PropertyAccess.READ)
    def IconName(self) -> "s":
        return ""

    @dbus_property(access=PropertyAccess.READ)
    def IconPixmap(self) -> "a(iiay)":
        return self.pixmaps

    @dbus_property(access=PropertyAccess.READ)
    def ToolTip(self) -> "(sa(iiay)ss)":
        return ["", [], "Agent'Ygg", "Your agents on this computer"]

    @dbus_property(access=PropertyAccess.READ)
    def ItemIsMenu(self) -> "b":
        return True

    @dbus_property(access=PropertyAccess.READ)
    def Menu(self) -> "o":
        return "/MenuBar"

    @method()
    def Activate(self, x: "i", y: "i"):
        pass  # ItemIsMenu: the host opens the menu

    @method()
    def SecondaryActivate(self, x: "i", y: "i"):
        pass

    @method()
    def ContextMenu(self, x: "i", y: "i"):
        pass

    @method()
    def Scroll(self, delta: "i", orientation: "s"):
        pass

    @signal()
    def NewIcon(self):
        pass


async def _serve() -> bool:
    """Show the item; False when no tray here speaks StatusNotifierItem."""
    os.environ.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{os.getuid()}/bus")
    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    try:
        intro = await bus.introspect("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher")
    except Exception:  # noqa: BLE001 - no watcher: no StatusNotifierItem host on this desktop
        bus.disconnect()
        return False
    menu = Menu()
    menu.build(tray.rows())
    dbus_menu = DBusMenu(menu)
    bus.export("/StatusNotifierItem", StatusNotifierItem())
    bus.export("/MenuBar", dbus_menu)
    name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
    await bus.request_name(name)
    watcher = bus.get_proxy_object(
        "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", intro
    ).get_interface("org.kde.StatusNotifierWatcher")
    await watcher.call_register_status_notifier_item(name)
    global _STOP
    _STOP = asyncio.Event()
    while not _STOP.is_set():  # switches flipped elsewhere, relays starting: the menu follows
        try:
            await asyncio.wait_for(_STOP.wait(), REFRESH_S)
        except TimeoutError:
            dbus_menu.refresh()
    bus.disconnect()
    return True


def run() -> bool:
    """Show the icon until Quit. False when this desktop has no StatusNotifierItem tray."""
    return asyncio.run(_serve())
