"""Real Tk checks with entirely synthetic connections and isolated persistence."""
from copy import deepcopy
import csv
import io
import os
import time
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ssh_manager_app.dialogs_restart import ServerRestartProgressDialog
from ssh_manager_app.dialogs_restart_templates import RestartTemplatesDialog, RestartPreview, ServicePicker
from ssh_manager_app.models import Session, default_settings
from ssh_manager_app.restart_templates import TEMPLATE_COLORS, new_template, resolve_targets, validate_template
from ssh_manager_app.themes import palette_for_theme
from ssh_manager_app.ui import _apply_palette_styles


@pytest.fixture
def app(monkeypatch):
    import gc
    gc.collect()  # Dispose previous Tk interpreters on their creating thread, before workers start.
    root = tk.Tk()
    root.geometry("1200x850+20+20")
    root.settings = default_settings()
    root._initial_toolbar_search_texts = {}
    root._app_sessions = [Session("one", "NBB-TEST-01", [], "one.example", "admin", source="app"),
                          Session("two", "NBB-TEST-02", [], "two.example", "", source="app"),
                          Session("three", "NBB-TEST-03", [], "three.example", "postgres", source="app")]
    root._winscp_sessions = root._ssh_config_sessions = root._filezilla_sessions = []
    root._session_user_overrides = {}
    root._search_var, root._search_history, root._tree = tk.StringVar(), [], MagicMock()
    ttk.Style(root).theme_use("clam")
    _apply_palette_styles(root, palette_for_theme("default"))
    monkeypatch.setattr("ssh_manager_app.actions_ui.persist_ui_state", lambda _: None)
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.messagebox.showwarning", lambda *a, **k: None)
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.messagebox.showerror", lambda *a, **k: pytest.fail(str(a)))
    root.update()
    yield root
    root.destroy()
    gc.collect()


@pytest.fixture
def successful_preflight(monkeypatch, tmp_path):
    from hashlib import sha256
    from ssh_manager_app.mass_restart import RestartIdentity, RestartPreflight

    def check(session, *args, **kwargs):
        fingerprint = sha256(session.key.encode()).hexdigest()
        return RestartPreflight("online", "simulated", identity=RestartIdentity(fingerprint[:32], fingerprint[32:]))

    monkeypatch.setattr("ssh_manager_app.mass_restart.check_restart_target", check)
    monkeypatch.setattr("ssh_manager_app.mass_restart.restart_lock_directory", lambda: tmp_path)


def screenshot(window, name):
    directory = os.environ.get("SSH_RESTART_PREVIEW_DIR")
    if not directory:
        return
    from PIL import ImageGrab
    window.update()
    window.lift()
    window.update()
    ImageGrab.grab(window=window.winfo_id()).save(Path(directory) / name)


def test_import_preview_adds_only_confirmed_connections_and_offers_keys(app, monkeypatch, tmp_path):
    from ssh_manager_app import storage
    from ssh_manager_app.dialogs_restart_access import RestartImportPreview
    from ssh_manager_app.restart_template_transfer import write_transfer

    source = new_template([])
    source["name"] = "Testfarm"
    row = {"name": "Node Zürich", "folders": ["Lab"], "host": "target.invalid", "port": 2244, "user": "ops"}
    path = tmp_path / "template.json"
    write_transfer(path, {"format": "ssh-manager-restart-template", "schema": 1, "template": source, "targets": [row]})
    for field in ("_STATE_FILE", "_APP_SESSIONS_FILE", "_NOTES_FILE"):
        monkeypatch.setattr(storage, field, tmp_path / (field + ".json"))
    app._app_sessions = []
    app._ssh_config_default_folder = "SSH Config"
    window = RestartTemplatesDialog(app, [])
    monkeypatch.setattr("ssh_manager_app.file_picker.askopenfilename", lambda **kwargs: str(path))

    def preview(dialog, accept=False):
        assert isinstance(dialog, RestartImportPreview)
        assert not dialog.grab_current()
        assert dialog.tree.item("0", "values") == ("Node Zürich", "target.invalid  ·  Port 2244", "ops", "Lab")
        if accept:
            dialog.minsize(320, 240)
            dialog.geometry("360x300")
            dialog.update()
            assert "ops  ·  target.invalid  ·  Port 2244" in dialog.details.get("1.0", "end-1c")
            assert all(button.winfo_ismapped() for button in dialog.footer.winfo_children())
            screenshot(dialog, "restart-template-import.png")
            dialog.accept()
        else:
            dialog.destroy()

    monkeypatch.setattr(window, "wait_window", preview)
    window.import_transfer()
    assert not app._app_sessions and not window.current_library()["items"]
    monkeypatch.setattr(window, "wait_window", lambda dialog: preview(dialog, accept=True))
    window.import_transfer()
    assert [s.display_name for s in storage.load_app_sessions()] == ["Node Zürich"]
    window.open_selected()
    app.update()
    key_launch = MagicMock()
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_access.deploy_restart_keys", key_launch)
    window.install_ssh_keys()
    targets = key_launch.call_args.args[2]
    [(session, user, _)] = targets
    assert (session.hostname, session.port, user, session.ssh_fixed_endpoint) == ("target.invalid", 2244, "ops", True)
    screenshot(window, "restart-template-ssh-access.png")


def test_ssh_access_results_show_full_error_and_allow_recovery_in_small_window(app, monkeypatch):
    from ssh_manager_app.dialogs_restart_access import RestartAccessCheck
    from ssh_manager_app.ssh_failures import SSH_AUTHENTICATION_HELP

    session = app._app_sessions[0]
    targets = [(session, "deploy", [])]
    results = [("Anmeldung abgelehnt", SSH_AUTHENTICATION_HELP)]
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_access.run_worker", lambda _owner, _work, success, _failed: success(results))
    deploy_keys = MagicMock()
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_access.deploy_restart_keys", deploy_keys)
    window = RestartAccessCheck(app, app, targets, 1)
    window.minsize(320, 240)
    window.geometry("360x300")
    app.update()
    assert SSH_AUTHENTICATION_HELP in window.details.get("1.0", "end-1c")
    assert all(button.winfo_ismapped() for button in window.footer.winfo_children())
    window.install.invoke()
    deploy_keys.assert_called_once_with(app, window, targets)


