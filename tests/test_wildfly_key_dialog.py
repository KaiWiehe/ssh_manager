"""Windows/Tk coverage of the WildFly discovery selectors without SSH."""
import tkinter as tk
from unittest.mock import Mock

import pytest

from ssh_manager_app.dialogs_wildfly_discovery import DiscoveryTarget, WildFlyDiscoveryDialog
from ssh_manager_app.models import Session
from ssh_manager_app.wildfly_discovery import Finding


def test_key_button_targets_only_selected_servers_and_adopts_separate_user():
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(str(error))
    root.withdraw()
    try:
        sessions = [Session(str(i), f"VM {i}", [], f"host-{i}.invalid", "tool-admin", source="app") for i in range(3)]
        targets = [DiscoveryTarget(object(), session, "tool-admin", (session.key,)) for session in sessions]
        confirmed, adopt = Mock(), Mock()
        dialog = WildFlyDiscoveryDialog(root, targets, adopt, key_setup=confirmed)
        dialog.hosts.selection_set("1", "2")
        dialog.controls()
        dialog.key_button.invoke()
        owner, selected, login, current = confirmed.call_args.args
        assert owner is dialog and selected == targets[1:] and login == "de-nb-statist" and current()
        dialog.validate_targets = Mock(side_effect=ValueError("Stale target"))
        assert not current()
        dialog.validate_targets = Mock()
        dialog.probe_user.set("-invalid")
        dialog.key_button.invoke()
        confirmed.assert_called_once()
        assert "ungültiger SSH-Benutzer" in dialog.status.get()
        dialog.probe_user.set("de-nb-statist")
        finding = Finding("wildfly.service", 42, False, {"cli_path": "/opt/jboss-cli.sh", "base_dir": "/opt/wf"})
        row = dialog.results.insert("", "end")
        dialog.entries[row] = (targets[1], finding, object())
        dialog.states[row] = "Gefunden"
        dialog.results.selection_set(row)
        dialog.accept()
        [(target, actual)], = adopt.call_args.args
        assert target is targets[1] and target.user == "tool-admin"
        assert actual.settings["ssh_user"] == "de-nb-statist"
        assert "ssh_user" not in finding.settings
    finally:
        root.destroy()


def test_discovery_automatically_reads_and_previews_then_adopts_inventory(monkeypatch):
    from ssh_manager_app import dialogs_wildfly_discovery as ui
    from ssh_manager_app.wildfly_deployments import WildFlyInventory
    from ssh_manager_app.wildfly_discovery import HostFindings

    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(str(error))
    root.withdraw()
    try:
        session = Session("one", "VM", [], "one.invalid", "tool-admin", source="app")
        target = DiscoveryTarget(object(), session, "tool-admin", ("one",))
        finding = Finding("wildfly.service", 42, False, {
            "cli_path": "/opt/jboss-cli.sh", "base_dir": "/opt/wf",
            "address": "127.0.0.1", "port": 9990, "https": False,
        })
        data = WildFlyInventory(("webclient.war",), ("/opt/wf/deployments",))
        probe = Mock(return_value=data)
        monkeypatch.setattr(ui, "discover_targets", lambda requests, cancel: [HostFindings((finding,), "", object())])
        monkeypatch.setattr(ui, "local_verify", probe)
        monkeypatch.setattr(ui, "run_worker", lambda owner, job, success, failure: success(job()))
        apply = Mock()
        dialog = ui.WildFlyDiscoveryDialog(root, [target], apply, key_setup=Mock())
        dialog.start_button.invoke()
        assert probe.call_args.args[2].settings["ssh_user"] == "de-nb-statist"
        rendered = dialog.preview.get("1.0", "end")
        assert "webclient.war" in rendered and "/opt/wf/deployments" in rendered
        assert dialog.auth_button.instate(("disabled",))
        apply.assert_not_called()
        dialog.probe_user.set("other")
        assert not dialog.inventories
        dialog.verify_button.invoke()
        dialog.apply_button.invoke()
        [(actual_target, actual)], = apply.call_args.args
        assert actual_target == target and actual.settings["ssh_user"] == "other"
        assert actual.settings["expected"] == ["webclient.war"]
        assert actual.settings["scanner_dirs"] == ["/opt/wf/deployments"]
        assert "expected" not in finding.settings
    finally:
        root.destroy()
