"""The tray icon on macOS: a panel under the menu bar icon (Ray, 2026-12-07: coloured state
LEDs, real on/off switches that show their new state at once, no menu to reopen).

Each agent of this machine is a row: its LED (green: on; orange: paused here; red: its relay is
stopped), its name, harness and state, two switches (messages on this computer, background
relay) and buttons for its folder and its relay's log. The panel refreshes while it is open.
"""

from __future__ import annotations

from pathlib import Path

import objc
from AppKit import (
    NSAlert,
    NSAlertFirstButtonReturn,
    NSApp,
    NSBox,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSButton,
    NSColor,
    NSFont,
    NSFontWeightSemibold,
    NSImage,
    NSLayoutAttributeCenterY,
    NSLayoutAttributeLeading,
    NSMinYEdge,
    NSPopover,
    NSPopoverBehaviorTransient,
    NSStackView,
    NSStatusBar,
    NSSwitch,
    NSTextField,
    NSUserInterfaceLayoutOrientationHorizontal,
    NSUserInterfaceLayoutOrientationVertical,
    NSVariableStatusItemLength,
    NSView,
    NSViewController,
)
from Foundation import NSObject, NSTimer
from PyObjCTools import AppHelper

from agentygg import store, tray

WIDTH = 360
REFRESH_S = 3.0


def led_color(row: tray.Row):
    if row.led == "blue":
        return NSColor.colorWithSRGBRed_green_blue_alpha_(0x4F / 255, 0x9C / 255, 0xF0 / 255, 1)
    return {
        "green": NSColor.systemGreenColor,
        "orange": NSColor.systemOrangeColor,
        "red": NSColor.systemRedColor,
    }[row.led]()


def state_text(row: tray.Row) -> str:
    if not row.messages_on:
        return "Paused on this computer"
    return {
        "": "Live sessions only",
        "running": "Relay on",
        "stopped": "Relay stopped",
        "paused": "Live sessions only",
    }[row.relay]


def _label(text: str, size: float = 13, bold: bool = False, secondary: bool = False):
    f = NSTextField.labelWithString_(text)
    f.setFont_(
        NSFont.systemFontOfSize_weight_(size, NSFontWeightSemibold)
        if bold
        else NSFont.systemFontOfSize_(size)
    )
    if secondary:
        f.setTextColor_(NSColor.secondaryLabelColor())
    return f


def _row_stack(views, spacing=8, vertical=False):
    s = NSStackView.stackViewWithViews_(views)
    s.setOrientation_(
        NSUserInterfaceLayoutOrientationVertical
        if vertical
        else NSUserInterfaceLayoutOrientationHorizontal
    )
    s.setSpacing_(spacing)
    s.setAlignment_(NSLayoutAttributeLeading if vertical else NSLayoutAttributeCenterY)
    return s


def _led(color):
    v = NSBox.alloc().init()
    v.setBoxType_(4)  # custom: a plain filled shape
    v.setBorderWidth_(0)
    v.setFillColor_(color)
    v.setCornerRadius_(5)
    v.setTitlePosition_(0)  # no title
    v.widthAnchor().constraintEqualToConstant_(10).setActive_(True)
    v.heightAnchor().constraintEqualToConstant_(10).setActive_(True)
    return v


def _spacer():
    v = NSView.alloc().init()
    v.setContentHuggingPriority_forOrientation_(1, 0)
    return v


