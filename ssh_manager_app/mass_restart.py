"""Verified, two-phase restart runs shared by the editor and standalone export."""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from datetime import datetime
from hashlib import sha256
from ipaddress import ip_address
import os
from pathlib import Path
import queue
import re
from secrets import token_hex
import shlex
import signal
import subprocess
import threading
import time
import traceback

from .restart_runtime import (RestartResult, RestartScheduler, SshTarget, _ssh_args,
                              execution_policy, service_probe_result)
from .restart_winjob import CREATE_SUSPENDED, WindowsRestartJob
from .ssh_failures import SSH_AUTHENTICATION_HELP, ssh_authentication_failed
from .wildfly_deployments import (WILDFLY_CGROUP_ERROR, WILDFLY_CLI_ERROR, WILDFLY_LOCAL_ADDRESS_ERROR, WILDFLY_SCANNER_ERROR,
                                 WildFlyScannerInspectionRequired,
                                 parse_wildfly_snapshot, wildfly_deployment_result,
                                 wildfly_expected_deployments, wildfly_probe_command)


MACHINE_ID_FILE = "/etc/machine-id"
BOOT_ID_FILE = "/proc/sys/kernel/random/boot_id"
IDENTITY_MARKER = "__SSH_MANAGER_RESTART_ID__"
MACHINE_ID = re.compile(r"[0-9a-f]{32}")
RESTART_BOOT_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
EMPTY_BOOT_ID = "00000000-0000-0000-0000-000000000000"
IDENTITY_COMMAND = (
    f"machine=$(cat {MACHINE_ID_FILE}) && boot=$(cat {BOOT_ID_FILE}) "
    f"&& printf '{IDENTITY_MARKER}:%s:%s:%s\\n' \"$machine\" \"$boot\" \"${{SSH_CONNECTION-}}\""
)
IDENTITY_CHANGED = 79
REBOOT_COMMAND = "reboot"
PROBE_TIMEOUT = 8
SSH_HOST_KEY_HELP = "SSH-Hostschlüssel nicht verifiziert. Vertrauenswürdig hinterlegten Schlüssel für Ziel und Sprunghost prüfen."
WILDFLY_PROBE_TIMEOUT = 15
REBOOT_REQUEST_TIMEOUT = 20


@dataclass(frozen=True)
class RestartIdentity:
    machine_id: str
    boot_id: str
    endpoint: str = ""


@dataclass(frozen=True)
class RestartPreflight(RestartResult):
    identity: RestartIdentity | None = None
    wildfly_expected: dict[str, frozenset[str]] = field(default_factory=dict)
    wildfly_before: tuple[str, ...] = ()


class RestartCancelled(Exception):
    pass


def validate_sudo_password(password):
    if not isinstance(password, str) or len(password) > 4096 or any(char in password for char in "\r\n\x00"):
        raise ValueError("sudo-Passwort: maximal 4096 Zeichen, keine Zeilenumbrüche oder Nullzeichen.")


def _terminate_restart_ssh(process, job, *, collect_pipes):
    try:
        if job is not None:
            job.terminate()
            if process.poll() is None:
                process.kill()  # Also handles failure before assignment to the job.
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    if collect_pipes:
        try:
            process.communicate(timeout=1)
            return
        except subprocess.TimeoutExpired:
            pass
    process.wait(timeout=1)


def _collect_ssh_stream(stream, output, *, on_line=None):
    with stream:
        for line in iter(stream.readline, b""):
            if on_line:
                on_line(line)
            output.extend(line)


def _wait_for_ssh(process, cancel, deadline, timeout, *, capture_output):
    while not cancel.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, timeout)
        try:
            if capture_output:
                return process.communicate(timeout=min(.1, remaining))
            process.wait(timeout=min(.1, remaining))
            return
        except subprocess.TimeoutExpired:
            continue
    raise RestartCancelled


def _ssh_with_verified_input(process, responses, cancel, deadline, timeout):
    """Send each line only after its readiness marker on this SSH connection."""
    stdout, stderr = bytearray(), bytearray()
    pending = iter((marker.encode("ascii"), value) for marker, value in responses)
    response = next(pending)

    def on_stdout(line):
        nonlocal response
        if response is None or line.rstrip(b"\r\n") != response[0]:
            return
        if cancel.is_set() or time.monotonic() >= deadline:
            return
        value = response[1]
        response = next(pending, None)
        try:
            process.stdin.write((value + "\n").encode("utf-8"))
            if response is None:
                process.stdin.close()
            else:
                process.stdin.flush()
        except (OSError, ValueError):
            pass

    readers = [
        threading.Thread(target=_collect_ssh_stream, args=(process.stdout, stdout),
                         kwargs={"on_line": on_stdout}, daemon=True),
        threading.Thread(target=_collect_ssh_stream, args=(process.stderr, stderr), daemon=True),
    ]
    for reader in readers:
        reader.start()
    _wait_for_ssh(process, cancel, deadline, timeout, capture_output=False)
    for reader in readers:
        reader.join(timeout=max(0, min(1, deadline - time.monotonic())))
    if any(reader.is_alive() for reader in readers):
        raise subprocess.TimeoutExpired(process.args, timeout)
    return stdout, stderr