def test_restart_authentication_error_offers_key_for_failed_account(app, monkeypatch, successful_preflight):
    import time
    from ssh_manager_app import mass_restart
    from ssh_manager_app.actions_restart_templates import run_template
    from ssh_manager_app.mass_restart import RestartResult
    from ssh_manager_app.ssh_failures import SSH_AUTHENTICATION_HELP

    first, _, third = app._app_sessions
    item = new_template([first, third])
    item["targets"][1]["user"] = "deploy"
    targets = resolve_targets(item, app._app_sessions)
    original_probe = mass_restart.check_restart_target

    def preflight(session, *args):
        return RestartResult("error", SSH_AUTHENTICATION_HELP) if session.key == third.key else original_probe(session, *args)

    monkeypatch.setattr("ssh_manager_app.mass_restart.check_restart_target", preflight)
    perform_reboot = MagicMock()
    deploy_keys = MagicMock()
    monkeypatch.setattr("ssh_manager_app.mass_restart.run_prepared_restart", perform_reboot)
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_access.deploy_restart_keys", deploy_keys)
    progress = run_template(app, item, targets, "")
    deadline = time.monotonic() + 5
    while not progress._finished and time.monotonic() < deadline:
        app.update()
        time.sleep(0.01)
    assert progress._finished
    assert not progress.grab_current()
    action = next(button for button in progress._stop_button.master.winfo_children()
                  if button.cget("text").startswith("SSH-Key"))
    action.invoke()
    assert deploy_keys.call_args.args[2] == [targets[1]]
    perform_reboot.assert_not_called()


