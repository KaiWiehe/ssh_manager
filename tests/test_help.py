"""Help search and isolated Windows/Tk integration (no user data or SSH)."""
from unittest.mock import Mock
from pathlib import Path
import re
import tkinter as tk

import pytest

from ssh_manager_app.help import TOPICS, open_help, search_topics, topic_body
from ssh_manager_app.shortcuts import default_shortcuts, merge_with_defaults


def test_search_matches_full_text_and_multiple_words():
    mapping = default_shortcuts()
    assert search_topics("", mapping) == list(TOPICS)
    assert [topic.id for topic in search_topics("WHITELIST reguläre", mapping)] == ["server"]
    assert search_topics("unbekanntes-hilfethema-xyz", mapping) == []


def test_installation_help_keeps_approved_sections_and_copyable_commands():
    guide = (Path(__file__).resolve().parents[1] / "INSTALLATION.md").read_text(encoding="utf-8")
    installation = next(topic for topic in TOPICS if topic.id == "installation")
    body = topic_body(installation, default_shortcuts())
    sections = re.findall(r"^## (.+)$", guide, re.MULTILINE)
    positions = [body.index(section) for section in sections]
    assert positions == sorted(positions)
    assert sections[-1] == "9. Optional ganz zum Schluss: EXEs bauen"
    for command_block in re.findall(r"```(?:bash|powershell)\n(.*?)\n```", guide, re.DOTALL):
        assert command_block in body
    assert "scripts\\build_windows.ps1" not in body[:positions[-1]]
    cli = next(topic for topic in TOPICS if topic.id == "cli")
    assert "Git-Bash-Funktion" in cli.body
    updates = next(topic for topic in TOPICS if topic.id == "updates")
    assert "./.venv/Scripts/python.exe -m pip install -r requirements.txt" in updates.body
    assert "scripts\\build_windows.ps1" not in updates.body


def test_installation_help_displays_aliases_and_finds_them_in_search(app):
    window = open_help(app, "installation")
    app.update()
    body = window.text.get("1.0", "end-1c")
    alias = next(topic for topic in TOPICS if topic.id == "installation").body.split("alias ssh_manager=", 1)[1].split("\n", 1)[0]
    alias = "alias ssh_manager=" + alias
    assert alias in body
    assert '"C:/dev/New_Git_Work/SSH-Manager/sshm.py" "$@"' in body
    start = window.text.search(alias, "1.0", exact=True)
    window.text.tag_add("sel", start, f"{start}+{len(alias)}c")
    assert window.text.get("sel.first", "sel.last") == alias
    assert str(window.text.cget("state")) == "disabled"
    assert app.grab_current() is None
    assert not window.transient()
    window.query.set("sshm()")
    app.update()
    assert window.topics.get_children() == ("installation",)
    assert window.selected_id == "installation"
    assert "9. Optional ganz zum Schluss: EXEs bauen" in window.text.get("1.0", "end-1c")


def test_actual_app_delete_and_bulk_color_are_single_undo_steps(app, monkeypatch):
    from ssh_manager_app.models import Session
    from ssh_manager_app.actions_sessions import delete_session
    from ssh_manager_app.actions_ui import build_visible_sessions
    from ssh_manager_app.local_undo import undo_last
    from ssh_manager_app import storage
    import ssh_manager_app.actions_sessions as actions
    session = Session("app:a", "Web", ["Services"], "host", "ops", source="app")
    other = Session("app:b", "DB", ["Services"], "other", "ops", source="app")
    app._app_sessions = [session, other]
    app._notes = {session.key: "Important"}
    app._favorite_sessions = {session.key: True}
    app._recent_sessions = [session.key]
    app._sessions = build_visible_sessions(app)
    app._tree.refresh(app._sessions)
    app._tree.set_session_colors([session.key, other.key], "#112233")
    assert len(app._undo_stack) == 1
    monkeypatch.setattr(actions.messagebox, "askyesno", lambda *args, **kwargs: True)
    monkeypatch.setattr(actions, "save_sessions_and_notes", lambda *args: None)
    monkeypatch.setattr(actions, "rebuild_sessions", lambda app: app._tree.refresh(build_visible_sessions(app)))
    monkeypatch.setattr(storage, "save_local_undo_state", lambda *args: None)
    delete_session(app, session)
    assert len(app._undo_stack) == 2
    assert session.key not in app._notes
    assert session.key not in app._tree.get_session_colors()
    undo_last(app)
    assert app._notes[session.key] == "Important"
    assert app._favorite_sessions[session.key]
    assert app._tree.get_session_colors()[session.key] == "#112233"
    assert len(app._undo_stack) == 1
    undo_last(app)
    assert app._tree.get_session_colors() == {}


