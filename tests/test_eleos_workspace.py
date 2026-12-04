"""Exercise the actual desktop UI without opening an SSH connection."""

from dataclasses import replace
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
    from ssh_manager_app import actions_ui, secret_scripts, ui

    # ttkbootstrap caches the Tcl interpreter globally. An earlier UI
    # test may have already destroyed it; this app owns a fresh root.
    if ui.BootstrapStyle is not None:
        monkeypatch.setattr(ui.BootstrapStyle, "instance", None)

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
        assert app._tree.winfo_width() > app.winfo_width() * 0.9
        assert app._tree.winfo_height() > app.winfo_height() * 0.55
        assert len(app._tree.get_selected_sessions()) == 0
        from ssh_manager_app.ui import layout_toolbar_buttons

        search_wrap = app._search_entry.master
        assert search_wrap.master.grid_slaves(column=2) == []
        assert abs(search_wrap.winfo_height() - app._connect_btn.winfo_height()) <= 1

        def check_dividers():
            button_columns = sorted(int(widget.grid_info()["column"]) for widget in app._quick_bar.grid_slaves()
                                    if widget not in app._toolbar_dividers)
            divider_columns = sorted(int(widget.grid_info()["column"]) for widget in app._toolbar_dividers
                                     if widget.winfo_ismapped())
            assert divider_columns == [column + 1 for column in button_columns[:-1]]
            return len(divider_columns)

        toolbar_button = app._toolbar_buttons["show_reload"]
        toolbar_button.event_generate("<Enter>")
        assert str(toolbar_button.cget("cursor")) == "hand2"
        toolbar_button.state(("disabled",))
        toolbar_button.event_generate("<Enter>")
        assert not str(toolbar_button.cget("cursor"))
        toolbar_button.state(("!disabled",))
        toolbar_button.event_generate("<Leave>")
        _verify_hover_tiles(app)

        def wait_for_ui(predicate):
            # The Windows window manager and batched tree updates can outlive a single update().
            from time import monotonic, sleep

            deadline = monotonic() + 3
            while monotonic() < deadline:
                app.update()
                if predicate():
                    return
                sleep(.01)
            assert predicate(), "Expected UI state was not reached"

        def resize_and_wait(geometry, expected_capacity):
            app.geometry(geometry)
            wait_for_ui(lambda: app._toolbar_capacity == expected_capacity)

        resize_and_wait("1180x800+25+25", 5)
        wide_dividers = check_dividers()
        resize_and_wait("650x650+25+25", 2)
        assert 0 < check_dividers() < wide_dividers
        resize_and_wait("1180x800+25+25", 5)
        assert check_dividers() == wide_dividers
        toolbar = app.settings.toolbar
        app.settings.toolbar = replace(toolbar, **{key: False for key in app._toolbar_specs if not key.startswith("action:")},
                                       extra_actions=[])
        layout_toolbar_buttons(app)
        app.update()
        assert check_dividers() == 0
        app.settings.toolbar = toolbar
        layout_toolbar_buttons(app)
        app.update()
        controls = search_wrap.master.master
        assert controls.grid_info()["row"] == 1
        assert app._session_area.grid_info()["row"] == 2
        placeholder = next(widget for widget in search_wrap.winfo_children()
                           if widget.winfo_class() == "TLabel" and widget.cget("text"))
        assert app._search_entry.get() == ""
        assert placeholder.winfo_ismapped()
        _screenshot(app, "eleos-desktop-idle.png")
        app._search_entry.focus_force()
        app.update()
        assert not placeholder.winfo_ismapped()
        assert search_wrap.cget("style") == "FocusedSearchBar.TFrame"
        app._search_entry.insert(0, "test30.invalid")
        wait_for_ui(lambda: [session.hostname for session in app._tree._item_to_session.values()] == ["test30.invalid"])
        app._search_entry.delete(0, "end")
        wait_for_ui(lambda: len(app._tree._item_to_session) == 30)
        app._tree.expand_all()
        app.update()
        tree = app._tree._tv
        folder = tree.get_children()[0]
        x, y, width, height = tree.bbox(folder, "#0")
        center = y + height // 2
        arrow_x = next(pos for pos in range(x, x + width) if tree.identify_element(pos, center).endswith("indicator"))
        for expected_open in (False, True):
            tree.event_generate("<ButtonPress-1>", x=arrow_x, y=center)
            tree.event_generate("<ButtonRelease-1>", x=arrow_x, y=center)
            app.update()
            assert bool(tree.item(folder, "open")) == expected_open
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
        light = app.settings.appearance
        for theme in ("dark_neutral", "midnight", "default"):
            actions_ui.preview_appearance(app, replace(light, theme=theme))
            app.update()
            assert len(app._tree.get_selected_sessions()) == 30
            assert app._search_history_btn.cget("image")
        menu = app._actions_menu
        restart_index = next(i for i in range(menu.index("end") + 1)
                             if menu.type(i) == "command" and menu.entrycget(i, "label").startswith("Massen-Neustarts"))
        menu.invoke(restart_index)
        app.update()
        restart = next(widget for widget in app.winfo_children() if getattr(widget, "title", lambda: "")() == "Massen-Neustarts")
        assert len(restart.target_table.rows) == 30
        restart.rows[0][1].add("nginx.service", "inactive")
        restart.rows[0][1].toggle_editor()
        app.update()
        assert restart.rows[0][1].values() == [{"unit": "nginx.service", "expected": "inactive"}]
        assert sum(row.winfo_ismapped() for row in restart.target_table.rows) < 30
        restart.canvas.yview_moveto(1)
        app.update()
        assert restart.target_table.rows[-1].winfo_ismapped()
        restart.canvas.yview_moveto(0)
        _screenshot(restart, "eleos-restart.png")
        _verify_wildfly_discovery(restart, monkeypatch)
        restart.destroy()
        _verify_secondary_views(app)
        assert not errors, errors
    finally:
        app.destroy()