@pytest.mark.parametrize("status_only", [False, True])
def test_library_context_menu_is_discoverable_and_scoped(app, monkeypatch, status_only):
    first, second = [new_template([session]) for session in app._app_sessions[:2]]
    folder = {"id": "test-folder", "name": "Testordner", "parent": ""}
    first.update(name="Alpha", folder=folder["id"])
    second.update(name="Beta")
    app._initial_toolbar_search_texts["restart_templates"] = {
        "schema": 1, "items": [first, second], "folders": [folder],
    }
    window = RestartTemplatesDialog(app, [], status_only=status_only)
    app.update()
    assert any("Rechtsklick" in child.cget("text") and "Umschalt+F10" in child.cget("text")
               for child in window.library_frame.winfo_children() if isinstance(child, ttk.Label))
    assert not any(isinstance(child, ttk.Button) for frame in window.library_frame.winfo_children()
                   for child in frame.winfo_children())

    calls = []
    monkeypatch.setattr(window, "open_selected", lambda: calls.append(window.list.selection()))
    globals_ = ["Aus Auswahl erstellen", "Vorlage importieren…", "Neuer Ordner…"]

    def labels(popup):
        return [popup.menu.entrycget(index, "label")
                for index in range(popup.menu.index("end") + 1) if popup.menu.type(index) == "command"]

    def right_click(row=None):
        if row:
            x, y, _, height = window.list.bbox(row)
            window.list.event_generate("<Button-3>", x=x + 12, y=y + height // 2)
        else:
            window.list.event_generate("<Button-3>", x=40, y=window.list.winfo_height() - 12)
        popup = app._active_menu_popup
        assert popup is not None
        return popup

    popup = right_click(first["id"])
    assert window.list.selection() == (first["id"],)
    assert labels(popup) == ["Öffnen / bearbeiten", "Vorlage übertragen (JSON)…", "Organisieren…", "Löschen…", *globals_]
    # Even if the selection changes while the modeless popup is open, a
    # context action must not accidentally apply to a different template.
    window.list.selection_set(second["id"])
    popup._activate(0, 0)
    assert not calls

    window.list.focus_force()
    app.update()
    window.list.event_generate("<Shift-F10>")
    popup = app._active_menu_popup
    assert popup is not None and labels(popup)[0] == "Öffnen / bearbeiten"
    popup._activate(0, 0)
    assert calls == [(second["id"],)]

    window.list.selection_set(first["id"], second["id"])
    popup = right_click(first["id"])
    assert set(window.list.selection()) == {first["id"], second["id"]}
    assert labels(popup) == ["Verschieben…", *globals_]
    popup.close()

    folder_row = next(iter(window.list.folder_rows))
    popup = right_click(folder_row)
    assert window.selected_folder() == folder["id"]
    assert labels(popup) == ["Organisieren…", "Löschen…", *globals_[:-1], "Neuer Unterordner…"]
    popup.close()

    popup = right_click()
    assert not window.list.selection()
    assert labels(popup) == globals_
    popup.close()
    assert not app.grab_current()
    window.destroy()


def test_organize_library_with_nested_folders_colors_and_multiple_templates(app, monkeypatch):
    from ssh_manager_app.shortcuts import ShortcutAction, ShortcutManager

    first, second = [new_template([session]) for session in app._app_sessions[:2]]
    first.update(name="Testfarm")
    second.update(name="Backend", color=TEMPLATE_COLORS["Rot (Live)"])
    app._initial_toolbar_search_texts["restart_templates"] = {"schema": 1, "items": [first, second]}
    status = RestartTemplatesDialog(app, [], status_only=True)
    window = RestartTemplatesDialog(app, [])
    app.update()
    delete_main_connection = MagicMock()
    global_delete = ShortcutManager(app)._make_handler(
        ShortcutAction("delete", "Löschen", "Delete", delete_main_connection, skip_in_entry=False)
    )
    global_delete(SimpleNamespace(widget=window.list))

    def create_folder(name, color):
        def choose(dialog):
            assert not dialog.grab_current()
            global_delete(SimpleNamespace(widget=dialog))
            dialog.name.set(name)
            dialog.color.set(color)
            dialog.accept("parent")
        monkeypatch.setattr(window, "wait_window", choose)
        window.create_folder()
        return window.list.selection()[0]

    live_row = create_folder("Live", "Rot (Live)")
    essen_row = create_folder("Essen", "Blau")
    essen = window.list.folder_rows[essen_row]
    assert window.list.parent(essen_row) == live_row
    assert window.list.item(live_row, "image")
    assert window.list.item(live_row, "image") != window.list.item(essen_row, "image")

    window.list.selection_set(first["id"])
    window.open_selected()
    window.name.set("Ungespeicherter Name")
    window.notebook.select(window.library_frame)
    def move(dialog):
        dialog.destination.current(next(i for i, (key, _) in enumerate(dialog.destinations) if key == essen))
        if dialog.color:
            dialog.color.set("Grün (Test)")
        dialog.accept("folder")

    monkeypatch.setattr(window, "wait_window", move)
    window.organize_selected()
    assert window.name.get() == "Ungespeicherter Name"
    assert window.collect_settings()["color"] == TEMPLATE_COLORS["Grün (Test)"]
    window.list.selection_set(first["id"], second["id"])
    window.organize_selected()
    items = {item["id"]: item for item in window.current_library()["items"]}
    assert items[first["id"]]["name"] == "Testfarm"
    assert items[first["id"]]["color"] == TEMPLATE_COLORS["Grün (Test)"]
    assert items[second["id"]]["color"] == TEMPLATE_COLORS["Rot (Live)"]
    assert all(item["folder"] == essen for item in items.values())
    assert window.list.get_children(essen_row) == (second["id"], first["id"])
    window.list.selection_remove(*window.list.selection())
    screenshot(window, "restart-library-organization.png")

    status.sync_library()
    assert status.list.parent(first["id"]) == essen_row
    status.list.selection_set(second["id"])
    status.open_selected()
    assert status.template["folder"] == essen
    assert status.template["color"] == TEMPLATE_COLORS["Rot (Live)"]
    delete_main_connection.assert_not_called()


@pytest.mark.parametrize("status_only", [False, True])
def test_add_servers_from_real_session_tree_search(app, monkeypatch, status_only):
    first, second, third = app._app_sessions
    first.folder_path = ["Neubrandenburg", "Live"]
    second.folder_path = ["Neubrandenburg", "Test"]
    third.folder_path = ["Essen", "Live"]
    second.display_name = third.display_name = "Backend"
    app._notes = {second.key: "App-Notiz"}
    app._tree.get_open_folders.return_value = {"Neubrandenburg", "Neubrandenburg/Test"}
    app._tree.get_session_colors.return_value = {second.key: TEMPLATE_COLORS["Grün (Test)"]}
    app._filezilla_sessions = [Session("filezilla", "Alt", ["FileZilla Config"], "old.invalid", source="filezilla_config")]
    window = RestartTemplatesDialog(app, [first], status_only=status_only)
    window.name.set("Lokaler Entwurf")
    window.rows[0][0].set("vorlagen-benutzer")

    def choose(picker):
        assert picker.grab_current() is None
        tree, view = picker.tree, picker.tree._tv
        assert set(tree._item_to_folder_key.values()) == {
            "Neubrandenburg", "Neubrandenburg/Test", "Essen", "Essen/Live", "FileZilla Config",
        }
        assert not view.bind("<ButtonRelease-3>")
        picker.query.set("Test")
        (test_row,) = tree._item_to_session
        assert tree._item_to_session[test_row].key == second.key
        assert view.item(test_row, "values")[-1] == "App-Notiz"
        tree._toggle(test_row)
        picker.query.set("three.EXAMPLE")
        (live_row,) = tree._item_to_session
        assert tree._item_to_session[live_row].key == third.key
        tree._toggle(live_row)
        assert picker.accept_button.cget("text") == "Server übernehmen (2, 1 verborgen)"
        picker.query.set("")
        tree.expand_all()
        if not status_only:
            screenshot(picker, "restart-server-picker.png")
        picker.query.set("Test")
        (test_row,) = tree._item_to_session
        monkeypatch.setattr(view, "identify_row", lambda _: test_row)
        monkeypatch.setattr(view, "identify_column", lambda _: "#0")
        tree._on_tree_motion(SimpleNamespace(x=0, y=0, x_root=0, y_root=0))
        tooltip_timer = tree._tooltip_after_id
        assert tooltip_timer is not None
        picker.accept()
        assert tooltip_timer not in app.tk.splitlist(app.tk.call("after", "info"))

    monkeypatch.setattr(window, "wait_window", choose)
    window.add_targets()
    assert [target["key"] for target in window.template["targets"]] == [first.key, third.key, second.key]
    assert window.name.get() == "Lokaler Entwurf"
    assert window.rows[0][0].get() == "vorlagen-benutzer"
    app._tree.get_selected_sessions.assert_not_called()


def test_adding_server_rejects_changed_folder_context(app, monkeypatch):
    first, second, _third = app._app_sessions
    second.folder_path = ["Neubrandenburg", "Test"]
    window = RestartTemplatesDialog(app, [first])
    warning = MagicMock()
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.messagebox.showwarning", warning)

    def choose(picker):
        row = next(row for row, session in picker.tree._item_to_session.items() if session.key == second.key)
        picker.tree._toggle(row)
        second.folder_path[:] = ["Essen", "Live"]
        picker.accept()

    monkeypatch.setattr(window, "wait_window", choose)
    window.add_targets()
    assert [target["key"] for target in window.template["targets"]] == [first.key]
    warning.assert_called_once()


def test_organizing_template_rejects_changed_destination_path(app, monkeypatch):
    item = new_template(app._app_sessions[:1])
    library = {"schema": 1, "items": [item], "folders": [
        {"id": "site", "name": "Test"}, {"id": "backend", "name": "Backend", "parent": "site"},
    ]}
    app._initial_toolbar_search_texts["restart_templates"] = library
    window = RestartTemplatesDialog(app, [])
    window.list.selection_set(item["id"])
    error = MagicMock()
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.messagebox.showerror", error)

    def choose(dialog):
        dialog.destination.current(next(i for i, (key, _) in enumerate(dialog.destinations) if key == "backend"))
        library["folders"][0]["name"] = "Live"
        dialog.accept("folder")

    monkeypatch.setattr(window, "wait_window", choose)
    window.organize_selected()
    assert "folder" not in window.current_library()["items"][0]
    error.assert_called_once()


def test_wildfly_settings_editor_test_button_and_template_reopen(app, monkeypatch):
    from ssh_manager_app.dialogs_wildfly_check import WildFlyCheckDialog
    from test_wildfly_deployments import wildfly_settings

    settings = wildfly_settings(scanner=True)
    window = RestartTemplatesDialog(app, app._app_sessions[:1])
    checks = window.rows[0][1]
    checks.add("custom-app.service")
    row, _, _ = checks.fields[0]
    probe = MagicMock(return_value=("mismatch", "active", "backend.war · FAILED"))
    monkeypatch.setattr("ssh_manager_app.mass_restart.inspect_wildfly_deployments", probe)
    monkeypatch.setattr("ssh_manager_app.dialogs_wildfly_check.run_worker",
                        lambda _owner, work, done, _failed: done(work()))

    def choose(dialog):
        assert isinstance(dialog, WildFlyCheckDialog) and not dialog.grab_current()
        assert "Vorlage speicherst du danach separat" in dialog.output.get("1.0", "end")
        assert "Lesende Prüfung testen" == dialog.test_button.cget("text")
        dialog.geometry("550x440")
        app.update()
        assert dialog.test_button.winfo_ismapped() and dialog.save_button.winfo_ismapped()
        assert dialog.save_button.winfo_rooty() + dialog.save_button.winfo_height() <= (
            dialog.winfo_rooty() + dialog.winfo_height())
        for key, variable in dialog.fields.items():
            variable.set(settings.get(key, ""))
        for key, widget in dialog.lists.items():
            widget.insert("1.0", "\n".join(settings[key]))
        dialog.test_button.invoke()
        assert "Abweichung · systemd active" in dialog.output.get("1.0", "end")
        assert "backend.war · FAILED" in dialog.output.get("1.0", "end")
        screenshot(dialog, "restart-wildfly-settings.png")
        dialog.save_button.invoke()

    monkeypatch.setattr(window, "wait_window", choose)
    row.wildfly_button.invoke()
    args = probe.call_args.args
    assert args[0].key == app._app_sessions[0].key
    assert args[1:4] == ("admin", "custom-app.service", settings)
    assert row.wildfly_button.cget("text") == "WildFly ✓"
    assert window.save()
    saved = window.current_library()["items"][0]
    assert saved["targets"][0]["checks"][0]["wildfly"] == settings
    reopened = RestartTemplatesDialog(app, [], status_only=True)
    reopened.list.selection_set(saved["id"])
    reopened.open_selected()
    assert reopened.rows[0][1].values()[0]["wildfly"] == settings


def check_restart_preview(app, preview):
    preview.start_check()
    deadline = time.monotonic() + 5
    while preview.running and time.monotonic() < deadline:
        app.update()
        time.sleep(.01)
    assert not preview.running


def test_old_environment_metadata_is_ignored_when_opening_and_resaving_template(app, monkeypatch):
    from ssh_manager_app.restart_templates import new_template

    old = new_template(app._app_sessions[:2])
    old["environment"] = "live"
    old["targets"][0]["environment"] = "test"
    old["targets"][1]["environment"] = "unrecognized"
    old["targets"][1]["user"] = "deploy"
    old["targets"][0]["user"] = "ops"
    old["targets"][0]["checks"] = [{"unit": "custom-app.service", "expected": "active"}]
    app._initial_toolbar_search_texts["restart_templates"] = {"schema": 1, "items": [old]}
    editor = RestartTemplatesDialog(app, [])
    editor.list.selection_set(old["id"])
    editor.open_selected()
    assert not hasattr(editor, "environment")
    assert not hasattr(editor.target_table.rows[0], "environment")
    assert editor.rows[0][0].get() == "ops"
    assert editor.rows[0][1].values() == old["targets"][0]["checks"]
    draft = validate_template(editor.collect(), runnable=True)
    assert "environment" not in draft
    assert all("environment" not in target for target in draft["targets"])
    preview = RestartPreview(editor, draft, resolve_targets(draft, app._app_sessions))
    assert preview.tree.set("0", "Server") == app._app_sessions[0].display_name
    preview.destroy()
    editor.name.set("Migration ohne Umgebung")
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.SaveTemplateChoice",
                        lambda *_: SimpleNamespace(result=("overwrite", "Migration ohne Umgebung")))
    monkeypatch.setattr(editor, "wait_window", lambda _: None)
    assert editor.save()
    saved = app._initial_toolbar_search_texts["restart_templates"]["items"][0]
    assert saved["id"] == old["id"]
    assert "environment" not in saved and all("environment" not in target for target in saved["targets"])
    assert saved["targets"][0]["checks"] == old["targets"][0]["checks"]
    editor.destroy()


