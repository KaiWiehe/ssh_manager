from base64 import b64encode
from copy import deepcopy
import json
import runpy
import subprocess
from threading import Event

import pytest

from ssh_manager_app import storage
from ssh_manager_app.core import build_ssh_copy_id_command, public_key_for_copy
from ssh_manager_app.dialogs_restart_access import check_access
from ssh_manager_app.models import Session
from ssh_manager_app.restart_export import render_restart_script
from ssh_manager_app.restart_runtime import _ssh_args
from ssh_manager_app.restart_template_transfer import build_transfer, prepare_import, read_transfer, write_transfer
from ssh_manager_app.restart_templates import new_template, resolve_targets, service_check
from ssh_manager_app.ssh_failures import SSH_AUTHENTICATION_HELP
from test_wildfly_deployments import wildfly_settings


def test_transfer_roundtrip_recreates_exact_targets_with_new_ids(tmp_path, monkeypatch):
    direct = Session("local-1", "Tést Server", ["Essen", "Test"], "direct.example", "ops", 2200)
    alias = Session("local-2", "lab-alias", ["SSH Config"], "lab-alias", "svc", 22, "ssh_config")
    template = new_template([direct, alias])
    template.update(name="Meine Vorlage", password_per_connection=True, password_protected="dpapi-user-v1:c2VjcmV0")
    template["targets"][1].update(password_protected="dpapi-user-v1:c2VjcmV0", user="deploy@example.invalid", checks=[{
        **service_check("wildfly"), "wildfly": wildfly_settings(scanner=True),
    }])
    args = []

    def effective(argv, **kwargs):
        assert kwargs["encoding"] == "utf-8"
        args.append(argv)
        return subprocess.CompletedProcess(argv, 0,
                                           "hostname lab.example\nport 2222\nuser deploy@example.invalid\n"
                                           if argv[-1] == "lab-alias" else "hostname direct.example\nport 2200\nuser ops\n", "")

    monkeypatch.setattr("ssh_manager_app.restart_template_transfer.subprocess.run", effective)
    transfer = build_transfer(template, [direct, alias])
    path = tmp_path / "template.json"
    write_transfer(path, transfer)
    serialized = path.read_text(encoding="utf-8")
    assert not any(term in serialized for term in ("dpapi", "c2VjcmV0", "local-1", "local-2"))
    assert args[1][-4:] == ["-l", "deploy@example.invalid", "--", "lab-alias"]
    assert read_transfer(path) == transfer

    names = {"schema": 1, "items": [template]}
    library, imported, connections = prepare_import(transfer, names)
    assert len(names["items"]) == 1
    assert imported["name"] == "Meine Vorlage (Import)"
    for field in ("_STATE_FILE", "_APP_SESSIONS_FILE", "_NOTES_FILE"):
        monkeypatch.setattr(storage, field, tmp_path / (field + ".json"))
    collision = Session("__app__other", "Tést Server", ["Essen", "Test"], "other.example", source="app")
    storage.save_local_undo_state([collision], {collision.key: "Keep"}, set(), {}, {"restart_templates": names})
    storage.save_restart_template_import([collision], names, library, connections)
    with pytest.raises(ValueError, match="anderen App-Instanz"):
        storage.save_restart_template_import([collision], names, library, connections)
    assert storage.load_notes() == {collision.key: "Keep"}
    reloaded = storage.load_app_sessions()
    reloaded_item = storage.load_ui_state()[2]["restart_templates"]["items"][-1]
    resolved = resolve_targets(reloaded_item, reloaded)
    assert [(s.display_name, s.hostname, s.port, user) for s, user, _ in resolved] == [
        ("Tést Server", "direct.example", 2200, "ops"), ("lab-alias", "lab.example", 2222, "deploy@example.invalid"),
    ]
    assert resolved[0][0].folder_path == direct.folder_path
    assert resolved[1][2] == template["targets"][1]["checks"]
    assert all(s.source == "app" and s.ssh_fixed_endpoint for s, _, _ in resolved)
    command = _ssh_args(resolved[1][0], "deploy@example.invalid", strict=True)
    assert command[-6:] == ["-p", "2222", "-o", "User=deploy@example.invalid", "--", "lab.example"]
    assert "ProxyCommand=none" in command
    script = render_restart_script(imported, resolved, common_password_required=False, target_passwords_required=[False, False])
    script_path = tmp_path / "generated.py"
    script_path.write_text(script, encoding="utf-8")
    namespace = runpy.run_path(str(script_path))
    targets = namespace["validate_plan"](namespace["PLAN"], namespace["TARGETS"])
    assert namespace["_ssh_args"](targets[1], "deploy@example.invalid", strict=True) == command
    reloaded[-1].hostname = "unexpected.example"
    with pytest.raises(ValueError, match="seit dem Import geändert"):
        resolve_targets(reloaded_item, reloaded)