def _verify_secondary_views(app):
    from tkinter import ttk
    from ssh_manager_app.actions_ui import show_main_view, show_settings_view
    from ssh_manager_app.dialogs_dns import DnsLookupResultsDialog
    from ssh_manager_app.dialogs_session_edit import SessionEditDialog
    from ssh_manager_app.dns_lookup import DnsLookupResult
    from ssh_manager_app.help import open_help
    from ssh_manager_app.window_policy import AnswerDialog

    style = ttk.Style(app)
    assert style.layout("TButton")[0][0] == "AppButton.TButton"
    assert style.layout("TEntry")[0][0] == "AppField.TEntry"
    assert style.layout("TLabelframe")[0][0] == "App.Panel"
    assert style.layout("Treeview")[0][0] == "Treeview.treearea"
    assert style.layout("TNotebook.Tab")[0][0] == "App.Notebook.tab"
    show_settings_view(app)
    app.update()
    settings = app._settings_view
    for key, nav in settings._nav_buttons.items():
        nav.invoke()
        app.update()
        assert [name for name, frame in settings._section_frames.items() if frame.winfo_ismapped()] == [key]
        assert str(nav.cget("style")) == "SettingsNavActive.TButton"
    settings._nav_buttons["toolbar"].invoke()
    app.update()
    assert len(settings._extra_toolbar_tree.get_children()) > 100
    assert sum(key.startswith("action:") for key in app._toolbar_buttons) < 10
    settings._toolbar_query.set("Dienststatus")
    app.update()
    assert 0 < len(settings._extra_toolbar_tree.get_children()) < 20
    assert all("dienststatus" in settings._extra_toolbar_tree.item(item, "values")[0].casefold()
               for item in settings._extra_toolbar_tree.get_children())
    settings._toolbar_query.set("")
    settings._nav_buttons["appearance"].invoke()
    _screenshot(app, "eleos-settings.png")
    show_main_view(app)
    app.update()

    footer = app._selection_review_button.master
    assert {widget.grid_info()["row"] for widget in footer.grid_slaves()} == {0}
    app._toolbar_overflow_btn.invoke()
    app.update()
    popup = app._active_menu_popup
    assert popup is not None
    assert popup.panels[0][0].winfo_ismapped()
    _screenshot(popup.panels[0][0], "eleos-overflow.png")
    popup.close()
    host = next(iter(app._tree._item_to_session))
    app._tree._show_session_menu(host, x_root=220, y_root=150)
    app.update()
    popup = app._active_menu_popup
    assert popup is not None and popup.panels[0][0].winfo_ismapped()
    _screenshot(popup.panels[0][0], "eleos-context.png")
    cascade = next(index for index, _ in popup.panels[0][2]
                   if popup.panels[0][1].type(index) == "cascade")
    popup._activate(0, cascade)
    app.update()
    assert len(popup.panels) == 2
    popup.close()
    assert app._active_menu_popup is None and app.grab_current() is None

    from ssh_manager_app.dialogs_toast import ToastNotification
    toast = ToastNotification(app, "Einstellungen gespeichert", duration_ms=10000)
    app.update()
    assert toast.winfo_ismapped() and app.grab_current() is None
    _screenshot(toast, "eleos-toast.png")
    toast.destroy()

    dialog = SessionEditDialog(app, ["Lab"], ssh_aliases=["example"], session=app._sessions[0])
    app.update()
    assert dialog.winfo_ismapped()
    assert app.grab_current() is None
    _screenshot(dialog, "eleos-connection.png")
    dialog.destroy()

    results = DnsLookupResultsDialog(app, [
        DnsLookupResult("test.invalid", "forward", ["192.0.2.1"], "Fixture", "ok"),
    ])
    app.update()
    assert len(results._tree.get_children()) == 1
    _screenshot(results, "eleos-results.png")
    results.destroy()

    help_window = open_help(app, "settings")
    app.update()
    help_window.query.set("Massen-Neustart")
    app.update()
    assert help_window.topics.get_children()
    _screenshot(help_window, "eleos-help.png")
    help_window.close()
    answer = AnswerDialog(app, "SSH Manager", "Änderungen übernehmen?", [("Ja", True), ("Nein", False)],
                          default=False)
    app.update()
    assert answer.winfo_ismapped() and app.grab_current() is None
    answer.buttons[False].invoke()
    assert answer.result is False