@pytest.mark.parametrize("changed", [False, True])
def test_preview_checks_unsaved_draft_without_persisting_and_invalidates_changed_targets(
        app, monkeypatch, successful_preflight, changed):
    editor = RestartTemplatesDialog(app, app._app_sessions[:1])
    editor.name.set("Ungespeicherter Testlauf")
    start = MagicMock()
    monkeypatch.setattr("ssh_manager_app.actions_restart_templates.run_template", start)

    def view(preview):
        assert preview.tree.set("0", "Server") == app._app_sessions[0].display_name
        assert not preview.transient() and preview.grab_current() is None
        check_restart_preview(app, preview)
        assert preview.approved is not None
        if changed:
            app._app_sessions[0].hostname = "changed.example.invalid"
        preview.accept()
        if changed:
            assert preview.result is None
            assert "Verbindungsdaten haben sich geändert" in preview.status.get()
            preview.destroy()

    monkeypatch.setattr(editor, "wait_window", view)
    editor.preview()
    if changed:
        start.assert_not_called()
    else:
        start.assert_called_once()
        assert start.call_args.args[1]["name"] == "Ungespeicherter Testlauf"
        assert start.call_args.kwargs["approved"][0].identity is not None
    assert app._initial_toolbar_search_texts == {}


def test_actual_editor_save_copy_users_service_controls_and_preview(app, monkeypatch, successful_preflight):
    window = RestartTemplatesDialog(app, app._app_sessions)
    app.update()
    assert len(window.rows) == 3
    window.quick.set("deploy")
    window.fill_users()
    assert [user.get() for user, _ in window.rows] == ["admin", "deploy", "postgres"]
    checks = window.rows[0][1]
    checks.add("wildfly.service")
    checks.add("legacy.service", "inactive")
    window.name.set("Neubrandenburg Testfarm")
    assert window.save()
    saved = deepcopy(app._initial_toolbar_search_texts["restart_templates"])
    assert saved["items"][0]["targets"][0]["checks"][1]["expected"] == "inactive"
    screenshot(window, "restart-editor.png")
    # The selected design permits removing a service directly in its server row.
    checks.remove(checks.fields[1])
    assert len(checks.values()) == 1
    class Choice:
        def __init__(self, *a):
            self.result = ("new", "Neubrandenburg Kopie")
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.SaveTemplateChoice", Choice)
    monkeypatch.setattr(window, "wait_window", lambda _: None)
    assert window.save()
    assert len(window.library["items"]) == 2
    assert window.library["items"][0] == saved["items"][0]
    assert window.library["items"][1]["name"] == "Neubrandenburg Kopie"
    item = validate_template(window.template, runnable=True)
    targets = resolve_targets(item, app._app_sessions)
    preview = RestartPreview(window, item, targets)
    app.update()
    preview.password.set("temporary")
    preview.accept()
    assert preview.result is None
    check_restart_preview(app, preview)
    assert preview.approved is not None
    screenshot(preview, "restart-plan-checked.png")
    preview.accept()
    assert preview.result[0] == "temporary" and not preview.password.get()
    window.destroy()


