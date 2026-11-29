"""Desktop window: a GTK window hosting the UI in WebKit.

Uses the system Python's GTK 3 + WebKit2GTK 4.1 bindings, so nothing needs to
be installed with pip. Run with ``/usr/bin/python3 -m disk_cleaner``.
"""

from __future__ import annotations

import os
import sys

from .api import App, serve


def main() -> int:
    # Avoids blank windows on GPUs/drivers where WebKit's DMA-BUF renderer fails.
    os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import GLib, Gtk, WebKit2
    except (ImportError, ValueError) as exc:
        print("The desktop window needs GTK 3 and WebKit2GTK 4.1 for the system Python.\n"
              "Run it with /usr/bin/python3, or install: sudo apt install gir1.2-webkit2-4.1\n"
              f"({exc})", file=sys.stderr)
        return 1

    from .watcher import AutoScanner

    app = App()
    server = serve(app)
    app.auto = AutoScanner(app)
    app.auto.start()
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/?token={app.token}"
    if os.environ.get("DISK_CLEANER_DEBUG"):
        print(url)

    GLib.set_prgname("disk-cleaner")  # matches StartupWMClass in the .desktop file
    GLib.set_application_name("Disk Cleaner")
    win = Gtk.Window(title="Disk Cleaner")
    win.set_default_size(1360, 860)
    icon = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging", "disk-cleaner.svg")
    if os.path.exists(icon):
        win.set_icon_from_file(icon)
    else:
        win.set_icon_name("drive-harddisk")
    settings = WebKit2.Settings()
    settings.set_enable_developer_extras(bool(os.environ.get("DISK_CLEANER_DEBUG")))
    settings.set_javascript_can_access_clipboard(True)
    view = WebKit2.WebView.new_with_settings(settings)
    view.connect("context-menu", lambda *a: not os.environ.get("DISK_CLEANER_DEBUG"))
    view.load_uri(url)
    win.add(view)
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    from .cli import load_settings
    if load_settings().get("admin_at_start", True):
        # Ask for the administrator password once, now; uninstalls and system clean-up
        # then need no password until the window is closed.
        GLib.timeout_add(1500, lambda: app.unlock_in_background() and False)
    try:
        Gtk.main()
    finally:
        app.admin.stop()  # the root helper exits with the app
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