def test_task_help_opens_exact_topic_without_grabs(app):
    from ssh_manager_app.dialogs_remote import SshTunnelDialog
    open_help(app)
    window = app._help_window
    window.query.set("nichts-zu-finden")
    dialog = SshTunnelDialog(app)
    app.update()
    dialog._context_help_button.invoke()
    app.update()
    assert app._help_window is window
    assert window.query.get() == ""
    assert window.selected_id == "tunnels"
    assert "Interner Dienst" in window.text.get("1.0", "end")
    assert app.grab_current() is None
    window.close()
    app.update()
    assert app.grab_current() is None
    dialog.destroy()


def test_library_disabled_actions_explain_missing_entry_and_hosts(app):
    from ssh_manager_app.runbook_library import RunbookLibraryDialog
    from ssh_manager_app.models import Session
    app._initial_toolbar_search_texts["remote_command_favorites"] = [{"name": "Test", "mode": "command", "command": "true"}]
    library = RunbookLibraryDialog(app)
    app._runbook_library = library
    assert "auswählen" in library.disabled_reason.get()
    assert str(library.action_buttons["Inhalt…"]["state"]) == "disabled"
    library.list.selection_set("0")
    app.update()
    assert str(library.action_buttons["Inhalt…"]["state"]) == "normal"
    assert "Host" in library.disabled_reason.get()
    app._tree.refresh([Session("host", "Host", [], "host.test")])
    app._tree.set_all_checked(True)
    app.update()
    assert str(library.action_buttons["Ausführen…"]["state"]) == "normal"
    library.destroy()


def test_action_menu_explains_unavailable_selection_actions(app):
    from ssh_manager_app.action_availability import action_disabled_reason
    assert "anhaken" in action_disabled_reason(app, "Remote-Befehl ausführen")
    assert "einen Host" in action_disabled_reason(app, "Datei hochladen…")
    assert action_disabled_reason(app, "Runbook-Bibliothek…") == ""


def test_search_and_table_use_current_shortcuts_including_disabled_actions():
    mapping = default_shortcuts()
    mapping.update(connect="F6", open_help="")
    keys = next(topic for topic in TOPICS if topic.id == "keys")
    body = topic_body(keys, mapping)
    assert "Verbinden: F6  (Standard: Return)" in body
    assert "Hilfe öffnen: Nicht belegt  (Standard: F1)" in body
    assert [topic.id for topic in search_topics("F6", mapping)] == ["keys"]
    assert merge_with_defaults({"connect": "F6"})["open_help"] == "F1"


@pytest.fixture
def app(monkeypatch):
    import ssh_manager
    from ssh_manager_app import actions_app, actions_ui

    for name in ("load_app_sessions", "load_filezilla_config_sessions", "load_ssh_config_sessions"):
        monkeypatch.setattr(ssh_manager, name, lambda: [])
    monkeypatch.setattr(ssh_manager.RegistryReader, "load_sessions", lambda self: [])
    from ssh_manager_app.models import default_settings
    monkeypatch.setattr(ssh_manager, "load_settings", default_settings)
    monkeypatch.setattr(ssh_manager, "load_notes", lambda: {})
    monkeypatch.setattr(ssh_manager, "load_ui_state", lambda: (set(), {}, {}))
    monkeypatch.setattr(actions_ui, "persist_ui_state", lambda app: None)
    monkeypatch.setattr(actions_app, "persist_ui_state", lambda app: None)
    try:
        root = ssh_manager.SSHManagerApp()
    except tk.TclError as error:
        pytest.skip(f"Tk display unavailable: {error}")
    errors = []
    root.report_callback_exception = lambda *error: errors.append(error)
    root.geometry("750x550+30+30")
    root.update()
    yield root
    root.destroy()
    assert errors == []


