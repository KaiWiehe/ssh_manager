from ipaddress import ip_address
from io import StringIO
from types import SimpleNamespace
import json
import shlex
import subprocess
import sys
import threading

from ssh_manager_app import wildfly_discovery as discovery


def remote():
    ns = {"__name__": "fixture"}
    exec(discovery.REMOTE, ns)
    return ns


def test_remote_request_sends_the_search_program_over_stdin(monkeypatch):
    source = 'import sys\nprint("Standort: \'Oberhausen\'")\nprint(sys.argv[1])\n' + '# ' + 'x' * 10000
    monkeypatch.setattr(discovery, "REMOTE", source)
    identity = SimpleNamespace(machine_id="a" * 32, boot_id="12345678-0000-0000-0000-000000000000", endpoint="")

    command, (ready, payload) = discovery._remote_request(identity, "SSHM_DISC_test:")
    assert ready in command and len(command) < 1024
    assert command.isascii() and len(command.splitlines()) == len(payload.splitlines()) == 1
    executable, *args = shlex.split(command)[-4:]
    assert executable == "python3"
    result = subprocess.run([sys.executable, *args], input=payload + "\n", capture_output=True, text=True, check=True)
    assert result.stdout.splitlines() == ["Standort: 'Oberhausen'", "SSHM_DISC_test:"]


def test_xml_uses_management_bindings_offsets_fixed_ports_and_runtime_properties(tmp_path):
    ns = remote()
    config = tmp_path / "standalone.xml"
    config.write_text("""<server xmlns="urn:jboss:domain:15.0">
      <management><management-interfaces><http-interface>
        <socket-binding http="custom-mgmt" https="alternate"/>
      </http-interface></management-interfaces></management>
      <interfaces><interface name="management"><inet-address value="DOLLAR{jboss.bind.address.management:127.0.0.1}"/></interface></interfaces>
      <socket-binding-group default-interface="management" port-offset="DOLLAR{jboss.socket.binding.port-offset:0}">
        <socket-binding name="custom-mgmt" port="DOLLAR{jboss.management.http.port:9990}"/>
        <socket-binding name="alternate" port="9993" fixed-port="true"/>
        <socket-binding name="http" port="8080"/>
      </socket-binding-group>
    </server>""".replace("DOLLAR", "$"), encoding="utf-8")
    cfg = ns["settings_for"]("/srv/wildfly/base", "/opt/wildfly/bin/jboss-cli.sh", config,
                             {"jboss.socket.binding.port-offset": "120", "jboss.management.http.port": "10000",
                              "jboss.bind.address.management": "::1"})
    assert [(str(row[2]), row[3], row[4]) for row in cfg] == [("::1", 10120, False), ("::1", 9993, True)]


def test_candidate_pid_ownership_and_credentials_not_forwarded_to_other_binding(monkeypatch, capsys):
    ns = remote()
    ns["process"] = lambda _: ("web.service", [("/opt/wildfly/bin/jboss-cli.sh", "/var/web", ip_address("0.0.0.0"), 10090, False)])
    found = ns["candidates"](51, {(51, 10090): {ip_address("0.0.0.0")}})
    assert found[0]["settings"]["address"] == "127.0.0.1"
    assert found[0]["owned"]
    ns["listeners"] = lambda: {(52, 10090): {ip_address("0.0.0.0")}}
    assert ns["authenticate"](found[0], "READY") == "changed"
    assert not capsys.readouterr().out
    ns["listeners"] = lambda: {(51, 10090): {ip_address("0.0.0.0")}}
    ns["is_local"] = lambda _: False
    assert ns["authenticate"](found[0], "READY") == "changed"
    assert not capsys.readouterr().out


