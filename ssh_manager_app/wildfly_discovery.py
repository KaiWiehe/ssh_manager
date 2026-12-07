"""Read-only inventory of running Standalone WildFly on selected SSH targets."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import json
import shlex
import subprocess
from secrets import token_hex

from .mass_restart import (RestartCancelled, _guarded_command, _ssh_verification_error,
                           mass_ssh, probe_wildfly_deployments, read_restart_identity)
from .restart_runtime import UNIT
from .wildfly_deployments import validate_wildfly_settings

AUTH_REQUIRED = "Anmeldung erforderlich"
AUTH_BLOCKED = "Nicht geprüft: Prozess am Port nicht bestätigt"

# Runs using the target's Python 3, without installation. Only typed settings are returned.
REMOTE = r'''
import ipaddress, json, os, posixpath, re, stat, subprocess, sys
from pathlib import Path
import xml.etree.ElementTree as ET

def children(node, name):
    return [child for child in node if child.tag.rsplit("}", 1)[-1] == name]

def one(node, name):
    items = children(node, name)
    if len(items) != 1:
        raise ValueError()
    return items[0]

def resolve(value, properties, depth=0):
    if depth > 4 or value is None:
        raise ValueError()
    if "$" + "{" not in value:
        return value
    match = re.fullmatch(r"\$\{([a-zA-Z0-9._-]+)(?::([^{}]*))?\}", value)
    if not match:
        raise ValueError()
    return resolve(properties.get(match[1], match[2]), properties, depth + 1)

def settings_for(base, cli, cfg, props):
    with os.fdopen(os.open(cfg, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError()
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024 or b"<!DOCTYPE" in raw.replace(b"\x00", b"").upper():
        raise ValueError()
    tree = ET.fromstring(raw)
    if tree.tag.rsplit("}", 1)[-1] != "server":
        raise ValueError()
    props = dict(props)
    for section in children(tree, "system-properties"):
        for prop in children(section, "property"):
            if prop.get("name") and prop.get("value") is not None:
                props.setdefault(prop.get("name"), prop.get("value"))
    binding = one(one(one(tree, "management"), "management-interfaces"), "http-interface")
    management = one(binding, "socket-binding")
    group = one(tree, "socket-binding-group")
    sockets = {item.get("name"): item for item in children(group, "socket-binding")}
    interfaces = {item.get("name"): item for item in children(one(tree, "interfaces"), "interface")}
    endpoints = []
    for protocol in ("http", "https"):
        if protocol not in management.attrib:
            continue
        try:
            sock = sockets[resolve(management.get(protocol), props)]
            port = int(resolve(sock.get("port"), props))
            if resolve(sock.get("fixed-port", "false"), props) != "true":
                port += int(resolve(group.get("port-offset", "0"), props))
            if not 1 <= port <= 65535:
                continue
            interface = interfaces[resolve(sock.get("interface", group.get("default-interface")), props)]
            if children(interface, "any-address"):
                ip = ipaddress.ip_address("0.0.0.0")
            else:
                ip = ipaddress.ip_address(resolve(one(interface, "inet-address").get("value"), props))
            if ip.is_multicast or getattr(ip, "scope_id", None):
                continue
            endpoints.append((cli, base, ip, port, protocol == "https"))
        except (ValueError, KeyError):
            continue
    return endpoints

def process(pid, proc=Path("/proc")):
    with (proc / str(pid) / "cmdline").open("rb") as stream:
        argv = stream.read(256 * 1024).decode("utf-8").rstrip("\0").split("\0")
    if "org.jboss.as.standalone" not in argv:
        return None
    props = {}
    for arg in argv:
        name, sep, value = arg.partition("=")
        if sep and name.startswith("-D"):
            props[name[2:]] = value
        elif sep and name == "-bmanagement":
            props["jboss.bind.address.management"] = value
    for i, arg in enumerate(argv[:-1]):
        if arg == "-bmanagement":
            props["jboss.bind.address.management"] = argv[i+1]
    units = set()
    for line in (proc / str(pid) / "cgroup").read_text().splitlines():
        # Do not mistake a session or container beneath a service for that service.
        path = line.split(":", 2)[-1].split("/")
        if path and re.fullmatch(r"(?!-)[a-zA-Z0-9_.:@-]{1,200}\.service", path[-1]):
            units.add(path[-1])
    if len(units) != 1:
        return None
    home = props.get("jboss.home.dir")
    if not home:
        jars = [Path(arg) for arg in argv if arg.startswith("/") and arg.endswith("/jboss-modules.jar")]
        if len(jars) != 1:
            return None
        home = str(jars[0].parent)
    cli = os.path.normpath(os.path.join(home, "bin", "jboss-cli.sh"))
    base = os.path.normpath(props.get("jboss.server.base.dir", os.path.join(home, "standalone")))
    config = props.get("jboss.server.config.dir", os.path.join(base, "configuration"))
    name = "standalone.xml"
    for i, arg in enumerate(argv):
        if arg.startswith(("-c=", "--server-config=", "--read-only-server-config=")):
            name = arg.split("=", 1)[1]
        elif arg in ("-c", "--server-config", "--read-only-server-config"):
            name = argv[i+1] if i+1 < len(argv) else ""
    if not name or Path(name).name != name or name in (".", "..") or not name.endswith(".xml"):
        return None
    if not all(Path(p).is_absolute() for p in (cli, base, config)):
        return None
    if not os.path.isfile(cli) or not os.access(cli, os.X_OK) or not os.path.isdir(base):
        return None
    return next(iter(units)), settings_for(base, cli, os.path.join(config, name), props)

def listeners():
    try:
        run = subprocess.run(["ss", "-H", "-ltnp"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, timeout=4)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if run.returncode:
        return {}
    items = {}
    for line in run.stdout.splitlines():
        cols = line.split(None, 5)
        if len(cols) < 5:
            continue
        addr, _, port = cols[3].rpartition(":")
        try:
            port = int(port)
            if addr == "*":
                addr = "::"
            bind = ipaddress.ip_address(addr.strip("[]"))
        except ValueError:
            continue
        pids = {int(pid) for pid in re.findall(r"\bpid=(\d+)", cols[5] if len(cols) == 6 else "")}
        items.setdefault((bind, port), set()).update(pids or {None})
    owned = {}
    for (bind, port), pids in items.items():
        if len(pids) == 1 and None not in pids:
            owned.setdefault((next(iter(pids)), port), set()).add(bind)
    return owned

def candidates(pid, sockets):
    found = process(pid)
    if not found:
        return []
    unit, endpoints = found
    records = []
    for cli, base, config_ip, port, tls in endpoints:
        addresses = sockets.get((pid, port), ())
        usable = set()
        for bind in addresses:
            if bind == config_ip or (config_ip.is_unspecified and bind.is_unspecified):
                usable.add(str(bind if not bind.is_unspecified else
                               ipaddress.ip_address("127.0.0.1" if bind.version == 4 else "::1")))
            elif bind.is_unspecified and bind.version == config_ip.version:
                usable.add(str(config_ip))
        if len(usable) > 1:
            continue
        ip = next(iter(usable), str(config_ip))
        if ipaddress.ip_address(ip).is_unspecified:
            ip = "127.0.0.1" if config_ip.version == 4 else "::1"
        records.append(dict(unit=unit, pid=pid, owned=bool(usable),
                            settings=dict(cli_path=cli, base_dir=base, address=ip, port=port, https=tls)))
    return records

def discover():
    sockets = listeners()
    result = []
    for pid in sorted(int(p.name) for p in Path("/proc").iterdir() if p.name.isascii() and p.name.isdigit()):
        try:
            result.extend(candidates(pid, sockets))
        except (OSError, UnicodeError, ET.ParseError, ValueError):
            continue
        if len(result) >= 100:
            break
    return result[:100]

def is_local(address):
    ip = ipaddress.ip_address(address)
    if ip.is_loopback:
        return True
    run = subprocess.run(["ip", "-j", "address", "show"], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, timeout=3)
    if run.returncode:
        return False
    return any(item.get("local") == address for interface in json.loads(run.stdout)
               for item in interface.get("addr_info", []))

def authenticate(candidate, ready):
    # Re-check the process and exact endpoint before accepting credentials.
    matching = [r for r in candidates(candidate["pid"], listeners())
                if r["owned"] and all(r[k] == candidate[k] for k in ("unit", "pid", "settings"))]
    if len(matching) != 1 or not is_local(candidate["settings"]["address"]):
        return "changed"
    print(ready, flush=True)
    user, password = json.loads(sys.stdin.readline(24577))
    cfg_user = (user + ":" + password).replace("\\", "\\\\").replace('"', '\\"')
    conf = 'user = "' + cfg_user + '"\n'
    s = candidate["settings"]
    address = "[%s]" % s["address"] if ":" in s["address"] else s["address"]
    url = "%s://%s:%s/management" % ("https" if s["https"] else "http", address, s["port"])
    runtime = [{"core-service": "platform-mbean"}, {"type": "runtime"}]
    environment = [{"core-service": "server-environment"}]
    data = json.dumps(dict(operation="composite", address=[], steps=[
        {"operation": "read-attribute", "address": environment, "name": "base-dir"},
        {"operation": "read-attribute", "address": runtime, "name": "name"},
    ]))
    run = subprocess.run(
        ["curl", "-q", "--config", "-", "--digest", "--noproxy", "*", "--connect-timeout", "3",
         "--max-time", "7", "--max-filesize", "131072", "--silent", "--write-out", "\n%{http_code}",
         "--header", "Content-Type: application/json", "--data", data, url],
        input=conf, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=9,
    )
    if run.returncode:
        return "unavailable"
    body, _, code = run.stdout.rpartition("\n")
    if code in ("401", "403"):
        return "denied"
    if code != "200":
        return "unavailable"
    response = json.loads(body)
    if response["outcome"] != "success":
        return "denied"
    result = response["result"]
    first, second = result["step-1"], result["step-2"]
    if first["outcome"] != "success" or second["outcome"] != "success":
        return "denied"
    if (posixpath.normpath(first["result"]) != s["base_dir"]
            or second["result"].split("@", 1)[0] != str(candidate["pid"])):
        return "changed"
    return "verified"

if __name__ == "__main__":
    token = sys.argv[1]
    if len(sys.argv) == 2:
        print(token + json.dumps(discover(), ensure_ascii=True))
    else:
        try:
            result = authenticate(json.loads(sys.argv[2]), sys.argv[3])
        except (OSError, ValueError, UnicodeError, TypeError, KeyError, ET.ParseError, subprocess.TimeoutExpired):
            result = "unavailable"
        print(token + json.dumps(result))
'''


@dataclass(frozen=True)
class Finding:
    unit: str
    pid: int
    owned: bool
    settings: dict


@dataclass(frozen=True)
class HostFindings:
    candidates: tuple
    note: str
    identity: object = field(default=None, repr=False)


def _line(output, token):
    if len(output) > 1024 * 1024:
        raise ValueError()
    lines = [line[len(token):] for line in output.splitlines() if line.startswith(token)]
    if len(lines) != 1:
        raise ValueError()
    return json.loads(lines[0])


def _findings(raw):
    if not isinstance(raw, list) or len(raw) > 100:
        raise ValueError()
    validated = []
    for record in raw:
        if not isinstance(record, dict):
            continue
        unit, pid, owned = record.get("unit"), record.get("pid"), record.get("owned")
        if not isinstance(unit, str) or not UNIT.fullmatch(unit) or type(pid) is not int or pid < 1 or type(owned) is not bool:
            continue
        raw_settings = record.get("settings")
        if not isinstance(raw_settings, dict) or set(raw_settings) != {"cli_path", "base_dir", "address", "port", "https"}:
            continue
        try:
            settings = validate_wildfly_settings(raw_settings)
        except ValueError:
            continue
        found = Finding(unit, pid, owned, settings)
        if found not in validated:
            validated.append(found)
    return tuple(sorted(validated, key=lambda x: (x.unit.casefold(), x.pid, not x.settings["https"], x.settings["port"])))


def _remote_request(identity, *args):
    # Git for Windows SSH can truncate long commands. Only send the short loader as argv.
    ready = "SSHM_SCRIPT_" + token_hex(16)
    loader = ("import json,sys; source, args = json.loads(sys.stdin.readline()); "
              "sys.argv[1:] = args; exec(compile(source, '<wildfly-discovery>', 'exec'))")
    command = _guarded_command(identity, shlex.join(["python3", "-I", "-c", loader]), ready)
    return command, (ready, json.dumps([REMOTE, args], ensure_ascii=True))


def discover_host(session, user, cancel):
    try:
        kind, identity = read_restart_identity(session, user, cancel)
        if kind != "identity":
            return HostFindings((), identity)
        token = "SSHM_DISC_" + token_hex(16) + ":"
        command, initial_input = _remote_request(identity, token)
        completed = mass_ssh(session, user, command, cancel, timeout=18, initial_input=initial_input)
        if completed.returncode:
            return HostFindings((), _ssh_verification_error(completed) or
                                "Erkennung nicht möglich. Python 3, SSH-Zugang und Leserechte prüfen.")
        candidates = _findings(_line(completed.stdout, token))
    except RestartCancelled:
        return HostFindings((), "Abgebrochen.")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return HostFindings((), "WildFly-Erkennung nicht abgeschlossen.")
    return HostFindings(candidates, "" if candidates else
                        "Keine eindeutig erkennbare Standalone-Instanz. Läuft der Dienst und sind Prozess und Konfiguration lesbar?",
                        identity)


def discover_targets(targets, cancel):
    with ThreadPoolExecutor(max_workers=min(6, max(1, len(targets)))) as executor:
        futures = [executor.submit(discover_host, session, user, cancel) for session, user, _ in targets]
        return [future.result() for future in futures]


def local_verify(session, user, finding, identity, cancel):
    try:
        if identity is None:
            return "Nicht verifiziert: SSH-Ziel nicht eindeutig."
        outcome, detail = probe_wildfly_deployments(session, user, finding.unit, finding.settings, identity, cancel,
                                                   inventory=True)
    except RestartCancelled:
        return "Abgebrochen."
    if outcome == "snapshot":
        return detail
    if "Authentifizierung" in detail:
        if finding.settings.get("ssh_user"):
            return "Nicht verifiziert: SSH-Anmeldung gelungen, aber WildFly-Leseberechtigung fehlt."
        return AUTH_REQUIRED if finding.owned else AUTH_BLOCKED
    return "Nicht verifiziert: " + detail


def password_verify(session, user, finding, identity, login, secret, cancel):
    if not finding.owned or identity is None or cancel.is_set():
        return "changed"
    if (not login or ":" in login or not login.isprintable() or not secret or not secret.isprintable()
            or len(login) > 256 or len(secret) > 2048):
        raise ValueError("Ungültige Zugangsdaten.")
    token = "SSHM_AUTH_" + token_hex(16) + ":"
    ready = "SSHM_READY_" + token_hex(16)
    settings = {k: finding.settings[k] for k in ("cli_path", "base_dir", "address", "port", "https")}
    candidate = json.dumps(dict(unit=finding.unit, pid=finding.pid, settings=settings), ensure_ascii=True)
    command, initial_input = _remote_request(identity, token, candidate, ready)
    try:
        completed = mass_ssh(session, user, command, cancel, timeout=14, initial_input=initial_input,
                             password=json.dumps([login, secret], ensure_ascii=True), ready=ready)
        if not completed.returncode:
            status = _line(completed.stdout, token)
            if status in ("verified", "changed", "denied", "unavailable"):
                return status
    except RestartCancelled:
        return "cancelled"
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return "unavailable"
