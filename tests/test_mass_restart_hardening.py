from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Timer
import time

import pytest

from ssh_manager_app import mass_restart as mass
from ssh_manager_app.models import Session
from ssh_manager_app.restart_runtime import RestartResult, _ssh_args


def session(key="one", host="one.example.invalid", user="ops"):
    return Session(key, key, [], host, username=user, source="app")


def drive(run):
    deadline = time.monotonic() + 5
    while not run.done and time.monotonic() < deadline:
        run.tick()
        time.sleep(.005)
    assert run.done
    return run.results


def test_strict_flags_are_scoped_to_mass_restart():
    arguments = _ssh_args(session(), "ops", strict=True)
    for option in ("StrictHostKeyChecking=yes", "ForwardAgent=no", "ClearAllForwardings=yes",
                   "ControlMaster=no", "ControlPath=none", "RequestTTY=no"):
        assert arguments[arguments.index(option) - 1] == "-o"
        assert option not in _ssh_args(session(), "ops")


def test_missing_identity_ignores_uuid_banner_and_never_calls_sudo(monkeypatch):
    commands = []

    def respond(_session, _user, command, _cancel, **options):
        assert not options.get("password")
        commands.append(command)
        return subprocess.CompletedProcess([], 1, "dd0d81a2-cba6-45fa-9ad4-0c4d51cee549\n", "")

    monkeypatch.setattr(mass, "mass_ssh", respond)
    result = mass.check_restart_target(session(), "ops", [], "synthetic", Event(), lambda *_: None)
    assert result.status == "error" and "Boot-ID" in result.detail
    assert commands == [mass.IDENTITY_COMMAND]


def test_all_zero_boot_id_is_not_valid(monkeypatch):
    line = f"{mass.IDENTITY_MARKER}:{'1' * 32}:{mass.EMPTY_BOOT_ID}\n"
    monkeypatch.setattr(mass, "mass_ssh", lambda *_args, **_opts: subprocess.CompletedProcess([], 0, line, ""))
    assert mass.read_restart_identity(session(), "ops", Event())[0] == "missing"


def test_untrusted_host_prevents_password_transmission(monkeypatch):
    calls = []

    def respond(_session, _user, command, _cancel, **options):
        calls.append((command, options.get("password")))
        return subprocess.CompletedProcess([], 255, "", "Host key verification failed.")

    monkeypatch.setattr(mass, "mass_ssh", respond)
    result = mass.check_restart_target(session(), "ops", [], "synthetic", Event(), lambda *_: None)
    assert "Hostschlüssel" in result.detail
    assert calls == [(mass.IDENTITY_COMMAND, None)]


def test_sudo_preflight_and_reboot_guard_use_same_command(monkeypatch):
    original = mass.RestartIdentity("a" * 32, "11111111-1111-1111-1111-111111111111")
    monkeypatch.setattr(mass, "read_restart_identity", lambda *_: ("identity", original))
    observed = []

    def respond(_session, _user, command, _cancel, **options):
        observed.append((command, options["password"]))
        output = options["ready"] + "\n" + command.rsplit(" ", 1)[-1] + "\n" if len(observed) == 1 else ""
        return subprocess.CompletedProcess([], 0 if len(observed) == 1 else mass.IDENTITY_CHANGED, output, "")

    monkeypatch.setattr(mass, "mass_ssh", respond)
    cancel = Event()
    target = session()
    preflight = mass.check_restart_target(target, "ops", [], "secret", cancel, lambda *_: None)
    assert preflight.identity == original
    result = mass.run_prepared_restart(target, "ops", [], lambda: "secret", original, 10, 10,
                                       cancel, lambda *_: None)
    assert result.status == "error" and "Kein Neustart ausgelöst" in result.detail
    assert "sudo -S -p '' -l -- reboot && printf" in observed[0][0]
    assert "sudo -S -p '' -- reboot && printf" in observed[1][0]
    assert all(original.boot_id in command and original.machine_id in command for command, _password in observed)
    assert all(password == "secret" and "secret" not in command for command, password in observed)