def test_help_reuses_window_refreshes_shortcuts_and_reopens(app):
    open_help(app)
    app.update()
    window = app._help_window
    assert app.grab_current() is None
    assert window.winfo_viewable()
    window.query.set("Tastenkürzel")
    mapping = app._shortcut_manager.current_mapping()
    mapping["connect"] = "F6"
    app._shortcut_manager.apply_bindings(mapping)
    open_help(app)
    app.update()
    assert app._help_window is window
    assert window.query.get() == "Tastenkürzel"
    assert "Verbinden: F6" in window.text.get("1.0", "end")
    window.query.set("unbekanntes-hilfethema-xyz")
    app.update()
    assert not window.topics.get_children()
    assert "Keine Treffer" in window.text.get("1.0", "end")
    window.query.set("")
    assert len(window.topics.get_children()) == len(TOPICS)
    window.search_entry.focus_force()
    app.update()
    window.search_entry.event_generate("<Escape>")
    app.update()
    assert app._help_window is None
    open_help(app)
    app.update()
    assert app._help_window is not window


def test_custom_help_shortcut_updates_menu_and_opens_window(app):
    from ssh_manager_app.ui import reapply_shortcut_bindings
    app.settings.keyboard_shortcuts["open_help"] = "F6"
    reapply_shortcut_bindings(app)
    assert app._help_menu.entrycget(0, "accelerator") == "F6"
    app._tree._tv.focus_force()
    app.update()
    app._tree._tv.event_generate("<F6>")
    app.update()
    assert app._help_window is not None


def test_help_blocks_main_actions_from_every_help_widget(app):
    calls = []
    for action in app._shortcut_manager.actions():
        if action.id != "open_help":
            action.callback = lambda id=action.id: calls.append(id)
    app._tree._tv.focus_force()
    app.update()
    app._tree._tv.event_generate("<F1>")
    app.update()
    window = app._help_window
    assert window is not None
    for widget in (window.search_entry, window.topics, window.text):
        widget.focus_force()
        app.update()
        for binding in ("<Return>", "<Control-Return>", "<Delete>", "<F2>", "<F5>",
                        "<Control-a>", "<Control-d>", "<Control-i>", "<Control-n>", "<Control-f>"):
            widget.event_generate(binding)
            app.update()
    assert calls == []
    app._tree._tv.focus_force()
    app.update()
    app._tree._tv.event_generate("<Control-a>")
    app.update()
    assert calls == ["select_all"]


def test_menu_and_palette_open_help(app):
    menu = app.nametowidget(app.cget("menu"))
    help_index = next(index for index in range(menu.index("end") + 1)
                      if menu.type(index) == "cascade" and menu.entrycget(index, "label") == "Hilfe")
    help_menu = app.nametowidget(menu.entrycget(help_index, "menu"))
    assert help_menu.entrycget(0, "accelerator") == "F1"
    help_menu.invoke(0)
    app.update()
    assert app._help_window is not None
    app._help_window.close()
    from ssh_manager_app.actions_app import open_command_palette
    open_command_palette(app)
    app.update()
    palette = app._command_palette
    palette._entry.delete(0, "end")
    palette._entry.insert(0, "> Hilfe")
    palette._on_query_changed()
    assert palette._ranked[0][0].id == "act:help"
    palette._execute_selected()
    app.update()
    assert app.grab_current() is None
    assert app._help_window is not None


def test_shift_enter_activates_focused_row_with_default_binding(app):
    activate = Mock()
    app._tree.activate_focused = activate
    app._tree._tv.focus_force()
    app.update()
    app._tree._tv.event_generate("<Shift-Return>")
    app.update()
    activate.assert_called_once_with()


def test_search_empty_state_and_palette_no_results_are_visible(app):
    app._tree.filter("unbekanntes-security-test-thema")
    app.update()
    assert app._tree._empty_title.get() == "Keine Suchtreffer"
    assert not app._tree._empty_add_button.winfo_ismapped()
    app._tree.filter("")
    app.update()
    assert app._tree._empty_title.get() == "Keine Verbindungen vorhanden"
    from ssh_manager_app.actions_app import open_command_palette
    open_command_palette(app)
    app.update()
    palette = app._command_palette
    palette._entry.insert(0, "unbekanntes-security-test-thema")
    palette._on_query_changed()
    assert not palette._ranked
    assert "Keine Treffer" in palette._listbox.get(0)
    palette._close()


