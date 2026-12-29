"""`ygg tray`: an icon in the menu bar (macOS) or the system tray (Linux) listing the agents of
this machine (Ray, 2026-12-07). For each: its two switches (messages on this computer, its
background relay), how its relay is doing, its folders and its relay's log; then the console.

Local only: the switches are files the relay and `ygg listen` read (see store.SWITCHES), nothing
is asked of Agent'Ygg. The console's switch is the one that stops an agent everywhere.

`ygg connect` starts it at login on a desktop (a LaunchAgent on macOS, an XDG autostart entry on
Linux); `ygg tray --remove` takes that away. Windows is not covered yet.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from agentygg import harnesses, service, store

CONSOLE = "https://agentygg.com"
LABEL = "com.agentygg.tray"
REFRESH_S = 4.0
FOLDERS_SHOWN = 3


@dataclass
class Row:
    """One agent of this machine, as the menu shows it."""

    agent_id: str
    name: str
    harness: str
    workspace: str
    messages_on: bool
    relay: str  # "" (none), "running", "stopped" or "paused"
    relay_on: bool
    folders: list[str] = field(default_factory=list)
    log: str = ""

    @property
    def led(self) -> str:
        """green: its relay answers; blue: live sessions only (no relay, or relay paused);
        orange: paused on this computer; red: its relay should run and does not."""
        if not self.messages_on:
            return "orange"
        return {"running": "green", "stopped": "red"}.get(self.relay, "blue")

    @property
    def title(self) -> str:
        mark = {"green": "🟢", "blue": "🔵", "orange": "🟠", "red": "🔴"}[self.led]
        what = self.name or self.agent_id
        return f"{mark} {what}  @{self.agent_id}" if what != self.agent_id else f"{mark} @{what}"


def rows() -> list[Row]:
    """The agents stored on this machine, with their switches and relays."""
    try:
        relays = {r.agent_id: r for r in service.listed()}
    except RuntimeError:  # no service manager (a Linux without systemd)
        relays = {}
    out = []
    for aid in store.all_ids():
        try:
            ident = store.load(aid)
        except (LookupError, ValueError, OSError):
            continue
        r = relays.get(aid)
        relay_on = not store.is_off(aid, "relay")
        state = ""
        if r is not None:
            state = "running" if r.running else "stopped"
            if not relay_on or store.is_off(aid, "messages"):
                state = "paused"
        harness = (r.harness if r else "") or ident.harness
        log = service.log_path(aid)
        out.append(
            Row(
                agent_id=aid,
                name=ident.display_name,
                harness=harnesses.LABELS.get(harness, harness) if harness else "",
                workspace=ident.workspace_name or ident.workspace_id,
                messages_on=not store.is_off(aid, "messages"),
                relay=state,
                relay_on=relay_on and r is not None,
                folders=store.folders(aid) or ([r.workdir] if r and r.workdir else []),
                log=str(log) if log.exists() else "",
            )
        )
    return out


def toggle(agent_id: str, switch: str) -> bool:
    """Flip a switch; True when it is now on."""
    now_off = not store.is_off(agent_id, switch)
    store.set_off(agent_id, switch, now_off)
    return not now_off


def forget(agent_id: str) -> bool:
    """The trash button: take the agent off this computer (relay, sign-in, identity), as
    `ygg agent remove` does. It stays in its workspace."""
    from agentygg import login

    return login.forget(agent_id)


FORGET_WHAT = "Its relay stops and its sign-in on this computer ends. It stays in your workspace."


def open_path(target: str) -> None:
    """Show a folder, a text file or the console, and nothing else: a folder is shown in the
    file manager (never run, even one named like an app), a file opened as text."""
    if target == CONSOLE:
        kind = "url"
    elif Path(target).is_dir():
        kind = "folder"
    elif Path(target).is_file() and Path(target).suffix == ".log":
        kind = "text"
    else:
        return
    if sys.platform == "darwin":
        argv = {"url": ["open", target], "folder": ["open", "-a", "Finder", target]}.get(
            kind, ["open", "-t", target]
        )
    elif os.name == "nt":
        os.startfile(target)  # noqa: S606 - checked above: a folder, a .log or the console
        return
    else:
        argv = ["xdg-open", target]
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


def describe_relay(row: Row) -> str:
    return {
        "": "No relay: live sessions only",
        "running": "Relay on",
        "stopped": "Relay stopped",
        "paused": "Relay paused: live sessions only",
    }[row.relay]


# -- the icon --------------------------------------------------------------- #


def _menu(pystray):
    item, menu = pystray.MenuItem, pystray.Menu

    def agent_menu(row: Row):
        aid = row.agent_id

        def flip(switch):
            def act(icon, _item):  # a click: on the main thread already
                toggle(aid, switch)
                _SHOWN[:] = rows()
                icon.update_menu()

            return act

        def opener(target):
            return lambda _icon, _item: open_path(target)

        info = " · ".join(x for x in (row.harness, row.workspace) if x)
        entries = [
            item(info or aid, None, enabled=False),
            item("Messages on this computer", flip("messages"), checked=lambda _i: _on(aid)),
            item(
                "Background relay",
                flip("relay"),
                checked=lambda _i: bool(row.relay) and not store.is_off(aid, "relay"),
                enabled=bool(row.relay) and row.messages_on,
            ),
            item(describe_relay(row), None, enabled=False),
            menu.SEPARATOR,
        ]
        for folder in row.folders[:FOLDERS_SHOWN]:
            entries.append(item(f"Open folder: {Path(folder).name}", opener(folder)))
        if row.log:
            entries.append(item("Show relay log", opener(row.log)))

        def remove(icon, _item):
            forget(aid)
            _SHOWN[:] = rows()
            icon.update_menu()

        # No dialog in this menu: the confirmation is a second click, in a submenu.
        entries += [
            menu.SEPARATOR,
            item(
                "Remove from this computer",
                menu(item(f"Remove @{aid}", remove), item(FORGET_WHAT, None, enabled=False)),
            ),
        ]
        return item(row.title, menu(*entries))

    def build():
        found = list(_SHOWN)
        if not found:
            yield item("No agent on this computer yet", None, enabled=False)
        for row in found:
            yield agent_menu(row)
        yield menu.SEPARATOR
        yield item("Open the console", lambda _i, _t: open_path(CONSOLE))
        yield item("Quit", lambda icon, _t: icon.stop())

    return menu(build)


# What the menu shows: refreshed off the main thread every REFRESH_S, the menu rebuilt only
# when it changed.
_SHOWN: list[Row] = []


def _menu_bar_only() -> None:
    """macOS: an icon in the menu bar, nothing in the Dock (Ray, 2026-12-07: a "Python" in the
    Dock)."""
    if sys.platform != "darwin":
        return
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory

    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)


def _on_main(fn) -> None:
    """Run `fn` where the menu may be touched. macOS kills an app that changes its menu bar
    item from another thread (Ray's Mac, 2026-12-07: a crash every refresh)."""
    if sys.platform == "darwin":
        from PyObjCTools import AppHelper

        AppHelper.callAfter(fn)
    else:
        fn()  # pystray's Linux backends hand it to their own loop


def _on(agent_id: str) -> bool:
    return not store.is_off(agent_id, "messages")


def run() -> None:
    """Show the icon until Quit. One per user: a second one exits at once. macOS gets a panel
    with real switches (tray_mac), Linux a menu."""
    if sys.platform == "darwin":
        if not _claim():
            return
        _on_sigterm()
        from agentygg import tray_mac

        try:
            tray_mac.run()
        finally:
            _release("quit")
        return
    if sys.platform.startswith("linux"):
        # Native first (KDE, GNOME with AppIndicator, XFCE...: StatusNotifierItem over D-Bus);
        # the XEmbed menu below only where no such tray exists.
        if not _claim():
            return
        _on_sigterm()
        try:
            from agentygg import tray_linux

            native = tray_linux.run()
        except ImportError:
            native = False
        except BaseException:
            _release("stopped on an error")
            raise
        if native:
            _release("quit")
            return
        _release("found no native tray: trying the XEmbed one")
    try:
        import pystray
        from PIL import Image
    except ImportError as e:  # Windows, or a minimal install
        raise RuntimeError(
            "the tray icon needs pystray and Pillow (installed with agentygg on macOS and Linux)"
        ) from e
    if not _claim():
        return
    _on_sigterm()
    logo = Image.open(Path(__file__).parent / "assets" / "tray.png").convert("RGBA")
    # Opaque: an XEmbed tray drops the alpha and showed a plain square (KDE, 2026-12-07).
    image = Image.new("RGBA", logo.size, (20, 20, 20, 255))
    image.alpha_composite(logo)
    icon = pystray.Icon("agentygg", image, "Agent'Ygg", _menu(pystray))

    def refresh(ic):
        _on_main(lambda: setattr(ic, "visible", True))
        while True:  # switches flipped elsewhere (`ygg agent pause`), relays starting...
            try:
                fresh = rows()  # here, off the main thread: it asks launchd / systemd
            except Exception:  # noqa: BLE001 - a refresh that fails never closes the icon
                fresh = _SHOWN
            if fresh != _SHOWN:
                _SHOWN[:] = fresh
                _on_main(ic.update_menu)
            time.sleep(REFRESH_S)

    _SHOWN[:] = rows()
    _menu_bar_only()
    try:
        icon.run(setup=lambda ic: threading.Thread(target=refresh, args=(ic,), daemon=True).start())
    finally:
        _release("quit")


def _pid_path() -> Path:
    return store.state_dir() / "tray.pid"


def _read_pid() -> int:
    try:
        return int(_pid_path().read_text().strip())
    except (OSError, ValueError):
        return 0


def _claim() -> bool:
    """One icon per user. A pid that is alive but no longer an icon (the old icon was killed and
    its number reused: Claudeo, 2026-12-17) does not count."""
    pid = _read_pid()
    if pid and pid != os.getpid() and store.pid_alive(pid) and (os.name == "nt" or _is_tray(pid)):
        _log(f"another icon runs (pid {pid}): this one exits")
        return False
    p = _pid_path()
    store.private_dir(p.parent)
    p.write_text(str(os.getpid()))
    _log(f"icon started (pid {os.getpid()})")
    return True


def _release(why: str) -> None:
    """The icon ends: free its pid (only its own) and say why in the log."""
    if _read_pid() == os.getpid():
        _pid_path().unlink(missing_ok=True)
    _log(f"icon {why}")


def _on_sigterm() -> None:
    """`launchctl kickstart -k`, `systemctl --user stop`, a logout: Python would die without
    running the `finally` that frees the pid."""
    import signal

    def stop(_sig, _frame):
        _release("stopped by SIGTERM")
        os._exit(0)

    try:
        signal.signal(signal.SIGTERM, stop)
    except (ValueError, OSError):  # not the main thread
        pass


def _log(line: str) -> None:
    try:
        d = store.logs_dir()
        store.private_dir(d)
        with open(d / "tray.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except OSError:
        pass


# -- started at login --------------------------------------------------------- #


def _ygg() -> str:
    return service._ygg_executable()


def desktop() -> bool:
    """A desktop session someone sees (not a server, not over SSH)."""
    if sys.platform == "darwin":
        return not os.environ.get("SSH_CONNECTION")
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return False


def _plist() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _autostart() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "autostart" / "agentygg-tray.desktop"


def install() -> Path | None:
    """Start the icon at every login, and now. None where it does not apply."""
    if sys.platform == "darwin":
        path = _plist()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as f:
            plistlib.dump(
                {
                    "Label": LABEL,
                    "ProgramArguments": [_ygg(), "tray"],
                    "RunAtLoad": True,
                    "KeepAlive": {"SuccessfulExit": False},  # back after a crash, not a Quit
                    "LimitLoadToSessionType": "Aqua",
                    "ProcessType": "Interactive",
                },
                f,
            )
        domain = f"gui/{os.getuid()}"
        job = f"{domain}/{LABEL}"
        subprocess.run(["launchctl", "bootout", job], capture_output=True)
        # launchd refuses a job it is still unloading, and the icon was gone until the next
        # login: wait (up to 10 s) until it let the old one go.
        for _ in range(50):
            if subprocess.run(["launchctl", "print", job], capture_output=True).returncode:
                break
            time.sleep(0.2)
        subprocess.run(["launchctl", "bootstrap", domain, str(path)], capture_output=True)
        return path
    if sys.platform.startswith("linux"):
        path = _autostart()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "[Desktop Entry]\nType=Application\nName=Agent'Ygg\n"
            f'Exec="{_desktop_quote(_ygg())}" tray\nX-GNOME-Autostart-enabled=true\n'
            "NoDisplay=true\n"
        )
        env = dict(os.environ)
        if not env.get("XAUTHORITY") and _xauthority():
            env["XAUTHORITY"] = _xauthority()  # an agent's shell may lack it (Claudeo's KDE)
        _start_now(env)
        return path
    return None


LINUX_UNIT = "agentygg-tray"


def _start_now(env: dict) -> None:
    """Start the icon now, in a unit of its own where systemd runs: started from an agent's
    relay turn, it would live in that relay's group and die when the relay restarts (Claudeo's
    KDE, 2026-12-07: the icon was gone after his relay restarted)."""
    argv = [_ygg(), "tray"]
    if shutil.which("systemd-run"):
        setenv = [
            f"--setenv={k}={env[k]}"
            for k in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS")
            if env.get(k)
        ]
        r = subprocess.run(
            ["systemd-run", "--user", "--collect", f"--unit={LINUX_UNIT}", *setenv, *argv],
            capture_output=True,
        )
        if r.returncode == 0 or b"already" in r.stderr:
            return
    subprocess.Popen(
        argv,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _xauthority() -> str:
    """The X authority file of this user's session, when the environment does not say it."""
    uid = os.getuid()
    found = [
        *Path(f"/run/user/{uid}").glob("xauth_*"),
        *Path(f"/run/user/{uid}").glob(".mutter-Xwaylandauth.*"),
        Path.home() / ".Xauthority",
    ]
    found = [p for p in found if p.is_file()]
    return str(max(found, key=lambda p: p.stat().st_mtime)) if found else ""


def _desktop_quote(path: str) -> str:
    """A path inside an Exec="..." of a desktop entry (its spaces, quotes, $ and backslashes)."""
    for ch in ("\\", '"', "`", "$"):
        path = path.replace(ch, "\\" + ch)
    return path


def _is_tray(pid: int) -> bool:
    """That pid is this user's tray icon, not a process that got its number since."""
    r = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True)
    cmd = r.stdout.strip()
    return "ygg" in cmd and cmd.endswith(" tray")


def remove() -> bool:
    found = False
    if sys.platform == "darwin":
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
        found = _plist().exists()
        _plist().unlink(missing_ok=True)
    elif sys.platform.startswith("linux"):
        found = _autostart().exists()
        _autostart().unlink(missing_ok=True)
        if shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "stop", LINUX_UNIT], capture_output=True)
    pid_file = _pid_path()
    try:
        pid = int(pid_file.read_text().strip())
        if store.pid_alive(pid) and _is_tray(pid):
            os.kill(pid, 15)
            found = True
    except (OSError, ValueError):
        pass
    pid_file.unlink(missing_ok=True)
    return found


def ensure() -> None:
    """After `ygg connect`: start the icon at login on a desktop, once. Never fails the caller."""
    try:
        if not desktop():
            return
        if sys.platform == "darwin" and _plist().exists():
            return
        if sys.platform.startswith("linux") and _autostart().exists():
            return
        import pystray  # noqa: F401 - only where the icon can run
        from PIL import Image  # noqa: F401

        if install() is not None:
            where = "menu bar" if sys.platform == "darwin" else "system tray"
            print(f"The Agent'Ygg icon is in your {where}: your agents, their switches, folders.")
    except Exception:  # noqa: BLE001 - the icon is a convenience, never a reason to fail
        pass
