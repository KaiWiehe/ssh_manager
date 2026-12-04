"""Exercise the actual WildFly settings dialog without a remote connection."""
import tkinter as tk
from unittest.mock import Mock

import pytest

from ssh_manager_app import dialogs_wildfly_check as ui
from ssh_manager_app.models import default_settings
from ssh_manager_app.themes import palette_for_theme
from ssh_manager_app.ui import _apply_palette_styles


@pytest.fixture
def dialog():
    root = tk.Tk()
    root.geometry("1000x800+20+20")
    root.settings = default_settings()
    _apply_palette_styles(root, palette_for_theme("default"))
    root.update()
    probe = Mock(return_value=Mock(return_value=("ok", "active", "example.war · OK")))
    window = ui.WildFlyCheckDialog(root, "wildfly.service", {
        "cli_path": "/opt/wildfly/bin/jboss-cli.sh", "base_dir": "/opt/wildfly/standalone",
    }, probe)
    window.geometry("550x440")
    root.update()
    try:
        yield window, probe
    finally:
        root.destroy()


def test_both_lists_can_be_resized_independently_and_reached_by_keyboard(dialog):
    window, _ = dialog
    first = window.resize_handles["expected"]
    second = window.resize_handles["scanner_dirs"]
    first.focus_force()
    window.update()
    y = first.winfo_rooty() + 2
    first.event_generate("<ButtonPress-1>", x=5, y=2, rooty=y)
    first.event_generate("<B1-Motion>", x=5, y=55, rooty=y+53)
    first.event_generate("<ButtonRelease-1>", x=5, y=55, rooty=y+53)
    window.update()
    assert int(window.lists["expected"].cget("height")) > 2
    assert int(window.lists["scanner_dirs"].cget("height")) == 2

    second.focus_force()
    window.update()
    second.event_generate("<Down>")
    window.update()
    assert int(window.lists["scanner_dirs"].cget("height")) == 3
    second.event_generate("<Up>")
    window.update()
    assert int(window.lists["scanner_dirs"].cget("height")) == 2
    assert window.save_button.winfo_rooty() + window.save_button.winfo_height() <= (
        window.winfo_rooty() + window.winfo_height())


def test_read_only_probe_does_not_fill_lists_and_disables_resize_temporarily(dialog, monkeypatch):
    window, probe = dialog
    pending = {}
    monkeypatch.setattr(ui, "run_worker", lambda _, work, done, failed: pending.update(work=work, done=done))
    window.test_button.invoke()
    window.update()
    assert all(handle.instate(("disabled",)) for handle in window.resize_handles.values())
    assert all(area.cget("state") == "disabled" for area in window.lists.values())
    pending["done"](pending["work"]())
    window.update()
    assert probe.call_args.args[0]["expected"] == []
    assert probe.call_args.args[0]["scanner_dirs"] == []
    assert all(area.get("1.0", "end-1c") == "" for area in window.lists.values())
    assert "example.war · OK" in window.output.get("1.0", "end")
    assert all(handle.instate(("!disabled",)) for handle in window.resize_handles.values())
    window.enable_button.invoke()
    window.update()
    for handle in window.resize_handles.values():
        assert handle.instate(("disabled",))
        handle.invoke()
        assert int(handle.area.cget("height")) == 2


def test_purpose_is_visible_at_top_of_restart_dialog(dialog):
    window, _ = dialog
    assert window.explanation.winfo_ismapped()
    explanation = str(window.explanation.cget("text"))
    assert "systemd" in explanation and "Planprüfung vor dem Neustart" in explanation
    assert "wieder bereit" in explanation
    assert window.explanation.winfo_y() < window.enable_button.winfo_y()