def test_restart_summary_includes_unconfirmed_request_and_confirmed_boot(app):
    from ssh_manager_app.dialogs_restart import MassRestartProgressDialog
    from ssh_manager_app.restart_runtime import RestartResult

    session = app._app_sessions[0]
    dialog = MassRestartProgressDialog(app, "Simulierte Wartung", [(session, "ops", [])])
    dialog.show_live_evidence(0, "confirmed", True)
    row = dialog._rows[session.key]
    assert dialog._tree.set(row, "boot") == "Bestätigt"
    result = RestartResult("online", "Neuer Boot bestätigt", request_state="unknown", boot_confirmed=True)
    dialog.update_host(session.key, result.status, result.detail)
    dialog.record_result(0, result)
    dialog.finish()
    dialog.copy_summary()
    report = app.clipboard_get()
    assert "1 Klärung nötig" in report and f"{session.display_name} (ops)" in report
    assert "Anforderung Unklar · Boot Bestätigt" in report
    screenshot(dialog, "restart-plan-results.png")
    dialog.destroy()


@pytest.mark.parametrize("request_state", ["not_started", "unknown"])
def test_offers_new_plan_after_blocked_run_only_when_no_request_was_sent(
        app, monkeypatch, successful_preflight, request_state):
    from ssh_manager_app.actions_restart_templates import run_template
    from ssh_manager_app.restart_runtime import RestartResult
    from ssh_manager_app.restart_templates import new_template

    template = new_template(app._app_sessions[:1])
    targets = resolve_targets(template, app._app_sessions)
    monkeypatch.setattr("ssh_manager_app.mass_restart.run_prepared_restart",
                        lambda *_: RestartResult("error", "synthetic", request_state=request_state))
    reopen = MagicMock(return_value=True)
    progress = run_template(app, template, targets, "", reopen_plan=reopen)
    deadline = time.monotonic() + 5
    while not progress._finished and time.monotonic() < deadline:
        app.update()
        time.sleep(.01)
    assert progress._finished
    buttons = [child for child in progress._stop_button.master.winfo_children()
               if child.winfo_class() == "TButton" and child.cget("text") == "Plan erneut prüfen…"]
    assert bool(buttons) == (request_state == "not_started")
    if buttons:
        buttons[0].invoke()
        reopen.assert_called_once_with()
    progress.destroy()


def test_actual_results_copy_five_errors_text_selection_and_hover_all_themes(app):
    sessions = [(Session(str(i), f"NBB-TEST-{i:02}", [], f"test-{i}.example"), "admin") for i in range(8)]
    for theme in ("default", "dark_neutral", "midnight"):
        _apply_palette_styles(app, palette_for_theme(theme))
        window = ServerRestartProgressDialog(app, sessions, "")
        app.update()
        for i, (session, _) in enumerate(sessions):
            window.update_host(session.key, "online" if i < 3 else "timeout" if i == 7 else "error",
                               f"Details für {session.display_name}\n" + "Langtext " * 120)
        window._table_tools.copy("errors")
        copied = list(csv.reader(io.StringIO(window.clipboard_get()), delimiter="\t"))
        assert len(copied) == 6 and copied[0] == ["Server", "Benutzer", "Status", "Details"]
        assert len(copied[1][3]) > 900
        window._table_tools.copy("all")
        assert len(list(csv.reader(io.StringIO(window.clipboard_get()), delimiter="\t"))) == 9
        ids = window._tree.get_children()
        window._tree.selection_set(ids[3:5])
        window._table_tools.show_selection()
        window._table_tools.copy("selection")
        assert len(list(csv.reader(io.StringIO(window.clipboard_get()), delimiter="\t"))) == 3
        text = window._table_tools.text
        text.tag_add("sel", "1.0", "1.6")
        assert text.get("sel.first", "sel.last") == "Server"
        box = window._tree.bbox(ids[0])
        assert box
        assert window._tree.bind("<Motion>")
        window._table_tools.hover(SimpleNamespace(y=box[1]+5))
        assert "row_hover" in window._tree.item(ids[0], "tags")
        assert window._tree.selection() == ids[3:5]
        window._table_tools.hover()
        assert "row_hover" not in window._tree.item(ids[0], "tags")
        window.finish()
        if theme == "default":
            screenshot(window, "restart-results.png")
        window.destroy()


def test_per_host_browser_merges_multi_selection_and_keeps_existing_state(app, monkeypatch):
    def worker(owner, work, on_success, on_error):
        on_success([("service", "a.service"), ("service", "b.service"), ("service", "c.service")])
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.run_worker", worker)
    selected = []
    picker = ServicePicker(app, app._app_sessions[0], "admin", lambda names: selected.extend(names))
    picker.list.selection_set(0, 1)
    picker.query.set("b.")
    picker.accept()
    assert selected == ["a.service", "b.service"]