def _verify_hover_tiles(app):
    from tkinter import ttk
    from PIL import ImageTk

    style = ttk.Style(app)
    images = app._workspace_images
    disabled, active = ("disabled",), ("active",)
    for name in ("Quick.TButton", "Accent.TButton"):
        normal_bg = style.lookup(name, "background")
        assert style.lookup(name, "background", active) == normal_bg
        assert style.lookup(name, "background", disabled) == normal_bg
    normal = ImageTk.getimage(images[("AppButton.Accent.TButton", 0)])
    hover = ImageTk.getimage(images[("AppButton.Accent.TButton", 6)])
    assert normal.getchannel("A").tobytes() == hover.getchannel("A").tobytes()
    assert normal.getpixel((11, 11)) != hover.getpixel((11, 11))
    for variant in (0, 6):
        assert not ImageTk.getimage(images[("AppButton.Quick.TButton", variant)]).getchannel("A").getbbox()
    assert style.lookup("Quick.TButton", "foreground", active) != style.lookup("Quick.TButton", "foreground")

def _verify_wildfly_discovery(restart, monkeypatch):
    from time import monotonic
    from ssh_manager_app import dialogs_wildfly_discovery as ui
    from ssh_manager_app.wildfly_discovery import AUTH_BLOCKED, AUTH_REQUIRED, Finding, HostFindings

    settings = {"cli_path": "/opt/wildfly/bin/jboss-cli.sh", "base_dir": "/srv/wildfly",
                "address": "127.0.0.1", "port": 10090, "https": False}
    finding = Finding("wildfly.service", 42, True, settings)
    calls = []
    errors = []

    def discover(requests, cancel):
        calls.extend(s.hostname for s, _, _ in requests)
        return [HostFindings((finding,), "", object())]

    def auth(session, user, candidate, identity, login, secret, cancel):
        assert calls == [session.hostname]
        assert login == "fixture-user" and secret == "fixture-secret"
        return "verified"

    monkeypatch.setattr(ui, "discover_targets", discover)
    reasons = iter((AUTH_BLOCKED, AUTH_REQUIRED))
    monkeypatch.setattr(ui, "local_verify", lambda *args: next(reasons))
    monkeypatch.setattr(ui, "password_verify", auth)
    deadline = monotonic() + 8

    def begin():
        dialog = next(c for c in restart.winfo_children() if isinstance(c, ui.WildFlyDiscoveryDialog))
        i = 1
        expected_host = dialog.targets[i].session.hostname
        user, checks = restart.rows[i]
        baseline = checks.values()
        assert not calls and not dialog.hosts.selection()
        dialog.hosts.selection_set(str(i))
        setup_calls = []
        dialog.key_setup = lambda owner, chosen, login, current: setup_calls.append(
            (owner, [t.session.hostname for t in chosen], login, current())
        )
        dialog.transfer_key()
        assert setup_calls == [(dialog, [expected_host], "de-nb-statist", True)]
        dialog.probe_user.set("")  # Existing single-account authentication fallback.
        dialog.start()

        def apply_after_auth():
            row, = dialog.selected()
            assert dialog.states[row] == "Mit Anmeldung geprüft"
            assert checks.values() == baseline
            original_user = user.get()
            user.set("changed-user")
            dialog.accept()
            assert dialog.winfo_exists() and checks.values() == baseline
            assert "geändert" in dialog.status.get()
            user.set(original_user)
            dialog.probe_user.set("de-nb-statist")
            dialog.accept()
            assert not dialog.winfo_exists()

        def enter_credentials():
            dialog.ask_credentials()
            fields = dialog.credential_dialog
            assert fields is not None
            fields.login.set("fixture-user")
            fields.secret.set("fixture-secret")
            fields.accept()
            wait(apply_after_auth)

        def check_blocked():
            row, = dialog.selected()
            assert dialog.states[row] == AUTH_BLOCKED
            assert dialog.auth_button.instate(("disabled",))
            assert dialog.apply_button.instate(("!disabled",))
            assert "sendet kein Passwort" in dialog.detail.get()
            dialog.verify()
            wait(enter_credentials)

        def verify():
            assert calls == [expected_host] and checks.values() == baseline
            row, = dialog.entries
            dialog.results.selection_set(row)
            wait(check_blocked)

        def wait(action):
            try:
                if monotonic() > deadline:
                    raise AssertionError("Discovery fixture timed out")
                if dialog.running:
                    dialog.after(25, lambda: wait(action))
                else:
                    action()
            except Exception as error:
                errors.append(error)
                dialog.destroy()

        wait(verify)

    restart.after(10, begin)
    restart.wildfly_discovery_button.invoke()
    assert not errors, errors
    assert len(calls) == 1
    assert not any(c["unit"] == "wildfly.service" for c in restart.rows[0][1].values())
    result, = restart.rows[1][1].values()
    assert result["unit"] == "wildfly.service"
    assert result["wildfly"]["port"] == 10090
    assert result["wildfly"]["ssh_user"] == "de-nb-statist"
    assert restart.rows[1][0].get() != "de-nb-statist"
    assert result["wildfly"]["expected"] == result["wildfly"]["scanner_dirs"] == []
    assert "fixture-secret" not in repr(restart.collect_settings())