@pytest.mark.parametrize("password", ["", "synthetic"])
def test_sudo_list_requires_proof_of_execution_even_when_ssh_exits_zero(monkeypatch, password):
    identity = mass.RestartIdentity("a", "boot")
    monkeypatch.setattr(mass, "read_restart_identity", lambda *_: ("identity", identity))

    def ssh(_session, _user, _command, _cancel, **options):
        return subprocess.CompletedProcess([], 0, options["ready"] + "\n", "")

    monkeypatch.setattr(mass, "mass_ssh", ssh)
    result = mass.check_restart_target(session(), "ops", [], password, Event(), lambda *_: None)
    assert result.status == "error" and "sudo-Berechtigung" in result.detail


def test_effective_machine_id_blocks_direct_and_alias_duplicates(monkeypatch):
    direct = session()
    alias = Session("alias", "alias", [], "other.example.invalid", source="ssh_alias")
    identity = mass.RestartIdentity("a", "original")
    monkeypatch.setattr(mass, "check_restart_target", lambda *_: mass.RestartPreflight("online", "OK", identity=identity))
    monkeypatch.setattr(mass, "run_prepared_restart", lambda *_: pytest.fail("Duplicate reached reboot phase"))
    plan = {"mode": "parallel", "max_parallel": 2, "on_error": "continue"}
    run = mass.MassRestartRun(plan, [(direct, "ops", []), (alias, "admin", [])], ["", ""], Event())
    results = drive(run)
    assert all("Doppelte Zielidentität" in result.detail for result in results.values())


def test_duplicate_diagnostic_preserves_other_preflight_errors(monkeypatch):
    identity = mass.RestartIdentity("a", "original")

    def check(target, *_):
        if target.key == "other":
            return RestartResult("error", "anderer Fehler")
        return mass.RestartPreflight("error" if target.key == "two" else "online",
                                     "fehlender Dienst", identity=identity)

    monkeypatch.setattr(mass, "check_restart_target", check)
    goals = [(session(key, f"{key}.example.invalid"), "ops", []) for key in ("one", "two", "other")]
    run = mass.MassRestartRun({"mode": "serial", "on_error": "continue"}, goals, ["a", "b", "c"], Event())
    results = drive(run)
    assert "Doppelte Zielidentität" in results[0].detail and "Doppelte Zielidentität" in results[1].detail
    assert "fehlender Dienst" in results[1].detail and results[2].detail == "anderer Fehler"
    assert not run.passwords


def test_boot_duplicate_blocks_even_with_different_machine_ids(monkeypatch):
    identities = {"one": mass.RestartIdentity("a", "x", "192.0.2.11 22"),
                  "two": mass.RestartIdentity("b", "y", "192.0.2.12 22"),
                  "three": mass.RestartIdentity("a", "y", "192.0.2.13 22")}
    monkeypatch.setattr(mass, "check_restart_target", lambda target, *_:
        mass.RestartPreflight("online", "passed", identity=identities[target.key]))
    goals = [(session(key, f"{key}.example.invalid"), "ops", []) for key in identities]
    run = mass.MassRestartRun({"mode": "serial", "on_error": "continue"}, goals, [""] * 3, Event())
    results = drive(run)
    assert results[0].status == "not_started"
    assert "Eintrag 2 und 3" in results[1].detail
    assert "gleiche Boot-ID" in results[2].detail and "Eintrag 2 und 3" in results[2].detail


