"""The little icon in the menu bar / system tray (Open / Quit) and the Dock icon switch.
macOS: NSStatusItem. Linux (Mint/Cinnamon, GNOME with extension, KDE...): an AppIndicator icon. Anything else: every call does nothing.

While the window is hidden the app has no Dock icon (policy "accessory"), so the menu-bar icon is the way back in.
AppKit must be touched from the main thread, so everything goes through call_on_main.
"""
from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

log = logging.getLogger("backupdrop")
LINUX = sys.platform.startswith("linux")
WINDOWS = sys.platform.startswith("win")
MAC = sys.platform == "darwin"
ICON_DIR = Path(__file__).resolve().parent / "ui" / "assets"  # holds logo.png → icon name "logo"


def call_on_main(fn) -> None:
    if WINDOWS:  # pywebview's window calls are thread-safe there; pystray has its own thread
        try:
            fn()
        except Exception:
            log.exception("call failed")
        return
    if LINUX:
        try:
            from gi.repository import GLib
            GLib.idle_add(lambda: (fn(), False)[1])  # run once, on the GTK thread
        except Exception:
            try:
                fn()
            except Exception:
                log.exception("main-thread call failed")
        return
    try:
        from PyObjCTools import AppHelper
        AppHelper.callAfter(fn)
    except Exception:  # no PyObjC (not a Mac): just run it
        try:
            fn()
        except Exception:
            log.exception("main-thread call failed")


DOCK_MANAGED = True  # False in applet mode: the applet owns the Dock icon, this process never shows one


def set_dock_visible(visible: bool, activate: bool = False, force: bool = False) -> None:
    if not MAC:
        return  # no Dock outside macOS
    if not DOCK_MANAGED and not force:
        if visible and activate:
            activate_app()
        return

    def go():
        try:
            from AppKit import NSApplication
            app = NSApplication.sharedApplication()
            app.setActivationPolicy_(0 if visible else 1)  # 0 = regular (Dock + menu), 1 = accessory (menu-bar icon only)
            if visible and activate:
                app.activateIgnoringOtherApps_(True)
        except Exception as error:
            log.info("dock policy not changed: %s", error)
    call_on_main(go)


def activate_app() -> None:
    if not MAC:
        return

    def go():
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception as error:
            log.info("app not activated: %s", error)
    call_on_main(go)