def test_execution_pause_keeps_monitoring_active_and_stop_skips_pending(app, monkeypatch, successful_preflight):
    import threading
    from ssh_manager_app.restart_runtime import RestartResult
    from ssh_manager_app.actions_restart_templates import run_template
    from ssh_manager_app.restart_templates import new_template
    release = threading.Event()
    started = []
    final = {}
    item = new_template(app._app_sessions)
    item["max_parallel"] = 2
    for target in item["targets"]:
        target["user"] = "admin"
    def monitor(session, *args, **kwargs):
        started.append(session.key)
        if session.key == "one":
            return RestartResult("error", "simulated error")
        assert release.wait(3)
        return RestartResult("online", "simulated success")
    monkeypatch.setattr("ssh_manager_app.mass_restart.run_prepared_restart", monitor)
    def observe():
        for window in app.winfo_children():
            if isinstance(window, ServerRestartProgressDialog):
                if window._finished:
                    final.update(window._states)
                    window.destroy()
                    return
                for frame in window.winfo_children():
                    if str(frame.grid_info().get("row")) == "3" and frame.winfo_ismapped():
                        assert started == ["one", "two"]
                        assert window._states["three"] == "pending"
                        release.set()
                        # Decide to stop only the still waiting rest, not the active second host.
                        for buttons in frame.winfo_children():
                            for button in buttons.winfo_children():
                                if isinstance(button, ttk.Button) and button.cget("text") == "Wartende Neustarts stoppen":
                                    button.invoke()
        app.after(25, observe)
    app.after(25, observe)
    watchdog = app.after(5000, lambda: [w.destroy() for w in app.winfo_children() if isinstance(w, ServerRestartProgressDialog)])
    progress = run_template(app, item, resolve_targets(item, app._app_sessions), "")
    assert progress.winfo_exists() and app.grab_current() is None
    app.wait_window(progress)
    app.after_cancel(watchdog)
    assert final == {"one": "error", "two": "online", "three": "not_started"}


def test_ambiguous_connection_is_visible_and_cannot_be_browsed(app, monkeypatch):
    app._app_sessions.append(Session("one", "Other host", [], "other.example", source="app"))
    window = RestartTemplatesDialog(app, app._app_sessions[:3])
    labels = []
    def walk(parent):
        for child in parent.winfo_children():
            if isinstance(child, ttk.Label):
                labels.append(child.cget("text"))
            walk(child)
    walk(window)
    assert any("mehrdeutig" in text for text in labels)
    picker = MagicMock()
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.ServicePicker", picker)
    window.browse(0)
    picker.assert_not_called()
    window.destroy()


def test_results_and_template_manager_leave_main_window_usable(app):
    main_tree = ttk.Treeview(app, selectmode="extended")
    main_tree.pack(fill="both", expand=True)
    for session in app._app_sessions:
        main_tree.insert("", "end", iid=session.key, text=session.display_name)
    performed = []
    action = ttk.Button(app, text="Aktion auf Auswahl", command=lambda: performed.append(main_tree.selection()))
    action.pack()
    manager = RestartTemplatesDialog(app, [])
    progress = ServerRestartProgressDialog(app, [(s, "admin") for s in app._app_sessions], "")
    app.update()
    assert app.grab_current() is None
    assert not str(manager.transient()) and not str(progress.transient())
    progress.update_host("one", "error", "Service fehlgeschlagen")
    progress._tree.selection_set(progress._rows["one"])
    # The main selection and another action are independent of the result rows.
    main_tree.selection_set("one")
    action.invoke()
    assert performed == [("one",)]
    assert progress.winfo_exists() and manager.winfo_exists()
    assert progress._tree.selection() == (progress._rows["one"],)
    progress.finish()
    main_tree.selection_set("two", "three")
    action.invoke()
    assert performed[-1] == ("two", "three")
    assert app.grab_current() is None
    progress.destroy()
    manager.destroy()


def test_direct_restart_returns_without_waiting_for_results(app, monkeypatch):
    from ssh_manager_app.actions_restart import restart_servers
    from ssh_manager_app.restart_runtime import RestartResult
    dialogs_waited = []
    original_wait = app.wait_window
    def wait(window):
        dialogs_waited.append(window)
        original_wait(window)
    monkeypatch.setattr(app, "wait_window", wait)
    def input_dialog(parent, targets):
        window = tk.Toplevel(parent)
        window.result = {"sudo_password": "", "service": "", "timeout_seconds": 300, "max_parallel": 1}
        window.after_idle(window.destroy)
        return window
    monkeypatch.setattr("ssh_manager_app.actions_restart.ServerRestartDialog", input_dialog)
    monkeypatch.setattr("ssh_manager_app.actions_restart.resolve_users_for_sessions", lambda _, sessions, mode: [(s, "admin") for s in sessions])
    monkeypatch.setattr("ssh_manager_app.actions_restart.monitor_server_restart", lambda *a, **k: RestartResult("online", "simulated"))
    progress = restart_servers(app, app._app_sessions)
    assert len(dialogs_waited) == 1
    assert progress.winfo_exists() and app.grab_current() is None
    progress.cancel_event.set()
    # Closing only this independent result window leaves the app available.
    progress.destroy()


def test_modeless_manager_creates_from_current_main_selection(app):
    manager = RestartTemplatesDialog(app, [])
    app._tree.get_selected_sessions.return_value = [app._app_sessions[1]]
    manager.create()
    assert [t["key"] for t in manager.template["targets"]] == ["two"]
    manager.destroy()


def test_password_fill_save_reopen_modes_and_reorder(app):
    from ssh_manager_app.restart_passwords import unseal
    window = RestartTemplatesDialog(app, app._app_sessions)
    window.quick.set("admin")
    window.fill_users()
    window.password_per_connection.set(True)
    window.toggle_password_mode()
    window.password_fields[0].set("exception")
    window.password_fields[2].set(" ")  # A space is a real password, never an empty field.
    window.common_password.set("shared")
    window.fill_passwords()
    assert [v.get() for v in window.password_fields] == ["exception", "shared", " "]
    window.password_fields[2].set("")
    assert window.save()
    saved = deepcopy(window.template)
    assert window.collect() == saved  # Randomized encryption must not create false edits.
    assert "exception" not in str(app._initial_toolbar_search_texts)
    old_fields = list(window.password_fields)
    old_common = window.common_password
    window.load(saved)
    assert old_common.get() == "" and all(not v.get() for v in old_fields)
    assert [v.get() for v in window.password_fields] == ["exception", "shared", ""]
    window.password_per_connection.set(False)
    window.toggle_password_mode()
    assert all(not w.winfo_manager() for w in window.password_widgets)
    assert window.common_password.get() == "shared"
    window.password_per_connection.set(True)
    window.toggle_password_mode()
    assert [v.get() for v in window.password_fields] == ["exception", "shared", ""]
    assert not hasattr(window, "move")
    assert [t["key"] for t in window.template["targets"]] == ["one", "two", "three"]
    assert unseal(window.collect()["targets"][0]["password_protected"]) == "exception"
    for theme in ("default", "dark_neutral", "midnight"):
        _apply_palette_styles(app, palette_for_theme(theme))
        app.update()
        assert all(w.winfo_ismapped() for w in window.password_widgets)
        screenshot(window, f"restart-passwords-{theme}.png")
    variable = window.common_password
    fields = list(window.password_fields)
    window.destroy()
    assert variable.get() == "" and all(not v.get() for v in fields)