def test_verified_remote_password_only_used_as_curl_stdin_and_only_reads(monkeypatch, capsys):
    ns = remote()
    found = {"unit": "wildfly.service", "pid": 42, "owned": True,
             "settings": {"cli_path": "/opt/wildfly/bin/jboss-cli.sh", "base_dir": "/var/wildfly",
                          "address": "127.0.0.1", "port": 9990, "https": False}}
    ns["candidates"] = lambda *_: [found]
    ns["listeners"] = dict
    secret = 'fixture "secret" \\ test'
    monkeypatch.setattr(ns["sys"], "stdin", StringIO(json.dumps(["user", secret])))
    reply = {"outcome": "success", "result": {"step-1": {"outcome": "success", "result": "/var/wildfly"},
                                             "step-2": {"outcome": "success", "result": "42@fixture"}}}

    def run(argv, **kwargs):
        assert argv[:2] == ["curl", "-q"]
        assert "--digest" in argv and "--location" not in argv and "--insecure" not in argv
        assert secret not in repr(argv) and argv[-1] == "http://127.0.0.1:9990/management"
        assert kwargs["input"] == 'user = "user:fixture \\"secret\\" \\\\ test"\n'
        request = json.loads(argv[argv.index("--data") + 1])
        assert all(step["operation"] == "read-attribute" for step in request["steps"])
        return SimpleNamespace(returncode=0, stdout=json.dumps(reply) + "\n200")

    monkeypatch.setattr(ns["subprocess"], "run", run)
    assert ns["authenticate"](found, "READY") == "verified"
    assert capsys.readouterr().out == "READY\n"


def test_rejects_bad_discovery_payload_and_preserves_requested_ssh_target(monkeypatch):
    session, cancel = object(), threading.Event()
    identity = SimpleNamespace(machine_id="a" * 32, boot_id="12345678-0000-0000-0000-000000000000", endpoint="")
    monkeypatch.setattr(discovery, "read_restart_identity", lambda *args: ("identity", identity))
    payload = [{"unit": "wildfly.service", "pid": 6, "owned": True,
                "settings": {"cli_path": "/opt/wildfly/bin/jboss-cli.sh", "base_dir": "/srv/wildfly",
                             "address": "127.0.0.1", "port": 9990, "https": False}}]

    def ssh(target, user, command, event, **options):
        assert target is session and user == "ops" and event is cancel
        ready, program = options["initial_input"]
        assert "machine-id" in command and ready in command
        source, (token,) = json.loads(program)
        assert source == discovery.REMOTE
        invalid = dict(payload[0], unit="-bad.service")
        return SimpleNamespace(returncode=0, stdout="test login banner\n" + token + json.dumps(payload + [invalid]))

    monkeypatch.setattr(discovery, "mass_ssh", ssh)
    found = discovery.discover_host(session, "ops", cancel)
    assert len(found.candidates) == 1 and found.identity is identity
    assert found.candidates[0].settings["port"] == 9990


def test_password_verify_sends_secret_only_on_identity_gated_stdin(monkeypatch):
    candidate = discovery.Finding("wildfly.service", 42, True, {
        "cli_path": "/opt/wildfly/bin/jboss-cli.sh", "base_dir": "/var/WildFly 'München'", "address": "::1",
        "port": 9993, "https": True, "expected": [], "scanner_dirs": [],
    })
    identity = SimpleNamespace(machine_id="a" * 32, boot_id="12345678-0000-0000-0000-000000000000", endpoint="")
    secret = "a-secret-not-for-argv"

    def ssh(session, user, command, cancel, **kw):
        script_ready, program = kw["initial_input"]
        assert secret not in command and secret not in program
        assert "machine-id" in command and script_ready in command
        assert json.loads(kw["password"]) == ["manager-fixture", secret]
        source, (token, candidate_json, ready) = json.loads(program)
        assert source == discovery.REMOTE and kw["ready"] == ready != script_ready
        assert json.loads(candidate_json)["settings"]["base_dir"] == candidate.settings["base_dir"]
        return SimpleNamespace(returncode=0, stdout=token + '"verified"')

    monkeypatch.setattr(discovery, "mass_ssh", ssh)
    assert discovery.password_verify(object(), "ops", candidate, identity, "manager-fixture", secret, threading.Event()) == "verified"
