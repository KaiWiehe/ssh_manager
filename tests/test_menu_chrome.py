from __future__ import annotations

import tkinter as tk

import pytest

from ssh_manager_app import ui_chrome
from ssh_manager_app.models import default_settings
from ssh_manager_app.ui import configure_app_styles


def test_submenu_placement_uses_outer_panel_edges_and_flips_on_right():
    screen = (0, 0, 1000, 700)
    assert ui_chrome._popup_origin(295, 175, 140, 180, screen, (100, 300)) == (300, 175)
    assert ui_chrome._popup_origin(995, 680, 140, 180, screen, (800, 1000)) == (660, 520)


@pytest.fixture
def root(monkeypatch):
    from ssh_manager_app import ui

    if ui.BootstrapStyle is not None:
        monkeypatch.setattr(ui.BootstrapStyle, "instance", None)
    root = tk.Tk()
    root.geometry("480x280+30+40")
    root.settings = default_settings()
    configure_app_styles(root)
    root.update()
    yield root
    root.destroy()


def test_windows_popups_map_full_content_before_first_opaque_frame(root, monkeypatch):
    if root.tk.call("tk", "windowingsystem") != "win32":
        pytest.skip("HWND clipping and opacity are Windows-specific")
    painted = []
    real_round = ui_chrome.round_popup
    real_paint = ui_chrome._paint_popup
    published = []

    def observe_round(window, radius):
        shell = next(iter(window.winfo_children()))
        left, top, width, height = window._menu_bounds
        assert window.winfo_ismapped()
        assert float(window.attributes("-alpha")) == 0.0
        assert (window.winfo_width(), window.winfo_height()) == (width, height)
        assert shell._background.width() == width
        assert shell._background.height() == height
        # Both the background and the complete row list already have native
        # geometry when the rounded region is applied.
        canvas_items = shell.find_all()
        assert [shell.type(item) for item in canvas_items] == ["image", "window"]
        viewport, = shell.winfo_children()
        topmost = viewport.winfo_children()[0]
        rows = topmost.winfo_children()[0].winfo_children()
        assert len(rows) >= 1 and all(row.winfo_ismapped() for row in rows)
        painted.append((left, top, width, height))
        return real_round(window, radius)

    def observe_paint(window):
        assert float(window.attributes("-alpha")) == 0.0
        assert window._menu_bounds in painted
        published.append(window)
        return real_paint(window)

    monkeypatch.setattr(ui_chrome, "round_popup", observe_round)
    monkeypatch.setattr(ui_chrome, "_paint_popup", observe_paint)
    invoked = []
    menu = tk.Menu(root, tearoff=False)
    submenu = tk.Menu(menu, tearoff=False)
    submenu.add_command(label="Unteraktion", command=lambda: invoked.append(True))
    menu.add_command(label="Erstaktion", command=lambda: invoked.append(False))
    menu.add_cascade(label="Untermenü", menu=submenu)
    menu.add_separator()
    menu.add_command(label="Andere Aktion", state="disabled")
    popup = ui_chrome.post_menu(menu, 150, 100)
    try:
        assert len(painted) == 1
        parent_window, _, parent_rows, _, _ = popup.panels[0]
        assert float(parent_window.attributes("-alpha")) == 1.0
        parent_row = dict(parent_rows)[1]
        popup._activate(0, 1)
        assert len(painted) == 2
        child_window, _, child_rows, _, _ = popup.panels[1]
        assert published == [parent_window, child_window]
        assert float(child_window.attributes("-alpha")) == 1.0
        assert child_window.winfo_rootx() == parent_window.winfo_rootx() + parent_window.winfo_width()
        assert child_rows[0][1].winfo_rooty() == parent_row.winfo_rooty()
        child_rows[0][1].invoke()
        assert invoked == [True]
        assert popup.closed and root.grab_current() is None
    finally:
        popup.close()