def test_unreadable_password_preserved_until_explicit_edit(app):
    from ssh_manager_app.restart_templates import new_template
    from ssh_manager_app.restart_passwords import unseal
    item = new_template(app._app_sessions)
    item["password_per_connection"] = True
    item["targets"][0]["password_protected"] = "dpapi-user-v1:YWJj"
    window = RestartTemplatesDialog(app, [])
    window.load(item)
    window.common_password.set("shared")
    window.fill_passwords()
    assert window.password_fields[0].get() == ""
    assert window.collect()["targets"][0]["password_protected"] == "dpapi-user-v1:YWJj"
    window.password_fields[0].set("replacement")
    assert unseal(window.collect()["targets"][0]["password_protected"]) == "replacement"
    window.destroy()


def test_password_assignment_reaches_each_restart_worker(app, monkeypatch, successful_preflight):
    from ssh_manager_app.restart_runtime import RestartResult
    from ssh_manager_app.actions_restart_templates import run_template
    from ssh_manager_app.restart_templates import new_template
    from ssh_manager_app.restart_passwords import seal
    item = new_template(app._app_sessions)
    item["password_per_connection"] = True
    expected = {"one": "exception", "two": "shared", "three": ""}
    for target in item["targets"]:
        target.update(user="admin", password_protected=seal(expected[target["key"]]))
    seen = {}
    def monitor(session, user, checks, take_password, *args):
        seen[session.key] = take_password()
        return RestartResult("online", "simulated")
    monkeypatch.setattr("ssh_manager_app.mass_restart.run_prepared_restart", monitor)
    progress = run_template(app, item, resolve_targets(item, app._app_sessions)[::-1], "ignored")
    def finish():
        if progress._finished:
            progress.destroy()
        else:
            app.after(20, finish)
    app.after(20, finish)
    watchdog = app.after(5000, progress.destroy)
    app.wait_window(progress)
    app.after_cancel(watchdog)
    assert seen == expected


def test_all_parallel_preview_requires_additional_confirmation(app, monkeypatch, successful_preflight):
    from ssh_manager_app.restart_templates import new_template

    template = new_template(app._app_sessions[:1])
    template["mode"] = "all_parallel"
    preview = RestartPreview(app, template, resolve_targets(template, app._app_sessions))
    answers = iter([False, True])
    messages = []

    def confirm(title, text, **options):
        messages.append(text)
        assert options["parent"] is preview
        return next(answers)

    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.messagebox.askyesno", confirm)
    preview.password.set("one-time")
    check_restart_preview(app, preview)
    preview.accept()
    assert preview.winfo_exists() and preview.result is None
    preview.accept()
    assert preview.result[0] == "one-time" and not preview.winfo_exists()
    assert len(messages) == 2 and "Alle 1 Server" in messages[0]


def test_remove_and_add_server_does_not_reuse_password(app, monkeypatch):
    window = RestartTemplatesDialog(app, app._app_sessions[:2])
    window.password_fields[0].set("old-host-secret")
    window.remove_target(0)
    assert [t["key"] for t in window.template["targets"]] == ["two"]
    monkeypatch.setattr(window, "pick", lambda **kw: [app._app_sessions[0]])
    window.add_targets()
    assert window.password_fields[1].get() == ""
    assert not hasattr(window, "replace_target")
    window.destroy()


@pytest.mark.parametrize("status_only", [False, True])
def test_27_server_scroll_and_browser_only_service_selection(app, monkeypatch, status_only):
    import time
    app._app_sessions = [Session(str(i), f"TEST-{i:02}", [], f"host{i}.invalid", "admin", source="app") for i in range(27)]
    window = RestartTemplatesDialog(app, app._app_sessions, status_only=status_only)
    app.update()
    table = window.target_table
    assert sum(window.canvas.itemcget(row.divider, "state") == "normal" for row in table.rows) == 26
    assert 0 < sum(row.winfo_ismapped() for row in table.rows) < 27
    hidden_index = next(i for i, row in enumerate(table.rows[:-1]) if not row.winfo_ismapped())
    hidden_row, following_row = table.rows[hidden_index:hidden_index+2]
    hidden_checks = window.rows[hidden_index][1]
    before = window.canvas.bbox(following_row.item)[1]
    for i in range(4):
        hidden_checks.add(f"hidden-{i}.service")
    app.update()
    expanded = window.canvas.bbox(following_row.item)[1]
    assert expanded > before and not hidden_row.winfo_ismapped()
    assert expanded == window.canvas.bbox(hidden_row.item)[3] + table.DIVIDER_SPACE
    for field in hidden_checks.fields[:]:
        hidden_checks.remove(field)
    app.update()
    assert window.canvas.bbox(following_row.item)[1] == before
    assert window.canvas.bbox(hidden_row.item)[3] + table.DIVIDER_SPACE == before
    checks = window.rows[0][1]
    assert not hasattr(checks, "new")
    assert not any(isinstance(w, ttk.Entry) for w in checks.winfo_children())
    buttons = [w for row in table.rows for frame in row.winfo_children()
               for w in frame.winfo_children() if isinstance(w, ttk.Button)]
    assert not any(w.cget("text") in ("+", "↑", "↓", "Ersetzen…") for w in buttons)
    calls = []
    class Picker:
        def __init__(self, parent, session, user, on_accept):
            calls.append(session.key)
            on_accept(["a.service", "b.service"])
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.ServicePicker", Picker)
    monkeypatch.setattr(window, "wait_window", lambda _: None)
    checks.addrow.invoke()
    assert calls == ["0"]
    assert [c["unit"] for c in checks.values()] == ["a.service", "b.service"]
    checks.fields[0][2].set("inaktiv")
    checks.fields[0][0].winfo_children()[0].event_generate("<Button-1>")
    assert calls == ["0", "0"] and len(checks.fields) == 2
    assert checks.values()[0]["expected"] == "inactive"
    window._bind_scroll(checks)
    window._bind_scroll(checks)
    user_combo = table.rows[0].cells[1].winfo_children()[0]
    before_user = window.rows[0][0].get()
    user_combo.event_generate("<MouseWheel>", delta=-120)
    app.update()
    time.sleep(.025)
    app.update()
    assert window.canvas.canvasy(0) == pytest.approx(48, abs=2)
    assert window.rows[0][0].get() == before_user
    # Tab across the viewport boundary still enters the adjacent server.
    edge = next(i for i, row in enumerate(table.rows) if not row.winfo_ismapped())
    table.rows[edge - 1].remove_button.focus_force()
    app.update()
    table.rows[edge - 1].remove_button.event_generate("<Tab>")
    app.update()
    assert window.focus_get() is table.rows[edge].user_input
    window.canvas.yview_moveto(.5)
    app.update()
    surviving = table.rows[15]
    offset = window.canvas.bbox(surviving.item)[1] - window.canvas.canvasy(0)
    removed = table.rows[1]
    removed.cells[3].winfo_children()[0].invoke()
    app.update()
    assert not removed.winfo_exists()
    assert table.rows[14] is surviving
    assert surviving.server_name.cget("text").startswith("15. ")
    assert window.canvas.bbox(surviving.item)[1] - window.canvas.canvasy(0) == offset
    window.canvas.yview_moveto(0)
    app.update()
    for theme in ("default", "dark_neutral", "midnight"):
        _apply_palette_styles(app, palette_for_theme(theme))
        app.update()
        style = ttk.Style(app)
        assert tuple(map(int, style.lookup("Restart.TNotebook.Tab", "padding", ("selected",)))) == (20, 10)
        screenshot(window, f"smooth-{'status' if status_only else 'restart'}-{theme}.png")
    window.destroy()
    app.update()