def mass_ssh(session: SshTarget, user, command, cancel, *, timeout=PROBE_TIMEOUT, password="", ready="",
             explicit_user=False, initial_input=None):
    if cancel.is_set():
        raise RestartCancelled
    if password and not ready:
        raise ValueError("Interner Fehler: sudo-Passwort erfordert einen verifizierten SSH-Kanal.")
    responses = [initial_input] if initial_input is not None else []
    if password:
        responses.append((ready, password))
    options = {"explicit_user": True} if explicit_user else {}
    args = [*_ssh_args(session, user, strict=True, **options), command]
    deadline = time.monotonic() + timeout
    with ExitStack() as resources:
        job = WindowsRestartJob() if os.name == "nt" else None
        if job is not None:
            resources.callback(job.close)
        flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0) | CREATE_SUSPENDED) if job else 0
        process = subprocess.Popen(
            args, stdin=subprocess.PIPE if responses else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, "LC_ALL": "C"},
            creationflags=flags, start_new_session=os.name != "nt",
        )
        try:
            if job is not None:
                if cancel.is_set():
                    raise RestartCancelled
                job.attach_and_resume(process.pid)
            if responses:
                stdout, stderr = _ssh_with_verified_input(process, responses, cancel, deadline, timeout)
            else:
                stdout, stderr = _wait_for_ssh(process, cancel, deadline, timeout, capture_output=True)
            return subprocess.CompletedProcess(args, process.returncode, stdout.decode("utf-8", "replace"),
                                               stderr.decode("utf-8", "replace"))
        except BaseException:
            _terminate_restart_ssh(process, job, collect_pipes=not responses)
            raise
        finally:
            if responses:
                # Terminate first on error so a pending write cannot block closing the pipe.
                try:
                    process.stdin.close()
                except OSError:
                    pass


def _ssh_verification_error(result):
    if result.returncode != 255:
        return ""
    error = result.stderr.casefold()
    if any(marker in error for marker in ("host key verification failed", "remote host identification has changed",
                                          "requested strict checking", "host key is revoked")):
        return SSH_HOST_KEY_HELP
    if ssh_authentication_failed(result.returncode, result.stderr):
        return SSH_AUTHENTICATION_HELP
    return ""