@pytest.mark.parametrize("change_during_recheck", [False, True])
def test_cloned_machine_ids_require_stable_distinct_endpoints_and_boots(monkeypatch, change_during_recheck):
    shared = {f"node-{i}": mass.RestartIdentity("cloned", f"boot-{i}", f"192.0.2.{i} 22") for i in range(3, 6)}
    distinct = {f"node-{i}": mass.RestartIdentity(f"machine-{i}", f"boot-{i}", f"192.0.2.{i} 22") for i in (1, 2)}
    identities = {**distinct, **shared}
    goals = [(session(key, f"{key}.example.invalid"), "ops", []) for key in identities]
    checks, starts = [], []

    def recheck(target, *_):
        checks.append(target.key)
        if change_during_recheck and target.key == "node-3":
            return "identity", shared["node-4"]
        return "identity", shared[target.key]

    def restart(target, _user, _checks, _password, identity, *_):
        assert set(checks) == set(shared)
        assert identity.endpoint == (shared[target.key].endpoint if target.key in shared else "")
        starts.append(target.key)
        return RestartResult("online", "done")

    monkeypatch.setattr(mass, "check_restart_target", lambda target, *_:
        mass.RestartPreflight("online", "passed", identity=identities[target.key]))
    monkeypatch.setattr(mass, "read_restart_identity", recheck)
    monkeypatch.setattr(mass, "run_prepared_restart", restart)
    plan = {"mode": "all_parallel", "reboot_timeout": 10, "service_timeout": 10}
    run = mass.MassRestartRun(plan, goals, [""] * 5, Event())
    results = drive(run)
    if change_during_recheck:
        assert not starts
        assert "seit der Vorprüfung geändert" in results[2].detail
    else:
        assert set(starts) == set(identities)
        assert {result.status for result in results.values()} == {"online"}


def test_shared_machine_id_with_same_server_address_cannot_start(monkeypatch):
    identities = {"one": mass.RestartIdentity("a", "x", "192.0.2.40 22"),
                  "two": mass.RestartIdentity("a", "y", "::ffff:192.0.2.40 2222")}
    monkeypatch.setattr(mass, "check_restart_target", lambda target, *_:
        mass.RestartPreflight("online", "passed", identity=identities[target.key]))
    goals = [(session(key, f"{key}.example.invalid"), "ops", []) for key in identities]
    run = mass.MassRestartRun({"mode": "serial", "on_error": "continue"}, goals, ["", ""], Event())
    assert all("getrennte SSH-Zieladressen fehlen" in result.detail for result in drive(run).values())


def test_shared_machine_id_does_not_confirm_boot_from_different_endpoint(monkeypatch):
    original = mass.RestartIdentity("a", "old", "192.0.2.21 22")
    different_target = mass.RestartIdentity("a", "new", "192.0.2.22 22")
    monkeypatch.setattr(mass, "read_restart_identity", lambda *_args, **_opts: ("identity", different_target))
    value, failure = mass.wait_for_new_boot(session(), "ops", original, 10, Event(), lambda *_: None, lambda: 0, 0)
    assert value is None and "SSH-Zieladresse oder Port" in failure.detail


def test_shared_machine_and_endpoint_cannot_confirm_other_targets_existing_boot(monkeypatch):
    original = mass.RestartIdentity("a", "old", "192.0.2.21 22")
    foreign = mass.RestartIdentity("a", "sibling", original.endpoint)
    monkeypatch.setattr(mass, "read_restart_identity", lambda *_args, **_opts: ("identity", foreign))
    value, failure = mass.wait_for_new_boot(session(), "ops", original, 10, Event(), lambda *_: None, lambda: 0, 0,
                                            {"old", "sibling"})
    assert value is None and "anderen Plan-Ziels" in failure.detail


def test_preflight_lock_blocks_overlap_even_before_units_and_sudo(tmp_path, monkeypatch):
    identity = mass.RestartIdentity("a", "new-boot")
    monkeypatch.setattr(mass, "restart_lock_directory", lambda: tmp_path)
    monkeypatch.setattr(mass, "read_restart_identity", lambda *_: ("identity", identity))
    monkeypatch.setattr(mass, "mass_ssh", lambda *_args, **_opts: pytest.fail("Conflicting target reached sudo"))
    run = mass.MassRestartRun({"mode": "serial", "on_error": "continue"},
                              [(session(), "ops", [])], ["secret"], Event())
    with ExitStack() as first:
        mass._lock_restart_identity(first, tmp_path, identity)
        assert "Zielsperre" in drive(run)[0].detail
    assert not run.passwords


def test_local_duplicate_is_rejected_regardless_of_username():
    goals = [(session(), "ops", []), (session("two", "ONE.EXAMPLE.INVALID."), "other", [])]
    with pytest.raises(ValueError, match="Eintrag 1 .*und 2"):
        mass.duplicate_restart_targets(goals)