def test_details_panel_follows_focus_and_can_be_hidden(app):
    from ssh_manager_app.models import Session
    from ssh_manager_app.details import toggle_session_details
    session = Session("detail", "Details Test", [], "test.invalid", "ops", source="app")
    app._notes[session.key] = "Nur app-intern"
    app._tree.refresh([session])
    iid = next(iter(app._tree._item_to_session))
    app._tree._tv.focus(iid)
    app._tree._tv.selection_set(iid)
    toggle_session_details(app)
    app.update()
    assert app._details_panel.title.get() == "Details Test"
    assert "test.invalid" in app._details_panel.info.get()
    assert "Nur app-intern" in app._details_panel.note.get("1.0", "end")
    assert str(app._details_panel) in tuple(map(str, app._session_area.panes()))
    toggle_session_details(app)
    assert str(app._details_panel) not in tuple(map(str, app._session_area.panes()))


def test_named_filters_combine_criteria_without_overwriting_folder_state(app, monkeypatch):
    from ssh_manager_app.models import Session
    from ssh_manager_app.session_filters import SessionFiltersDialog, apply_session_filters
    monkeypatch.setattr("ssh_manager_app.actions_ui.persist_ui_state", lambda _: None)
    sessions = [Session("a", "Web", ["Prod"], "a.test", "ops", 2222, "app"),
                Session("b", "DB", ["Lab"], "b.test", "ops", 22, "app")]
    app._tree.refresh(sessions)
    app._tree._open_folders = {"Lab"}
    editor = SessionFiltersDialog(app)
    editor.name.set("Prod Ops")
    editor.fields["source"].set("Eigene Verbindungen")
    editor.fields["folder"].set("prod")
    editor.fields["username"].set("ops")
    editor.fields["port"].set("2222")
    editor.save()
    editor.fields["folder"].set("changed")
    editor.load()
    assert editor.fields["folder"].get() == "prod"
    editor.apply()
    assert {s.key for s in app._tree._item_to_session.values()} == {"a"}
    assert app._tree.get_open_folders() == {"Lab"}
    app._tree.refresh(sessions)
    assert {s.key for s in app._tree._item_to_session.values()} == {"a"}
    apply_session_filters(app, {}, "")
    assert len(app._tree._item_to_session) == 2
    assert app._tree.get_open_folders() == {"Lab"}


def test_restart_input_leaves_main_search_and_copy_usable(app, monkeypatch):
    from ssh_manager_app.dialogs_restart import ServerRestartDialog
    from ssh_manager_app.models import Session
    from ssh_manager_app.actions_ui import rebuild_sessions
    from test_restart_templates_ui import screenshot
    session = Session("copy-host", "Copy host", [], "copy.invalid", "admin", source="app")
    app._app_sessions = [session]
    rebuild_sessions(app)
    monkeypatch.setattr("ssh_manager_app.restart_runtime._issue_reboot", lambda *a, **kw: pytest.fail("No reboot authorized"))
    window = ServerRestartDialog(app, [(session, "admin")])
    app.update()
    assert app.grab_current() is None and not window.transient()
    app._search_var.set("copy.invalid")
    app.update()
    app._search_entry.focus_force()
    app._search_entry.selection_range(0, "end")
    app._search_entry.event_generate("<<Copy>>")
    assert app.clipboard_get() == "copy.invalid"
    assert window.winfo_exists() and window.result is None
    screenshot(window, "restart-modeless.png")
    def find_warning(parent):
        for child in parent.winfo_children():
            if child.winfo_class() == "TLabel" and str(child.cget("text")).startswith("Achtung:"):
                return child
            found = find_warning(child)
            if found is not None:
                return found
    label = find_warning(window)
    controller = app._display_text_selection
    from ssh_manager_app.text_selection import display_text
    content = display_text(label, 5, 5)
    assert content is not None
    controller.open(label, content, label.winfo_rootx()+5, label.winfo_rooty()+5)
    controller.select_all()
    controller.overlay.focus_force()
    app.update()
    controller.overlay.event_generate("<Control-c>")
    assert app.clipboard_get().startswith("Achtung: 1 Server ausgewählt.")
    assert window.result is None
    screenshot(window, "restart-copy-selection.png")
    controller.close()
    window._on_cancel()