def read_restart_identity(session, user, cancel, *, timeout=PROBE_TIMEOUT):
    try:
        result = mass_ssh(session, user, IDENTITY_COMMAND, cancel, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "connection", "SSH-Zeitüberschreitung"
    except OSError:
        return "error", "OpenSSH konnte nicht ausgeführt werden."
    failure = _ssh_verification_error(result)
    if failure:
        return "error", failure
    if result.returncode == 255:
        return "connection", "SSH nicht erreichbar"
    rows = [line.split(":", 3) for line in result.stdout.splitlines() if line.startswith(IDENTITY_MARKER + ":")]
    if (result.returncode or len(rows) != 1 or len(rows[0]) < 3
            or not MACHINE_ID.fullmatch(rows[0][1]) or rows[0][1] == "0" * 32
            or not RESTART_BOOT_ID.fullmatch(rows[0][2]) or rows[0][2] == EMPTY_BOOT_ID):
        return "missing", "Gültige Maschinen- oder Boot-ID nicht ermittelbar."
    connection = rows[0][3] if len(rows[0]) == 4 else ""
    fields = connection.split(" ")
    endpoint = ""
    if len(fields) == 4:
        try:
            ip_address(fields[2])
            if fields[3].isascii() and fields[3].isdigit() and len(fields[3]) <= 5 and 1 <= int(fields[3]) <= 65535:
                endpoint = f"{fields[2]} {fields[3]}"
        except ValueError:
            pass
    return "identity", RestartIdentity(rows[0][1], rows[0][2], endpoint)


def _guarded_command(identity, command, ready=""):
    announce = f"printf '%s\\n' {ready}; " if ready else ""
    guard = (f'test "$(cat {MACHINE_ID_FILE})" = {identity.machine_id} '
             f'&& test "$(cat {BOOT_ID_FILE})" = {identity.boot_id}')
    if identity.endpoint:
        guard += ' && test "${SSH_CONNECTION#* * }" = ' + shlex.quote(identity.endpoint)
    return f"{guard} || exit {IDENTITY_CHANGED}; " + announce + command


def _sudo_command(password, *, permission_check=False):
    mode = "-S" if password else "-n"
    query = "-l " if permission_check else ""
    return f"sudo {mode} -p '' {query}-- {REBOOT_COMMAND}"


def _call_restart_sudo(session, user, password, identity, cancel, *, timeout=PROBE_TIMEOUT, permission_check=False):
    ready = "__SSH_MANAGER_SUDO_READY_" + token_hex(16)
    finished = "__SSH_MANAGER_SUDO_DONE_" + token_hex(16)
    sudo = _sudo_command(password, permission_check=permission_check)
    command = _guarded_command(identity, f"{sudo} && printf '%s\\n' {finished}", ready)
    result = mass_ssh(session, user, command, cancel, timeout=timeout, password=password, ready=ready)
    lines = result.stdout.splitlines()
    confirmed = (lines.count(ready) == 1 and lines.count(finished) == 1 and lines.index(ready) < lines.index(finished))
    return result, confirmed


def _probe_restart_unit(session, user, unit, identity, cancel, *, timeout=PROBE_TIMEOUT):
    command = f"systemctl show --property=LoadState --property=ActiveState -- {shlex.quote(unit)}"
    try:
        result = mass_ssh(session, user, _guarded_command(identity, command), cancel, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "connection", "Zeitüberschreitung der SSH-Abfrage"
    except OSError:
        return "error", "OpenSSH konnte nicht ausgeführt werden."
    failure = _ssh_verification_error(result)
    if failure:
        return "error", failure
    if result.returncode == IDENTITY_CHANGED:
        return "error", "Zielidentität oder Boot-ID hat sich während der Prüfung geändert."
    if result.returncode == 255:
        return "connection", "SSH nicht erreichbar"
    return service_probe_result(result)


def _read_wildfly_probe(session, user, command, cancel, timeout, *, alternate=False):
    try:
        options = {"explicit_user": True} if alternate else {}
        result = mass_ssh(session, user, command, cancel, timeout=timeout, **options)
    except subprocess.TimeoutExpired:
        return "connection", "Zeitüberschreitung der WildFly-Abfrage."
    except OSError:
        return "error", "OpenSSH konnte nicht ausgeführt werden."
    failure = _ssh_verification_error(result)
    if failure == SSH_AUTHENTICATION_HELP and alternate:
        return "error", (f"SSH-Schlüssel für {user} nicht akzeptiert. In „WildFly erkennen“ → "
                         "„WildFly-SSH-Schlüssel übertragen…“ für diesen Server hinterlegen. "
                         "Falls schon übertragen, lokalen Schlüssel bzw. SSH-Agent prüfen.")
    if failure:
        return "error", failure
    failures = {
        IDENTITY_CHANGED: "Zielidentität oder Boot-ID hat sich während der WildFly-Abfrage geändert.",
        WILDFLY_LOCAL_ADDRESS_ERROR: "Management-IP ist keine verifizierbare lokale Adresse des SSH-Ziels.",
        WILDFLY_CLI_ERROR: "jboss-cli.sh fehlt oder ist für den SSH-Benutzer nicht ausführbar.",
        WILDFLY_SCANNER_ERROR: "Mindestens ein Scanner-Verzeichnis ist für den SSH-Benutzer nicht lesbar.",
        WILDFLY_CGROUP_ERROR: "Lokale systemd-Prozessgruppe konnte nicht gelesen werden.",
    }
    if result.returncode in failures:
        return "error", failures[result.returncode]
    if result.returncode == 255:
        return "connection", "SSH nicht erreichbar."
    if result.returncode:
        diagnostic = (result.stdout + "\n" + result.stderr).casefold()
        if any(text in diagnostic for text in ("authentication", "username:", "password:", "permission denied",
                                               "not authorized", "unauthorized")):
            return "error", "WildFly-Authentifizierung oder Leseberechtigung fehlgeschlagen."
        if any(text in diagnostic for text in ("connection refused", "failed to connect", "unable to connect",
                                               "not available at", "connection timed out", "command timeout")):
            return "connection", "WildFly-Management noch nicht erreichbar."
        return "error", "WildFly-CLI-Aufruf fehlgeschlagen. CLI, Management-Port und Leserechte prüfen."
    return "output", result.stdout


def probe_wildfly_deployments(session, user, unit, settings, identity, cancel, *, timeout=WILDFLY_PROBE_TIMEOUT, inventory=False):
    if inventory:
        settings = {**settings, "scanner_dirs": []}
    deadline = time.monotonic() + timeout
    scanner_checks = (True,) if settings["scanner_dirs"] else (False, True)
    for inspect_scanners in scanner_checks:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "connection", "Zeitüberschreitung der WildFly-Abfrage."
        token = "SSH_MANAGER_WILDFLY_" + token_hex(16)
        command = _guarded_command(identity, wildfly_probe_command(settings, token, unit, inspect_scanners=inspect_scanners))
        login = settings.get("ssh_user")
        if login:
            kind, output = _read_wildfly_probe(session, login, command, cancel, remaining, alternate=True)
        else:
            kind, output = _read_wildfly_probe(session, user, command, cancel, remaining)
        if kind != "output":
            return kind, output
        try:
            return "snapshot", parse_wildfly_snapshot(output, token, settings, inspect_scanners=inspect_scanners,
                                                      inventory=inventory)
        except WildFlyScannerInspectionRequired:
            continue
        except ValueError as error:
            return "error", str(error)
    return "error", "WildFly-Scanner-Konfiguration konnte nicht verifiziert werden."


def inspect_wildfly_deployments(session, user, unit, settings, cancel):
    kind, identity = read_restart_identity(session, user, cancel)
    if kind != "identity":
        return "error", "nicht geprüft", identity
    kind, state = _probe_restart_unit(session, user, unit, identity, cancel)
    if kind != "state":
        return "error", "nicht geprüft", state
    kind, snapshot = probe_wildfly_deployments(session, user, unit, settings, identity, cancel)
    if kind != "snapshot":
        return "error", state, snapshot
    try:
        expected = wildfly_expected_deployments(settings, snapshot)
    except ValueError as error:
        return "error", state, str(error)
    ready, _, detail = wildfly_deployment_result(snapshot, expected, show_ok=True)
    return ("ok" if state == "active" and ready else "mismatch"), state, detail


def check_restart_target(session, user, checks, password, cancel, report, reserve_identity=None, *, bind_endpoint=False):
    states = {"SSH-Vertrauen": "offen", "SSH-Anmeldung": "offen", "Zielidentität": "offen",
              "Dienste": "offen" if checks else "keine Prüfung",
              "WildFly": "offen" if any("wildfly" in check for check in checks) else "keine Prüfung",
              "sudo": "offen"}

    def summary():
        return " · ".join(f"{step}: {status}" for step, status in states.items())

    def failed(detail, identity=None):
        return RestartPreflight("error", detail + "\n" + summary(), identity=identity)

    report("preflight", "Vorprüfung gestartet · SSH-Vertrauen, Anmeldung und Zielidentität werden geprüft")
    kind, identity = read_restart_identity(session, user, cancel)
    if kind != "identity":
        if identity == SSH_HOST_KEY_HELP:
            states["SSH-Vertrauen"] = "blockiert"
        elif identity == SSH_AUTHENTICATION_HELP:
            states.update({"SSH-Vertrauen": "bestätigt", "SSH-Anmeldung": "abgelehnt"})
        elif kind == "missing":
            states.update({"SSH-Vertrauen": "bestätigt", "SSH-Anmeldung": "bestätigt", "Zielidentität": "blockiert"})
        return failed(identity)

    states.update({"SSH-Vertrauen": "bestätigt", "SSH-Anmeldung": "bestätigt", "Zielidentität": "bestätigt"})
    if reserve_identity:
        conflict = reserve_identity(identity)
        if conflict:
            states["Zielidentität"] = "blockiert"
            return failed(conflict, identity)
    boot = identity if bind_endpoint else RestartIdentity(identity.machine_id, identity.boot_id)
    if checks:
        report("preflight", "SSH und Zielidentität bestätigt · Dienste werden geprüft")
    failures = []
    deployment_notes = []
    deployment_targets = {}
    deployment_failures = []
    unit_problem = False
    wildfly_problem = False
    for check in checks:
        unit = check["unit"]
        kind, state = _probe_restart_unit(session, user, unit, boot, cancel)
        if kind != "state":
            unit_problem = True
            failures.append(f"{unit}: {state}")
            continue
        if "wildfly" in check:
            kind, snapshot = probe_wildfly_deployments(session, user, unit, check["wildfly"], identity, cancel)
            if kind != "snapshot":
                wildfly_problem = True
                failures.append(f"{unit}: WildFly · {snapshot}")
                continue
            try:
                expected = wildfly_expected_deployments(check["wildfly"], snapshot)
            except ValueError as error:
                wildfly_problem = True
                failures.append(f"{unit}: {error}")
                continue
            deployment_targets[unit] = expected
            _, failed_deployment, detail = wildfly_deployment_result(snapshot, expected)
            note = f"{unit} · vor Neustart · {detail}"
            deployment_notes.append(note)
            if failed_deployment:
                deployment_failures.append(note)
    if checks:
        states["Dienste"] = "blockiert" if unit_problem else "überprüfbar"
    if any("wildfly" in check for check in checks):
        states["WildFly"] = "blockiert" if wildfly_problem else "offen" if unit_problem else (
            "Vorbefund" if deployment_failures else "überprüfbar")
    if failures:
        return failed("Vorprüfung der Dienste fehlgeschlagen\n" + "\n".join(failures), identity)
    report("preflight", "SSH und Zielidentität bestätigt · sudo-Berechtigung wird geprüft")
    states["sudo"] = "blockiert"
    try:
        result, confirmed = _call_restart_sudo(session, user, password, boot, cancel, permission_check=True)
    except (OSError, subprocess.TimeoutExpired):
        return failed("sudo-Berechtigung für reboot nicht verifiziert. SSH-Verbindung prüfen.", identity)
    failure = _ssh_verification_error(result)
    if failure:
        return failed(failure, identity)
    if result.returncode == IDENTITY_CHANGED:
        states["Zielidentität"] = "geändert"
        return failed("Zielidentität oder Boot-ID hat sich während der Vorprüfung geändert.", identity)
    if result.returncode or not confirmed:
        return failed("sudo-Berechtigung für reboot nicht verifiziert. sudoers und Passwortmodus prüfen.", identity)
    states["sudo"] = "bestätigt"
    report("preflight", "\n".join(["Vorprüfung bestanden; wartet auf den gesamten Plan", *deployment_notes]))
    return RestartPreflight("online", "\n".join(
        [summary(), *deployment_notes]), identity=identity,
                            wildfly_expected=deployment_targets, wildfly_before=tuple(deployment_failures))


def _request_verified_reboot(session, user, password, identity, cancel, timeout, report):
    try:
        result, confirmed = _call_restart_sudo(session, user, password, identity, cancel, timeout=timeout)
    except subprocess.TimeoutExpired:
        report("waiting_ssh", "SSH-Zeitüberschreitung nach Neustartanforderung. Warte auf Boot-ID-Nachweis.")
        return None
    except OSError:
        return RestartResult("error", "Lokaler SSH-Fehler. Serverzustand vor einer Wiederholung prüfen.",
                             request_state="unknown")
    failure = _ssh_verification_error(result)
    if failure:
        return RestartResult("error", failure)
    if result.returncode == IDENTITY_CHANGED:
        return RestartResult("error", "Zielidentität oder Boot-ID hat sich seit der Vorprüfung geändert. Kein Neustart ausgelöst.")
    if result.returncode not in (0, 255):
        # The command may have reached sudo before shutdown closed the SSH session.
        # Do not retry the command or infer failure from this exit status alone.
        report("waiting_ssh", f"Neustartanforderung unklar (SSH-Rückgabecode {result.returncode}); prüfe die Boot-ID")
    elif result.returncode == 0 and confirmed:
        report("request_confirmed", "Neustartanforderung bestätigt; warte auf neue Boot-ID")
    else:
        report("waiting_ssh", "Status der Neustartanforderung offen; warte auf Boot-ID-Nachweis")
    return None


def wait_for_new_boot(session, user, original, deadline, cancel, report, monotonic, poll_interval, known_boot_ids=()):
    previous = None
    while (remaining := deadline - monotonic()) > 0 and not cancel.is_set():
        kind, current = read_restart_identity(session, user, cancel, timeout=min(PROBE_TIMEOUT, remaining))
        if monotonic() >= deadline:
            break
        if kind == "error":
            return None, RestartResult("error", current)
        if kind == "identity" and current.machine_id != original.machine_id:
            return None, RestartResult("error", "SSH führt zu einer anderen Maschine. Neustart nicht bestätigt.")
        if kind == "identity" and original.endpoint and current.endpoint != original.endpoint:
            return None, RestartResult("error", "SSH-Zieladresse oder Port hat sich geändert. Neustart nicht bestätigt.")
        if kind == "identity" and current.boot_id != original.boot_id:
            if current.boot_id in known_boot_ids:
                return None, RestartResult("error", "SSH meldet die Boot-ID eines anderen Plan-Ziels. Neustart nicht bestätigt.")
            current = RestartIdentity(current.machine_id, current.boot_id, original.endpoint)
            if previous == current:
                report("boot_confirmed", "SSH online und Boot-ID geändert")
                return current, None
            previous = current
            report("waiting_ssh", "Neue Boot-ID erkannt; warte auf zweite Abfrage")
        else:
            previous = None
            state = "SSH offline" if kind == "connection" else "SSH erreichbar; warte auf neue gültige Boot-ID"
            report("waiting_ssh", state)
        cancel.wait(max(0, min(poll_interval, deadline - monotonic())))
    if cancel.is_set():
        raise RestartCancelled
    return None, RestartResult("timeout", "Neustart nicht bestätigt. Innerhalb der Frist keine stabile neue Boot-ID erhalten.")


def wait_for_restart_services(session, user, checks, identity, timeout, cancel, report, monotonic, poll_interval,
                              wildfly_expected=None, *, once=False):
    deadline = monotonic() + timeout
    latest = {check["unit"]: "nicht geprüft" for check in checks}
    deployments = {check["unit"]: "nicht geprüft" for check in checks if "wildfly" in check}
    service_results = dict.fromkeys(latest, "open")
    deployment_results = dict.fromkeys(deployments, "open")
    failed_deployments = set()
    wildfly_expected = wildfly_expected or {}
    evidence = "Boot-ID geändert; SSH wieder erreichbar"

    def outcome(results):
        if not results:
            return ""
        if "mismatch" in results.values():
            return "mismatch"
        return "ok" if all(value == "ok" for value in results.values()) else "open"

    def result(status, message):
        details = [f"{check['unit']}: Soll {check['expected']}, Ist {latest[check['unit']]}" for check in checks]
        details.extend(f"{unit} · WildFly · {state}" for unit, state in deployments.items())
        return RestartResult(status, "\n".join([evidence, message, *details]), includes_service_states=True,
                             boot_confirmed=True, services=outcome(service_results),
                             deployments=outcome(deployment_results))

    def update_progress(values, unit, value):
        if values[unit] == value:
            return
        values[unit] = value
        details = [f"{item}: {state}" for item, state in latest.items()]
        details.extend(f"{item} · WildFly · {state}" for item, state in deployments.items())
        report("waiting_service", "\n".join(details))

    if any(not wildfly_expected.get(unit) for unit in deployments):
        return result("error", "Soll-Deployments aus der Vorprüfung fehlen.")
    while monotonic() < deadline and not cancel.is_set():
        matches = True
        for check in checks:
            remaining = deadline - monotonic()
            if remaining <= 0 or cancel.is_set():
                matches = False
                break
            unit = check["unit"]
            kind, state = _probe_restart_unit(session, user, unit, identity, cancel, timeout=min(PROBE_TIMEOUT, remaining))
            update_progress(latest, unit, state)
            if kind == "error":
                service_results[unit] = "open"
                if unit in deployment_results:
                    deployment_results[unit] = "open"
                    update_progress(deployments, unit, "nicht verifiziert · Dienstabfrage fehlgeschlagen")
                return result("error", "Dienstprüfung fehlgeschlagen")
            service_ready = kind == "state" and state == check["expected"]
            service_results[unit] = "ok" if service_ready else "mismatch" if kind == "state" else "open"
            matches &= service_ready
            if unit not in deployments:
                continue
            if not service_ready:
                failed_deployments.discard(unit)
                deployment_results[unit] = "open"
                update_progress(deployments, unit, "wartet auf aktiven Dienst")
                continue
            remaining = deadline - monotonic()
            if remaining <= 0 or cancel.is_set():
                matches = False
                break
            kind, snapshot = probe_wildfly_deployments(session, user, unit, check["wildfly"], identity, cancel,
                                                        timeout=min(WILDFLY_PROBE_TIMEOUT, remaining))
            if kind != "snapshot":
                failed_deployments.discard(unit)
                deployment_results[unit] = "open"
                update_progress(deployments, unit, snapshot)
                if kind == "error":
                    return result("error", "WildFly-Abfrage fehlgeschlagen")
                matches = False
                continue
            ready, failed, detail = wildfly_deployment_result(snapshot, wildfly_expected[unit])
            deployment_results[unit] = "ok" if ready else "mismatch" if failed else "open"
            if failed:
                failed_deployments.add(unit)
            else:
                failed_deployments.discard(unit)
            update_progress(deployments, unit, detail)
            matches &= ready
        if matches and monotonic() <= deadline and not cancel.is_set():
            return result("online", "Alle Service- und Deployment-Sollzustände erfüllt" if deployments
                          else "Alle Service-Sollzustände erfüllt")
        if once:
            return result("error", "Dienst- oder Deployment-Sollzustände sind noch offen.")
        cancel.wait(max(0, min(poll_interval, deadline - monotonic())))
    if cancel.is_set():
        return result("stopped", "Dienstüberwachung abgebrochen")
    if failed_deployments:
        return result("error", "WildFly meldete fehlgeschlagene Deployments bis zum Ende der Service-Wartezeit")
    return result("timeout", "Service-Wartezeit abgelaufen")


def run_prepared_restart(session, user, checks, take_password, original, reboot_timeout, service_timeout,
                         cancel, report, known_boot_ids=(), *, monotonic=time.monotonic, poll_interval=2,
                         wildfly_expected=None):
    if cancel.is_set():
        return RestartResult("not_started", "Neustart wurde nicht ausgelöst")
    if any("wildfly" in check and not (wildfly_expected or {}).get(check["unit"]) for check in checks):
        return RestartResult("error", "Soll-Deployments aus der Vorprüfung fehlen. Neustart wurde nicht ausgelöst.")
    deadline = monotonic() + reboot_timeout
    report("restarting", "Sende Neustartanforderung")
    request_state = "unknown"
    request_note = ""

    def report_request(state, detail):
        nonlocal request_state, request_note
        if state == "request_confirmed":
            request_state = "confirmed"
        elif state == "waiting_ssh":
            request_note = detail
        report(state, detail)

    try:
        failure = _request_verified_reboot(session, user, take_password(), original, cancel,
                                           min(REBOOT_REQUEST_TIMEOUT, reboot_timeout), report_request)
        if failure:
            return failure
        identity, failure = wait_for_new_boot(session, user, original, deadline, cancel, report, monotonic, poll_interval,
                                              known_boot_ids)
        if failure:
            detail = failure.detail
            if request_note:
                detail += "\n" + request_note
            return replace(failure, detail=detail, request_state=request_state)
    except RestartCancelled:
        return RestartResult("stopped", "SSH-Aufruf beendet. Zustand der Neustartanforderung prüfen.",
                             request_state=request_state)
    if not checks:
        return RestartResult("online", "Boot-ID geändert; SSH wieder erreichbar",
                             request_state=request_state, boot_confirmed=True)
    try:
        result = wait_for_restart_services(session, user, checks, identity, service_timeout, cancel,
                                           report, monotonic, poll_interval, wildfly_expected)
        return replace(result, request_state=request_state, boot_confirmed=True)
    except RestartCancelled:
        return RestartResult("stopped", "Boot-ID geändert; Dienstüberwachung abgebrochen",
                             request_state=request_state, boot_confirmed=True, services="open",
                             deployments="open" if wildfly_expected else "")


def recheck_restart_status(session, user, checks, preflight, known_boot_ids, cancel):
    """Compare the live target with the pre-reboot snapshot using read-only probes."""
    original = preflight.identity
    before = None
    for _ in range(2):
        kind, current = read_restart_identity(session, user, cancel)
        if kind != "identity":
            return RestartResult("error", current)
        if current.machine_id != original.machine_id or (original.endpoint and current.endpoint != original.endpoint):
            return RestartResult("error", "SSH-Ziel oder Port hat sich geändert. Boot-Nachweis bleibt offen.")
        if current.boot_id == original.boot_id:
            return RestartResult("error", "SSH erreichbar · ursprüngliche Boot-ID unverändert.")
        if current.boot_id in known_boot_ids or (before is not None and before != current):
            return RestartResult("error", "Kein stabiler neuer Boot für dieses Ziel nachgewiesen.")
        before = current
    if not checks:
        return RestartResult("online", "Neuer Boot bestätigt · SSH erreichbar", boot_confirmed=True)
    timeout = max(PROBE_TIMEOUT, len(checks) * (PROBE_TIMEOUT + WILDFLY_PROBE_TIMEOUT))
    return wait_for_restart_services(session, user, checks, current, timeout, cancel, lambda *_: None,
                                     time.monotonic, 0, preflight.wildfly_expected, once=True)


def duplicate_restart_targets(targets):
    seen = {}
    for index, (session, _user, _checks) in enumerate(targets):
        if session.is_ssh_config_session:
            key = ("alias", session.display_name.casefold())
        else:
            key = ("host", session.hostname.rstrip(".").casefold(), session.port or 22)
        previous = seen.get(key)
        if previous is not None:
            raise ValueError(f"Doppeltes Ziel: Eintrag {previous + 1} ({targets[previous][0].display_name}) "
                             f"und {index + 1} ({session.display_name}).")
        seen[key] = index


def restart_lock_directory():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))
    return base / "SSH-Manager" / "restart-locks"