def test_row_changes_preserve_live_fields_and_keep_canvas_rows_aligned(app, monkeypatch):
    window = RestartTemplatesDialog(app, app._app_sessions[:2])
    app.update()
    table = window.target_table
    user, services = window.rows[1]
    user.set("unsaved")
    services.add("longer.service", "inactive")
    password = window.password_fields[1]
    password.set("unsaved-test-password")
    window.name.set("Unsaved template")
    window.options["reboot_timeout"].set("")
    window.remove_target(0)
    monkeypatch.setattr(window, "pick", lambda **kw: [app._app_sessions[2]])
    window.add_targets()
    app.update()
    assert window.target_table is table and window.rows[0] == (user, services)
    assert window.password_fields[0] is password
    assert window.options["reboot_timeout"].get() == ""
    assert window.name.get() == "Unsaved template"
    before = window.canvas.bbox(table.rows[1].item)[1]
    services.remove(services.fields[0])
    app.update()
    first, second = (window.canvas.bbox(row.item) for row in table.rows)
    assert second[1] == first[3] + table.DIVIDER_SPACE < before
    assert [t["key"] for t in window.template["targets"]] == ["two", "three"]
    window.destroy()


def test_service_picker_shows_safe_key_error(app, monkeypatch):
    from ssh_manager_app.ssh_failures import SshQueryError, SSH_AUTHENTICATION_HELP
    shown = []
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.run_worker", lambda owner, work, ok, error: error(SshQueryError(SSH_AUTHENTICATION_HELP)))
    monkeypatch.setattr("ssh_manager_app.dialogs_restart_templates.messagebox.showerror", lambda title, text, **kw: shown.append(text))
    picker = ServicePicker(app, app._app_sessions[0], "admin", lambda _: None)
    assert shown == [SSH_AUTHENTICATION_HELP]
    assert picker.status.get() == SSH_AUTHENTICATION_HELP
    picker.destroy()


def test_30_saved_service_editors_are_lazy_and_preserve_values(app):
    app._app_sessions = [
        Session(str(i), f"Test {i}", [], f"host{i}.invalid", "admin", source="app")
        for i in range(30)
    ]
    template = new_template(app._app_sessions)
    for target in template["targets"]:
        target["checks"] = [{"unit": "nginx.service", "expected": "inactive"},
                            {"unit": "docker.service", "expected": "active"}]
    window = RestartTemplatesDialog(app, [])
    window.load(template)
    app.update()
    edits = [checks for _, checks in window.rows]
    assert all(not checks.fields and not checks.expanded for checks in edits)
    assert all(checks.values() == template["targets"][0]["checks"] for checks in edits)
    edits[5].summary.invoke()
    app.update()
    assert sum(bool(checks.fields) for checks in edits) == 1
    edits[5].fields[0][2].set("aktiv")
    edits[5].summary.invoke()
    app.update()
    assert not edits[5].expanded
    assert edits[5].values()[0]["expected"] == "active"
    assert edits[6].values()[0]["expected"] == "inactive"
    window.destroy()


def test_wildfly_key_button_opens_actual_transfer_preview_without_ssh(app, monkeypatch):
    from ssh_manager_app.actions_remote import SshCopyIdDialog
    from ssh_manager_app.dialogs_wildfly_discovery import WildFlyDiscoveryDialog

    window = RestartTemplatesDialog(app, app._app_sessions[:1])
    visited = []
    launch = MagicMock()
    monkeypatch.setattr("ssh_manager_app.actions_remote.launch_built_command_ui", launch)

    def transfer(dialog):
        assert isinstance(dialog, SshCopyIdDialog)
        assert isinstance(dialog.master, WildFlyDiscoveryDialog)
        [target] = dialog._targets
        assert "de-nb-statist@one.example" in target
        assert "admin@one.example" not in target
        visited.append(dialog.title())
        dialog._on_cancel()

    def discovery(dialog):
        assert isinstance(dialog, WildFlyDiscoveryDialog)
        dialog.controls()
        dialog.key_button.invoke()
        dialog.destroy()

    monkeypatch.setattr(app, "wait_window", transfer)
    monkeypatch.setattr(window, "wait_window", discovery)
    window.wildfly_discovery_button.invoke()
    assert len(visited) == 1
    launch.assert_not_called()