@pytest.mark.parametrize("changed", ["machine_id", "boot_id", "endpoint"])
def test_confirmed_plan_blocks_every_reboot_on_identity_change(monkeypatch, tmp_path, changed):
    from dataclasses import replace

    targets = [(session("one"), "ops", []), (session("two", "two.example.invalid"), "ops", [])]
    identities = {
        "one": mass.RestartIdentity("a", "boot-one", "192.0.2.1 22"),
        "two": mass.RestartIdentity("b", "boot-two", "192.0.2.2 22"),
    }
    monkeypatch.setattr(mass, "read_restart_identity", lambda target, *_: ("identity", identities[target.key]))
    monkeypatch.setattr(mass, "restart_lock_directory", lambda: tmp_path)
    sudo_calls = []

    def sudo(target, *_args, permission_check, **_kwargs):
        assert permission_check
        sudo_calls.append(target.key)
        return subprocess.CompletedProcess([], 0, "", ""), True

    monkeypatch.setattr(mass, "_call_restart_sudo", sudo)
    monkeypatch.setattr(mass, "run_prepared_restart", lambda *_args, **_kwargs: pytest.fail("Confirmed target changed"))
    plan = {"mode": "all_parallel"}
    preview = mass.MassRestartRun(plan, targets, ["", ""], Event(), check_only=True)
    outcomes = drive(preview)
    assert all(result.status == "online" for result in outcomes.values())
    assert sorted(sudo_calls) == ["one", "two"]
    approval = tuple(outcomes[index] for index in range(len(targets)))
    identities["two"] = replace(identities["two"], **{
        changed: {"machine_id": "c", "boot_id": "boot-new", "endpoint": "192.0.2.3 22"}[changed]
    })
    sudo_calls.clear()
    run = mass.MassRestartRun(plan, targets, ["", ""], Event(), approved=approval)
    results = drive(run)
    assert results[0].status == "not_started"
    assert "seit der Freigabe geändert" in results[1].detail
    assert sudo_calls == ["one"]


@pytest.mark.parametrize(("probe", "evidence"), [
    (("state", "inactive"), "mismatch"),
    (("connection", "Zeitüberschreitung der SSH-Abfrage"), "open"),
])
def test_recheck_reads_boot_and_services_without_sudo(monkeypatch, probe, evidence):
    from ssh_manager_app.restart_runtime import service_check

    original = mass.RestartIdentity("host", "old", "192.0.2.1 22")
    current = mass.RestartIdentity("host", "new", original.endpoint)
    checked = []
    monkeypatch.setattr(mass, "read_restart_identity", lambda *_: ("identity", current))
    monkeypatch.setattr(mass, "_call_restart_sudo", lambda *_args, **_kwargs: pytest.fail("Read-only recheck used sudo"))

    def probe_unit(_session, _user, unit, identity, *_args, **_kwargs):
        checked.append((unit, identity))
        return probe

    monkeypatch.setattr(mass, "_probe_restart_unit", probe_unit)
    preview = mass.RestartPreflight("online", "", identity=original)
    result = mass.recheck_restart_status(session(), "ops", [service_check("app")], preview, {"old"}, Event())
    assert result.boot_confirmed and result.services == evidence and result.status == "error"
    assert checked == [("app.service", current)]
    checked.clear()
    blocked = mass.recheck_restart_status(session(), "ops", [service_check("app")], preview, {"old", "new"}, Event())
    assert not blocked.boot_confirmed and not checked


def test_new_service_error_invalidates_previous_wildfly_success(monkeypatch):
    states = iter([("state", "active"), ("state", "inactive"), ("error", "SSH-Fehler")])
    monkeypatch.setattr(mass, "_probe_restart_unit", lambda *_args, **_kwargs: next(states))
    monkeypatch.setattr(mass, "probe_wildfly_deployments", lambda *_args, **_kwargs: ("snapshot", object()))
    monkeypatch.setattr(mass, "wildfly_deployment_result", lambda *_: (True, False, "1 von 1 OK"))
    checks = [
        {"unit": "wildfly.service", "expected": "active", "wildfly": {}},
        {"unit": "app.service", "expected": "active"},
    ]
    result = mass.wait_for_restart_services(session(), "ops", checks, None, 5, Event(), lambda *_: None,
                                            time.monotonic, 0, {"wildfly.service": {"app.war"}})
    assert result.boot_confirmed and result.status == "error"
    assert result.deployments == "open" and "Dienstabfrage fehlgeschlagen" in result.detail


