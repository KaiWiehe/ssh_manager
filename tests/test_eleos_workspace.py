"""Exercise the actual desktop UI without opening an SSH connection."""

from pathlib import Path
from unittest.mock import Mock
import os

from PIL import ImageGrab

from ssh_manager_app.models import Session, default_settings
from ssh_manager_app.themes import ELEOS_ACCENT, appearance_accent


def _screenshot(window, filename):
    output = os.environ.get("SSH_ELEOS_PREVIEW_DIR")
    if output:
        window.update()
        window.lift()
        window.update()
        ImageGrab.grab(window=window.winfo_id()).save(Path(output) / filename)


def test_eleos_workspace_uses_real_checked_tree_and_restart_editor(monkeypatch):
    import ssh_manager as entry
    from ssh_manager_app import actions_ui, secret_scripts

    sessions = [
        Session(f"eleos-{i}", f"Testserver {i:02}", ["Lab", "Web"], f"test{i}.invalid", "tester", source="app")
        for i in range(1, 31)
    ]
    readers = {
        "load_settings": default_settings,
        "load_app_sessions": lambda: sessions,
        "load_notes": lambda: {},
        "load_ssh_config_sessions": list,
        "load_filezilla_config_sessions": list,
        "load_ui_state": lambda: ({s.folder_key for s in sessions}, {}, {}),
    }
    for name, reader in readers.items():
        monkeypatch.setattr(entry, name, reader)
    monkeypatch.setattr(secret_scripts, "secure_legacy_scripts", lambda _: None)
    monkeypatch.setattr(actions_ui, "persist_ui_state", lambda _: None)
    monkeypatch.setattr(entry, "RegistryReader", lambda: Mock(load_sessions=list))
    app = entry.SSHManagerApp()
    errors = []
    app.report_callback_exception = lambda *exc: errors.append(exc)
    try:
        app.geometry("1180x800+25+25")
        app.update()
        assert appearance_accent(app.settings.appearance) == ELEOS_ACCENT
        assert tuple(map(str, app._session_area.panes())) == (str(app._tree),)
        assert app._tree.winfo_width() > 1070
        assert app._tree.winfo_height() > 470
        assert len(app._tree.get_selected_sessions()) == 0
        app._tree.expand_all()
        app.update()
        tree = app._tree._tv
        folder = tree.get_children()[0]
        x, y, width, height = tree.bbox(folder, "#0")
        y += height // 2
        checkbox_x = next(pos for pos in range(x, x + width) if tree.identify_element(pos, y).endswith("image"))
        tree.event_generate("<ButtonPress-1>", x=checkbox_x, y=y)
        tree.event_generate("<ButtonRelease-1>", x=checkbox_x, y=y)
        assert len(app._tree.get_selected_sessions()) == 30
        assert tree.item(folder, "image") == (str(app._tree._img_checked),)
        first = next(iter(app._tree._item_to_session))
        app._tree._toggle(first)
        assert tree.item(folder, "image") == (str(app._tree._img_mixed),)
        app._tree._toggle(first)
        app._search_var.set("Testserver 30")
        app.update()
        app._search_var.set("")
        app.update()
        assert len(app._tree.get_selected_sessions()) == 30
        app._tree.expand_all()
        _screenshot(app, "eleos-desktop.png")
        app._mass_restart_button.invoke()
        app.update()
        restart = next(widget for widget in app.winfo_children() if getattr(widget, "title", lambda: "")() == "Massen-Neustarts")
        assert len(restart.target_table.rows) == 30
        restart.target_table.rows[0].environment.set("Test")
        restart.rows[0][1].add("nginx.service", "inactive")
        restart.rows[0][1].toggle_editor()
        app.update()
        assert restart.target_table.rows[0].environment.get() == "Test"
        assert restart.rows[0][1].values() == [{"unit": "nginx.service", "expected": "inactive"}]
        assert sum(row.winfo_ismapped() for row in restart.target_table.rows) < 30
        restart.canvas.yview_moveto(1)
        app.update()
        assert restart.target_table.rows[-1].winfo_ismapped()
        restart.canvas.yview_moveto(0)
        _screenshot(restart, "eleos-restart.png")
        assert not errors, errors
    finally:
        app.destroy()