def _lock_restart_identity(stack, directory, identity):
    key = sha256(("ssh-manager-restart-v1:" + identity.machine_id).encode("ascii")).hexdigest()
    handle = stack.enter_context((directory / (key + ".lock")).open("a+b"))
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


class MassRestartRun:
    """Check every target, acquire all target locks, then admit reboots."""

    def __init__(self, plan, targets, passwords, cancel, *, record_error=None,
                 check_only=False, approved=None):
        duplicate_restart_targets(targets)
        for password in passwords:
            validate_sudo_password(password)
        self.targets, self.plan, self.passwords, self.cancel = targets, plan, passwords, cancel
        self.record_error = record_error
        self.check_only, self.approved = check_only, approved
        if approved is not None and (len(approved) != len(targets) or any(
                not isinstance(result, RestartPreflight) or result.status != "online" or result.identity is None
                for result in approved)):
            raise ValueError("Für den aktuellen Plan fehlt die vollständige Vorprüfung.")
        self.limit, self.error_policy = execution_policy({**plan, "targets": targets})
        self.preflights, self.identity_checks, self.results = {}, {}, {}
        self.known_boot_ids = frozenset()
        self.events = queue.Queue()
        self.notices = {}
        self.restart_evidence = {}
        self.locks = ExitStack()
        self.locked_machines = set()
        self.reserve_lock = threading.Lock()
        self.phase = "preflight"
        self.identity_check_count = 0
        self.scheduler = RestartScheduler(range(len(targets)), self.limit, "continue", self._preflight,
                                          daemon=False, cancel=cancel)

    def _report(self, index, state, detail):
        # Each worker reports only for its own target. Full lines retain their event timestamp.
        if state in ("restarting", "request_confirmed", "boot_confirmed"):
            self.restart_evidence[index] = (
                self.restart_evidence.get(index, ("unknown", False))[0] if state == "boot_confirmed"
                else "confirmed" if state == "request_confirmed" else "unknown",
                state == "boot_confirmed",
            )
            state = "waiting_ssh" if state == "boot_confirmed" else "restarting"
        if self.notices.get(index) != (state, detail):
            self.notices[index] = (state, detail)
            self.events.put((datetime.now(), index, state, detail))

    def _unexpected(self, index, phase, error):
        frames = traceback.extract_tb(error.__traceback__)
        location = f" ({Path(frames[-1].filename).name}:{frames[-1].lineno})" if frames else ""
        detail = f"{phase}: {type(error).__name__}{location}"
        if self.record_error:
            self.record_error(error)
        return RestartResult("error", detail + ". Serverzustand vor einer Wiederholung prüfen.")

    def _preflight(self, index):
        approval = self.approved[index] if self.approved is not None else None

        def reserve(identity):
            if approval is not None and identity != approval.identity:
                return "Maschine, Boot-ID oder SSH-Ziel hat sich seit der Freigabe geändert. Plan erneut prüfen."
            return self._reserve(identity)

        try:
            binding = {"bind_endpoint": True} if self.check_only or approval is not None else {}
            result = check_restart_target(*self.targets[index], self.passwords[index], self.cancel,
                                          lambda state, detail: self._report(index, state, detail), reserve, **binding)
            if (approval is not None and isinstance(result, RestartPreflight) and result.status == "online"
                    and result.wildfly_expected != approval.wildfly_expected):
                result = RestartResult("error", "WildFly-Soll-Deployments haben sich geändert. Plan erneut prüfen.")
        except RestartCancelled:
            result = RestartResult("not_started", "Vorprüfung abgebrochen")
        except Exception as error:
            result = self._unexpected(index, "Vorprüfung", error)
        if result.status != "online":
            self.passwords[index] = ""
        return result

    def _reserve(self, identity):
        with self.reserve_lock:
            if identity.machine_id in self.locked_machines:
                return ""  # Shared machine IDs retain one lock for the whole plan.
            try:
                directory = restart_lock_directory()
                directory.mkdir(parents=True, exist_ok=True)
            except (OSError, RuntimeError):
                return "Lokaler Ordner für Neustart-Sperren nicht zugänglich."
            with ExitStack() as lock:
                try:
                    _lock_restart_identity(lock, directory, identity)
                except OSError:
                    return "Lokale Zielsperre nicht verfügbar. Überlappenden Lauf prüfen."
                self.locks.callback(lock.pop_all().close)
            self.locked_machines.add(identity.machine_id)
        return ""

    def _restart(self, index):
        def take_password():
            password, self.passwords[index] = self.passwords[index], ""
            return password

        try:
            preflight = self.preflights[index]
            original = preflight.identity
            if self.approved is None and index not in self.identity_checks and not preflight.wildfly_expected:
                original = RestartIdentity(original.machine_id, original.boot_id)
            wildfly = {"wildfly_expected": preflight.wildfly_expected} if preflight.wildfly_expected else {}
            result = run_prepared_restart(*self.targets[index], take_password, original,
                                          self.plan["reboot_timeout"], self.plan["service_timeout"], self.cancel,
                                          lambda state, detail: self._report(index, state, detail), self.known_boot_ids,
                                          **wildfly)
            if preflight.wildfly_before:
                result = replace(result, detail="\n".join([result.detail, *preflight.wildfly_before]))
            return result
        except Exception as error:
            request, boot = self.restart_evidence.get(index, ("not_started", False))
            return replace(self._unexpected(index, "Neustartüberwachung", error),
                           request_state=request, boot_confirmed=boot)

    def _recheck_identity(self, index):
        session, user, _checks = self.targets[index]
        self._report(index, "preflight", "Maschinen-ID mehrfach vorhanden; prüfe SSH-Zieladresse und Boot-ID erneut")
        try:
            kind, identity = read_restart_identity(session, user, self.cancel)
        except RestartCancelled:
            return RestartResult("not_started", "Identitätsprüfung abgebrochen")
        except Exception as error:
            return self._unexpected(index, "Identitätsprüfung", error)
        if kind != "identity":
            return RestartResult("error", f"SSH-Zielidentität konnte nicht erneut geprüft werden: {identity}")
        if identity != self.preflights[index].identity:
            return RestartResult("error", "SSH-Zieladresse, Maschinen-ID oder Boot-ID hat sich seit der Vorprüfung geändert.")
        self._report(index, "preflight", "Getrenntes SSH-Ziel und eigene Boot-ID bestätigt")
        return RestartResult("online", "Identität erneut bestätigt")

    def _finish_preflight(self):
        errors = {index: result for index, result in self.preflights.items() if result.status != "online"}
        checks = []
        if not self.cancel.is_set():
            machines, seen_boots = {}, {}
            for index, result in sorted(self.preflights.items()):
                if not isinstance(result, RestartPreflight) or result.identity is None:
                    continue
                identity = result.identity
                previous = seen_boots.get(identity.boot_id)
                if previous is not None:
                    message = f"Doppelte Zielidentität: gleiche Boot-ID bei Eintrag {previous + 1} und {index + 1}."
                    self._add_preflight_error(errors, (previous, index), message)
                seen_boots[identity.boot_id] = index
                machines.setdefault(identity.machine_id, []).append(index)
            for group in machines.values():
                if len(group) < 2:
                    continue
                identities = [self.preflights[index].identity for index in group]
                if len({identity.boot_id for identity in identities}) < len(group):
                    continue  # The duplicate boot already blocks the plan.
                addresses = set()
                for identity in identities:
                    if identity.endpoint:
                        address = ip_address(identity.endpoint.split(" ", 1)[0].split("%", 1)[0])
                        addresses.add(getattr(address, "ipv4_mapped", None) or address)
                if len(addresses) != len(group):
                    entries = ", ".join(str(index + 1) for index in group)
                    message = f"Maschinen-ID mehrfach vorhanden; getrennte SSH-Zieladressen fehlen bei Einträgen {entries}."
                    self._add_preflight_error(errors, group, message)
                else:
                    checks.extend(group)
        if checks and not errors and not self.cancel.is_set():
            self.phase = "identity"
            self.identity_check_count = len(checks)
            self.scheduler = RestartScheduler(sorted(checks), self.limit, "continue", self._recheck_identity,
                                              daemon=False, cancel=self.cancel)
            return
        self._finish_checks(errors)

    def _add_preflight_error(self, errors, indexes, message):
        for index in indexes:
            result = errors.get(index, self.preflights[index])
            errors[index] = replace(result, status="error", detail=message + "\n" + result.detail)

    def _finish_checks(self, errors):
        if self.check_only and not self.cancel.is_set():
            for index in range(len(self.targets)):
                self.results[index] = result = errors.get(index, self.preflights[index])
                self._report(index, result.status, result.detail)
            return
        if not errors and not self.cancel.is_set():
            self.phase = "restart"
            self.known_boot_ids = frozenset(result.identity.boot_id for result in self.preflights.values())
            for index in range(len(self.targets)):
                self._report(index, "pending", "Gesamtvorprüfung bestanden; wartet auf Neustart")
            self.scheduler = RestartScheduler(range(len(self.targets)), self.limit, self.error_policy,
                                              self._restart, daemon=False, cancel=self.cancel)
            return
        reason = "Vorprüfung abgebrochen" if self.cancel.is_set() else "Gesamtvorprüfung fehlgeschlagen; kein Neustart gestartet"
        for index in range(len(self.targets)):
            result = self.results[index] = errors.get(index, RestartResult("not_started", reason))
            self._report(index, result.status, result.detail)

    def tick(self):
        if self.done:
            return
        if self.cancel.is_set():
            self.scheduler.decide(False)
        self.scheduler.tick()
        completed = {"preflight": self.preflights, "identity": self.identity_checks, "restart": self.results}[self.phase]
        while True:
            try:
                index, result = self.scheduler.events.get_nowait()
            except queue.Empty:
                break
            completed[index] = result
            if self.phase == "restart" or result.status != "online":
                self.passwords[index] = ""
                self._report(index, result.status, result.detail)
        if self.phase == "preflight" and len(self.preflights) == len(self.targets):
            self._finish_preflight()
        elif self.phase == "identity" and len(self.identity_checks) == self.identity_check_count:
            self._finish_checks({index: result for index, result in self.identity_checks.items() if result.status != "online"})
        if self.done:
            self.passwords.clear()
            self.locks.close()

    @property
    def done(self):
        return len(self.results) == len(self.targets)

    def pause_failures(self):
        failures, _, _ = self.pause_snapshot()
        return failures

    def pause_snapshot(self):
        with self.scheduler.lock:
            if self.phase == "restart" and self.scheduler.paused and self.scheduler.pending and not self.scheduler.stopped:
                return list(self.scheduler.failures), self.scheduler.active, len(self.scheduler.pending)
        return [], 0, 0

    def decide(self, keep_going):
        self.scheduler.decide(keep_going)

    def continue_after_failures(self, failures):
        with self.scheduler.lock:
            if not self.cancel.is_set() and self.scheduler.paused and self.scheduler.failures == failures:
                self.scheduler.decide(True)
                return True
        return False