def _short_time(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "<1λ"
    return f"{minutes}λ" if minutes < 60 else f"{minutes // 60}ώ{minutes % 60:02d}λ"


def describe(engine: dict) -> tuple:
    """(short text next to the icon, lines for the menu) from Engine.status()."""
    cur, last, queued = engine.get("current"), engine.get("last"), engine.get("queued") or 0
    if not cur:
        if not last:
            return "", ["Σε αναμονή"]
        ok = last.get("ok")
        when = time.strftime("%d/%m %H:%M", time.localtime(last.get("time", 0)))
        lines = ["Σε αναμονή", f"{'✅' if ok else '⚠️'} {last.get('label', '')} · {when}"]
        if not ok:
            lines.append(str(last.get("summary", ""))[:80])
        return ("" if ok else "⚠️"), lines
    if cur.get("uploading"):
        percent = int(cur.get("percent") or 0)
        eta, speed = cur.get("eta"), cur.get("speed")
        title = f"{percent}%" + (f" · {_short_time(eta)}" if eta is not None else "")
        lines = [f"Ανεβαίνει: {cur.get('label', '')} · {percent}%"]
        if eta is not None and speed:
            rate = f"{speed / 1048576:.1f} MB/s" if speed >= 1048576 else f"{speed / 1024:.0f} KB/s"
            lines.append(f"Απομένουν ~{_short_time(eta)} · {rate}")
        else:
            lines.append("Υπολογίζω τον χρόνο…")
    else:  # reading, comparing, zipping
        steps = cur.get("steps") or []
        title = "zip…"
        lines = [f"Ετοιμάζει: {cur.get('label', '')}"]
        if steps:
            lines.append(f"{steps[-1].get('title', '')} {steps[-1].get('detail', '')}".strip()[:80])
    if queued:
        lines.append(f"Σε ουρά: {queued} ακόμα")
    return title, lines


STATUS_LINES = 3


class Tray:
    def __init__(self, on_open, on_quit, on_power_off=None):
        self._on_open, self._on_quit, self._on_power_off = on_open, on_quit, on_power_off
        self._item = None
        self._target = None
        self._rows: list = []  # the status lines at the top of the menu
        self._separator = None
        self._shown = None

    def update(self, title: str, lines: list) -> None:
        """Show what is going on: `title` next to the icon, `lines` in the menu. Main thread only (use call_on_main)."""
        if self._item is None or (title, lines) == self._shown:
            return
        self._shown = (title, list(lines))
        try:
            if WINDOWS:  # no text next to a Windows tray icon: the tooltip and the menu carry it
                self._item.title = "\n".join(["Backup Drop"] + lines)[:127]
                self._item.update_menu()
                return
            for index, row in enumerate(self._rows):
                text = lines[index] if index < len(lines) else ""
                if LINUX:
                    row.set_label(text)
                    row.set_visible(bool(text))
                else:
                    row.setTitle_(text)
                    row.setHidden_(not text)
            if LINUX:
                self._item.set_label(title, "")
            else:
                button = self._item.button()
                button.setTitle_(f" {title}" if title else "")
                button.setToolTip_("\n".join(lines))
        except Exception:
            log.info("tray status not updated", exc_info=True)

    @property
    def usable(self) -> bool:
        """True when there really is an icon the user can click to get the window back. Without one, closing the window must quit."""
        return self._item is not None

    def _install_windows(self) -> None:
        import pystray
        from PIL import Image
        image = Image.open(ICON_DIR / "logo.png").convert("RGBA").resize((64, 64))
        on_open, on_quit = self._on_open, self._on_quit
        def row(index):
            def text(_item):
                lines = self._shown[1] if self._shown else []
                return lines[index] if index < len(lines) else ""
            return pystray.MenuItem(text, None, enabled=False, visible=lambda item: bool(text(item)))
        menu = pystray.Menu(
            *[row(i) for i in range(STATUS_LINES)],
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Άνοιγμα Backup Drop", lambda icon, item: on_open(), default=True),  # a click on the icon opens the window
            pystray.MenuItem("Έξοδος", lambda icon, item: on_quit()),
        )
        icon = pystray.Icon("backup-drop", image, "Backup Drop", menu)
        icon.run_detached()
        self._item = icon

    def close(self) -> None:
        """Windows keeps a ghost icon in the notification area until the mouse passes over it, unless it is removed on exit."""
        if WINDOWS and self._item is not None:
            try:
                self._item.stop()
            except Exception:
                log.info("tray icon not removed", exc_info=True)

    def _install_linux(self) -> None:
        import gi
        indicator_module = None
        for name in ("AyatanaAppIndicator3", "AppIndicator3"):
            try:
                gi.require_version(name, "0.1")
                import importlib
                indicator_module = importlib.import_module(f"gi.repository.{name}")
                break
            except (ValueError, ImportError, AttributeError):
                continue
        if indicator_module is None:
            raise RuntimeError("no AppIndicator library (install gir1.2-ayatanaappindicator3-0.1)")
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        on_open, on_quit = self._on_open, self._on_quit
        menu = Gtk.Menu()
        rows = [Gtk.MenuItem(label="") for _ in range(STATUS_LINES)]
        for entry in rows:
            entry.set_sensitive(False)
            menu.append(entry)
        menu.append(Gtk.SeparatorMenuItem())
        for title, action in (("Άνοιγμα Backup Drop", on_open), (None, None), ("Έξοδος", on_quit)):
            entry = Gtk.SeparatorMenuItem() if title is None else Gtk.MenuItem(label=title)
            if action:
                entry.connect("activate", lambda _w, fn=action: fn())
            menu.append(entry)
        menu.show_all()
        for entry in rows:
            entry.set_visible(False)
        self._rows = rows
        indicator = indicator_module.Indicator.new_with_path(
            "backup-drop", "logo", indicator_module.IndicatorCategory.APPLICATION_STATUS, str(ICON_DIR))
        indicator.set_status(indicator_module.IndicatorStatus.ACTIVE)
        indicator.set_title("Backup Drop")
        indicator.set_menu(menu)
        # left click: most desktops show the menu; Open is also the first entry
        self._item, self._target = indicator, menu  # keep references or the icon disappears

    def install(self) -> None:
        """Main thread only (use call_on_main). Safe to call twice."""
        if self._item is not None:
            return
        if LINUX or WINDOWS:
            try:
                self._install_windows() if WINDOWS else self._install_linux()
            except Exception as error:
                log.info("tray icon not installed: %s", error)
            return
        try:
            from AppKit import NSImage, NSMenu, NSMenuItem, NSStatusBar, NSVariableStatusItemLength
            from Foundation import NSObject
            on_open, on_quit = self._on_open, self._on_quit

            class BackupDropMenuTarget(NSObject):
                def openWindow_(self, sender):
                    on_open()

                def quitApp_(self, sender):
                    on_quit()

            self._target = BackupDropMenuTarget.alloc().init()
            item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
            button = item.button()
            image = None
            try:
                image = NSImage.imageWithSystemSymbolName_accessibilityDescription_("arrow.down.circle", "Backup Drop")
            except Exception:
                image = None
            if image is not None:
                image.setTemplate_(True)
                button.setImage_(image)
            else:
                button.setTitle_("BD")
            button.setImagePosition_(2)  # NSImageLeft: the icon stays, the text goes beside it
            menu = NSMenu.alloc().init()
            rows = []
            for _ in range(STATUS_LINES):  # no action = greyed out, only for reading
                entry = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("", None, "")
                entry.setHidden_(True)
                menu.addItem_(entry)
                rows.append(entry)
            menu.addItem_(NSMenuItem.separatorItem())
            self._rows = rows
            for title, action in (("Άνοιγμα Backup Drop", "openWindow:"), (None, None), ("Έξοδος", "quitApp:")):
                if title is None:
                    menu.addItem_(NSMenuItem.separatorItem())
                    continue
                entry = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
                entry.setTarget_(self._target)
                menu.addItem_(entry)
            item.setMenu_(menu)
            self._item = item  # keep a reference or macOS removes the icon
            if self._on_power_off:
                # Logout/shutdown must never be blocked by "hide instead of close", or macOS shows "Backup Drop interrupted shutdown".
                from AppKit import NSWorkspace
                self._observer = NSWorkspace.sharedWorkspace().notificationCenter().addObserverForName_object_queue_usingBlock_(
                    "NSWorkspaceWillPowerOffNotification", None, None, lambda note: self._on_power_off())
        except Exception as error:
            log.info("menu-bar icon not installed: %s", error)