@pytest.mark.parametrize("option", ["proxyjump", "proxycommand", "hostkeyalias"])
def test_export_rejects_nonportable_ssh_route(monkeypatch, option):
    alias = Session("x", "alias", [], "alias", "user", source="ssh_alias")
    monkeypatch.setattr("ssh_manager_app.restart_template_transfer.subprocess.run", lambda *a, **k:
                        subprocess.CompletedProcess([], 0, f"hostname internal.example\nport 22\nuser user\n{option} local-only\n", ""))
    with pytest.raises(ValueError, match=option):
        build_transfer(new_template([alias]), [alias])


def test_invalid_transfer_targets_are_rejected(tmp_path):
    settings = new_template([])
    base = {"format": "ssh-manager-restart-template", "schema": 1, "template": settings,
            "targets": [{"name": "Node", "host": "2001:db8::1", "port": 22, "user": "ops"}]}
    path = tmp_path / "input.json"
    for bad_values in ({"user": "other host"}, {"host": "-Fconfig"}, {"port": True}, {"folders": ["a/b"]}):
        invalid = deepcopy(base)
        invalid["targets"][0].update(bad_values)
        path.write_text(json.dumps(invalid), encoding="utf-8")
        with pytest.raises(ValueError):
            read_transfer(path)


def test_ssh_key_command_and_probe_use_per_server_accounts(monkeypatch, tmp_path):
    direct = Session("one", "First", [], "node.example", port=22, source="app", ssh_fixed_endpoint=True)
    alias = Session("two", "alias", [], "internal.example", port=2222, source="ssh_config", ssh_user_override="db")
    paths = []

    def write(_prefix, content):
        path = tmp_path / f"key-{len(paths)}.sh"
        path.write_text(content, encoding="utf-8")
        paths.append(path)
        return str(path)

    monkeypatch.setattr("ssh_manager_app.core._find_git_bash", lambda: "bash")
    monkeypatch.setattr("ssh_manager_app.core._write_temp_bash_script", write)
    monkeypatch.setattr("ssh_manager_app.core._SSH_CONFIG_FILE", tmp_path / "config")
    public_key = tmp_path / "id_ed25519.pub"
    public_key.touch()
    with pytest.raises(ValueError, match="Schlüsselpaar"):
        public_key_for_copy(public_key.name)
    public_key.with_suffix("").touch()
    public_key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\nexample\n-----END OPENSSH PRIVATE KEY-----\n")
    with pytest.raises(ValueError, match="öffentlichen OpenSSH-Schlüssel"):
        public_key_for_copy(public_key.name)
    kind, body = b"ssh-ed25519", b"0" * 32
    wire = len(kind).to_bytes(4, "big") + kind + len(body).to_bytes(4, "big") + body
    public_key.write_bytes(kind + b" " + b64encode(wire) + b" synthetickey\n")
    command = build_ssh_copy_id_command([direct, alias], "id_ed25519.pub", "", target_users={"one": "ops", "two": "db"})
    assert len(command.tabs) == 2
    direct_text, alias_text = [path.read_text(encoding="utf-8") for path in paths]
    assert public_key.as_posix() in direct_text
    assert "-o HostName=node.example -o CanonicalizeHostname=no -o ProxyCommand=none -p 22" in direct_text
    assert "-o User=ops" in direct_text and " -- node.example" in direct_text
    assert "-o User=db" in alias_text and " -- alias" in alias_text and "-p 2222" not in alias_text

    def identity(session, user, _cancel):
        if (session.key, user) == ("one", "ops"):
            return "error", SSH_AUTHENTICATION_HELP
        if (session.key, user) == ("two", "db"):
            return "connection", "SSH-Zeitüberschreitung"
        pytest.fail("Verbindung und Benutzer vertauscht")

    monkeypatch.setattr("ssh_manager_app.mass_restart.read_restart_identity", identity)
    assert check_access([(direct, "ops", []), (alias, "db", [])], 2, Event()) == [
        ("Anmeldung abgelehnt", SSH_AUTHENTICATION_HELP), ("Verbindungsfehler", "SSH-Zeitüberschreitung"),
    ]