def test_unexpected_postboot_error_preserves_confirmed_evidence(monkeypatch):
    def fail_after_boot(_session, _user, _checks, _password, _identity, _reboot_timeout, _service_timeout,
                        _cancel, report, _known_boot_ids):
        report("request_confirmed", "sent")
        report("boot_confirmed", "new boot")
        raise ValueError("synthetic unexpected service error")

    monkeypatch.setattr(mass, "run_prepared_restart", fail_after_boot)
    plan = {"mode": "all_parallel", "reboot_timeout": 10, "service_timeout": 10}
    run = mass.MassRestartRun(plan, [(session(), "ops", [])], [""], Event())
    run.preflights[0] = mass.RestartPreflight("online", "", identity=mass.RestartIdentity("host", "old"))
    result = run._restart(0)
    assert result.status == "error" and result.request_state == "confirmed" and result.boot_confirmed


def test_continue_only_acknowledges_visible_failures():
    from ssh_manager_app.restart_runtime import RestartScheduler

    run = mass.MassRestartRun({"mode": "serial", "on_error": "pause"},
                              [(session(), "ops", [])], [""], Event())
    run.phase = "restart"
    run.scheduler = RestartScheduler([2], 2, "pause", lambda _: None)
    run.scheduler.active = 2
    run.scheduler._complete(0, RestartResult("error", "first"))
    first, active, pending = run.pause_snapshot()
    assert (len(first), active, pending) == (1, 1, 1)
    run.scheduler._complete(1, RestartResult("error", "second"))
    assert not run.continue_after_failures(first)
    assert len(run.pause_failures()) == 2
    assert run.continue_after_failures(run.pause_failures())


def test_target_lock_blocks_a_second_process_and_releases_after_close(tmp_path):
    code = """from contextlib import ExitStack
from pathlib import Path
import sys
from ssh_manager_app.mass_restart import _lock_restart_identity, RestartIdentity

with ExitStack() as stack:
    try:
        _lock_restart_identity(stack, Path(sys.argv[1]), RestartIdentity('system', 'boot'))
    except OSError:
        sys.exit(3)
"""
    args = [sys.executable, "-c", code, str(tmp_path)]
    with ExitStack() as stack:
        mass._lock_restart_identity(stack, tmp_path, mass.RestartIdentity("system", "different-boot"))
        assert subprocess.run(args, cwd=Path(__file__).resolve().parents[1], timeout=10).returncode == 3
    assert subprocess.run(args, cwd=Path(__file__).resolve().parents[1], timeout=10).returncode == 0


@pytest.mark.parametrize("initial_input", [None, ("initial-marker", "x" * (1024 * 1024))])
def test_cancel_reaps_owned_local_ssh_process(monkeypatch, initial_input):
    popen = subprocess.Popen
    processes = []
    timer = None
    cancel = Event()

    def launch(*args, **kwargs):
        nonlocal timer
        process = popen(*args, **kwargs)
        processes.append(process)
        timer = Timer(.1, cancel.set)
        timer.start()
        return process

    child = "import time; print('initial-marker', flush=True); time.sleep(10)"
    monkeypatch.setattr(mass, "_ssh_args", lambda *args, **kwargs: [sys.executable, "-c", child])
    monkeypatch.setattr(mass.subprocess, "Popen", launch)
    with pytest.raises(mass.RestartCancelled):
        mass.mass_ssh(session(), "ops", "unused", cancel, timeout=5, initial_input=initial_input,
                      password="*" * 4096, ready="expected-marker")
    timer.join(timeout=1)
    assert len(processes) == 1 and processes[0].poll() is not None