class Panel(NSObject):
    """The status item, its panel and what the panel's controls do."""

    def init(self):
        self = objc.super(Panel, self).init()
        if self is None:
            return None
        self.shown_rows = []
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        image = NSImage.alloc().initWithContentsOfFile_(
            str(Path(tray.__file__).parent / "assets" / "tray.png")
        )
        image.setSize_((18, 18))
        button = self.item.button()
        button.setImage_(image)
        button.setToolTip_("Agent'Ygg")
        button.setTarget_(self)
        button.setAction_("togglePanel:")
        self.popover = NSPopover.alloc().init()
        self.popover.setBehavior_(NSPopoverBehaviorTransient)
        self.controller = NSViewController.alloc().init()
        self.controller.setView_(NSView.alloc().initWithFrame_(((0, 0), (WIDTH, 100))))
        self.popover.setContentViewController_(self.controller)
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            REFRESH_S, self, "tick:", None, True
        )
        return self

    # -- actions ------------------------------------------------------------- #

    def togglePanel_(self, sender):
        if self.popover.isShown():
            self.popover.performClose_(sender)
            return
        self.rebuild(tray.rows())
        NSApp.activateIgnoringOtherApps_(True)
        self.popover.showRelativeToRect_ofView_preferredEdge_(sender.bounds(), sender, NSMinYEdge)

    def tick_(self, _timer):
        if self.popover.isShown():
            fresh = tray.rows()
            if fresh != self.shown_rows:
                self.rebuild(fresh)

    def flip_(self, sender):
        aid, switch = str(sender.identifier()).split("|", 1)
        store.set_off(aid, switch, sender.state() == 0)
        self.rebuild(tray.rows())

    def openFolder_(self, sender):
        tray.open_path(str(sender.identifier()))

    def trash_(self, sender):
        aid = str(sender.identifier())
        self.popover.performClose_(None)
        alert = NSAlert.alloc().init()
        alert.setMessageText_(f"Remove @{aid} from this computer?")
        alert.setInformativeText_(tray.FORGET_WHAT)
        alert.addButtonWithTitle_("Remove")
        alert.addButtonWithTitle_("Cancel")
        alert.buttons()[0].setHasDestructiveAction_(True)
        NSApp.activateIgnoringOtherApps_(True)
        if alert.runModal() == NSAlertFirstButtonReturn:
            tray.forget(aid)
        self.rebuild(tray.rows())

    def openConsole_(self, _sender):
        self.popover.performClose_(None)
        tray.open_path(tray.CONSOLE)

    def quit_(self, _sender):
        NSApp.terminate_(None)

    # -- the panel ----------------------------------------------------------- #

    @objc.python_method
    def _switch(self, aid: str, which: str, on: bool, enabled: bool = True):
        sw = NSSwitch.alloc().init()
        sw.setState_(1 if on else 0)
        sw.setEnabled_(enabled)
        sw.setIdentifier_(f"{aid}|{which}")
        sw.setTarget_(self)
        sw.setAction_("flip:")
        sw.setControlSize_(1)  # small
        return sw

    @objc.python_method
    def _icon_button(self, symbol: str, tip: str, target: str):
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, tip)
        b = NSButton.buttonWithImage_target_action_(img, self, "openFolder:")
        b.setBordered_(False)
        b.setToolTip_(tip)
        b.setIdentifier_(target)
        return b

    @objc.python_method
    def _trash_button(self, aid: str):
        tip = "Remove from this computer"
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_("trash", tip)
        b = NSButton.buttonWithImage_target_action_(img, self, "trash:")
        b.setBordered_(False)
        b.setToolTip_(tip)
        b.setIdentifier_(aid)
        return b

    @objc.python_method
    def _agent(self, row: tray.Row):
        title = _row_stack(
            [
                _led(led_color(row)),
                _label(row.name or row.agent_id, bold=True),
                _label(f"@{row.agent_id}", size=12, secondary=True),
                _spacer(),
                *(
                    [self._icon_button("folder", f"Open {row.folders[0]}", row.folders[0])]
                    if row.folders
                    else []
                ),
                *([self._icon_button("doc.text", "Relay log", row.log)] if row.log else []),
                self._trash_button(row.agent_id),
            ]
        )
        title.widthAnchor().constraintEqualToConstant_(WIDTH - 32).setActive_(True)
        harness = row.harness if row.harness != row.name else ""  # "Claude Code · Claude Code"
        info = " · ".join(x for x in (harness, row.workspace, state_text(row)) if x)
        switches = _row_stack(
            [
                _label("Messages", size=12, secondary=True),
                self._switch(row.agent_id, "messages", row.messages_on),
                _label("Relay", size=12, secondary=True),
                self._switch(row.agent_id, "relay", row.relay_on, enabled=bool(row.relay) and row.messages_on),
            ],
            spacing=6,
        )
        return _row_stack(
            [title, _label(info, size=11.5, secondary=True), switches], spacing=6, vertical=True
        )

    @objc.python_method
    def rebuild(self, rows):
        self.shown_rows = rows
        views = []
        if not rows:
            views.append(_label("No agent on this computer yet.", secondary=True))
        views += [self._agent(r) for r in rows]
        console = NSButton.buttonWithTitle_target_action_("Console", self, "openConsole:")
        quit_ = NSButton.buttonWithTitle_target_action_("Quit", self, "quit:")
        footer = _row_stack([console, _spacer(), quit_])
        footer.widthAnchor().constraintEqualToConstant_(WIDTH - 32).setActive_(True)
        views.append(footer)
        stack = _row_stack(views, spacing=14, vertical=True)
        stack.setEdgeInsets_((16, 16, 14, 16))
        size = stack.fittingSize()
        stack.setFrame_(((0, 0), (WIDTH, size.height)))
        self.controller.setView_(stack)
        self.popover.setContentSize_((WIDTH, size.height))


_PANEL = None


def run() -> None:
    global _PANEL
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # no Dock icon
    _PANEL = Panel.alloc().init()
    AppHelper.runEventLoop()