@pytest.mark.parametrize("initial_input", [None, ("initial-marker", "x" * 16000)])
def test_ssh_sends_password_only_after_readiness_marker(tmp_path, monkeypatch, initial_input):
    observed = tmp_path / "stdin.txt"
    child = "import sys,pathlib; "
    if initial_input:
        # An early password becomes part of the program input and fails this assertion.
        child += "print('initial-marker',flush=True); assert sys.stdin.readline() == 'x' * 16000 + '\\n'; "
    child += "print(sys.argv[2],flush=True); pathlib.Path(sys.argv[1]).write_text(sys.stdin.readline(),encoding='utf-8')"
    cancel = Event()
    monkeypatch.setattr(mass, "_ssh_args", lambda *_args, **_opts: [sys.executable, "-u", "-c", child, str(observed), "wrong"])
    with pytest.raises(subprocess.TimeoutExpired):
        mass.mass_ssh(session(), "ops", "unused", cancel, timeout=.5, initial_input=initial_input,
                      password="secret", ready="correct")
    assert not observed.exists()
    monkeypatch.setattr(mass, "_ssh_args", lambda *_args, **_opts: [sys.executable, "-u", "-c", child, str(observed), "correct"])
    result = mass.mass_ssh(session(), "ops", "unused", cancel, timeout=5, initial_input=initial_input,
                           password="secret", ready="correct")
    assert result.returncode == 0 and observed.read_text(encoding="utf-8") == "secret\n"


@pytest.mark.skipif(os.name != "nt", reason="Windows process-tree regression")
def test_cancel_terminates_windows_proxy_child(tmp_path, monkeypatch):
    import ctypes
    from ctypes import wintypes

    pid_file = tmp_path / "pid.txt"
    child = ("import pathlib,subprocess,sys,time; "
             "proxy=subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)']); "
             "pathlib.Path(sys.argv[1]).write_text(str(proxy.pid)); time.sleep(20)")
    monkeypatch.setattr(mass, "_ssh_args", lambda *_args, **_opts: [sys.executable, "-c", child, str(pid_file)])
    cancel = Event()

    def stop_after_spawn():
        deadline = time.monotonic() + 4
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        cancel.set()

    timer = Timer(.05, stop_after_spawn)
    timer.start()
    try:
        with pytest.raises(mass.RestartCancelled):
            mass.mass_ssh(session(), "ops", "unused", cancel, timeout=6)
    finally:
        timer.join(timeout=5)
    pid = int(pid_file.read_text())
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    process = kernel.OpenProcess(0x00100001, False, pid)  # SYNCHRONIZE | PROCESS_TERMINATE
    if process:
        try:
            assert kernel.WaitForSingleObject(process, 2000) == 0
        finally:
            kernel.TerminateProcess(process, 1)  # Clean up the synthetic process if the check fails.
            kernel.CloseHandle(process)


@pytest.mark.parametrize("returncode", [1, 126, -15])
@pytest.mark.parametrize("new_boot", [True, False])
def test_ambiguous_reboot_status_confirms_by_boot_id_without_resending(monkeypatch, returncode, new_boot):
    original = mass.RestartIdentity("a", "old", "192.0.2.21 22")
    current = mass.RestartIdentity("a", "new" if new_boot else "old", original.endpoint)
    tasks, events, probes = [], [], []
    ticks = iter(range(50))

    def reboot(_target, _user, _password, identity, *_args, **_kwargs):
        tasks.append(identity)
        return subprocess.CompletedProcess([], returncode, "", "sensitive raw output"), False

    def read(_target, _user, _cancel, **_kwargs):
        probes.append(current)
        return "identity", current

    monkeypatch.setattr(mass, "_call_restart_sudo", reboot)
    monkeypatch.setattr(mass, "read_restart_identity", read)
    result = mass.run_prepared_restart(session(), "ops", [], lambda: "secret", original, 9, 10, Event(),
                                       lambda *event: events.append(event), monotonic=lambda: next(ticks), poll_interval=0)
    assert tasks == [original]
    assert len(probes) >= 2
    assert ("waiting_ssh", f"Neustartanforderung unklar (SSH-Rückgabecode {returncode}); prüfe die Boot-ID") in events
    assert result.boot_confirmed == new_boot
    assert result.request_state == "unknown"
    assert result.status == ("online" if new_boot else "timeout")
    if not new_boot:
        assert f"SSH-Rückgabecode {returncode}" in result.detail
    assert "sensitive raw output" not in repr((events, result))
