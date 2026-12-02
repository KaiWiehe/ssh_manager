"""Restart-template execution; all Tk interactions stay in the event pump."""
from __future__ import annotations

import queue
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from tkinter import ttk

from .dialogs_restart import MassRestartProgressDialog
from .errors import record_failure
from .mass_restart import MassRestartRun, RestartCancelled, RestartPreflight, recheck_restart_status
from .restart_runtime import RestartResult
from .restart_templates import validate_template
from .ssh_failures import SSH_AUTHENTICATION_HELP
from .window_policy import owner_alive
from .workers import run_worker


def run_template(app, template, targets, password, *, approved=None, reopen_plan=None):
    template = validate_template(template, runnable=True)
    from .restart_passwords import passwords_for_run
    secrets = passwords_for_run(template, targets, password)
    passwords = [secrets[session.key] for session, _user, _checks in targets]
    secrets.clear()
    password = ""
    progress = MassRestartProgressDialog(app, template["name"], targets)
    cancel = progress.cancel_event
    try:
        run = MassRestartRun(template, targets, passwords, cancel, record_error=record_failure, approved=approved)
    except ValueError:
        passwords.clear()
        progress.destroy()
        raise

    def stop_on_destroy(event):
        if event.widget is progress:
            cancel.set()

    progress.bind("<Destroy>", stop_on_destroy, add="+")
    gate = ttk.Frame(progress, padding=(14, 4))
    gate.grid(row=3, column=0, sticky="ew")
    message = ttk.Label(gate, text="", wraplength=650, style="Warning.TLabel")
    message.pack(anchor="w")
    buttons = ttk.Frame(gate)
    buttons.pack(anchor="e", pady=4)
    shown_failures = []

    def resume():
        if run.continue_after_failures(shown_failures):
            gate.grid_remove()
        else:
            refresh_pause()

    def stop_pending():
        run.decide(False)
        gate.grid_remove()

    continue_button = ttk.Button(buttons, command=resume)
    continue_button.pack(side="left", padx=4)
    ttk.Button(buttons, text="Wartende Neustarts stoppen", command=stop_pending).pack(side="left")
    details_button = ttk.Button(buttons, text="Fehler ansehen",
                                command=lambda: progress.show_paused_failures(shown_failures))
    details_button.pack(side="left", padx=(8, 0))
    gate.grid_remove()

    def refresh_pause():
        nonlocal shown_failures
        failures, active, pending = run.pause_snapshot()
        if failures:
            complete = all(run.results.get(index) is result for index, result in failures)
            shown_failures = failures if complete else []
            message.configure(text=f"{len(failures)} Fehler · {active} in Überwachung · {pending} warten")
            continue_button.configure(text=f"{pending} wartende Server fortsetzen",
                                      state="normal" if complete else "disabled")
            details_button.configure(state="normal" if complete else "disabled")
            gate.grid()
        else:
            gate.grid_remove()

    def pump():
        visible = owner_alive(progress)
        if not visible:
            cancel.set()
        run.tick()
        while True:
            try:
                _timestamp, index, state, detail = run.events.get_nowait()
            except queue.Empty:
                break
            if visible:
                progress.update_host(targets[index][0].key, state, detail)
                if index in run.results:
                    progress.record_result(index, run.results[index])
                elif index in run.restart_evidence:
                    progress.show_live_evidence(index, *run.restart_evidence[index])
        if visible:
            progress.set_phase(run.phase)
            refresh_pause()
        if run.done:
            if visible:
                progress.finish()
                offer_status_recheck(progress, run)
                blocked_without_start = (all(result.request_state == "not_started" for result in run.results.values())
                                         and any(result.status == "error" for result in run.results.values()))
                if reopen_plan is not None and (run.phase != "restart" or blocked_without_start):
                    progress.offer_plan_recheck(reopen_plan)
                failed = [targets[index] for index, result in {**run.preflights, **run.results}.items()
                          if result.status == "error" and SSH_AUTHENTICATION_HELP in result.detail]
                if failed:
                    from .dialogs_restart_access import deploy_restart_keys
                    progress.offer_ssh_key_install(lambda: deploy_restart_keys(app, progress, failed))
        elif owner_alive(app):
            app.after(80, pump)
    pump()
    return progress


def offer_status_recheck(progress, run):
    pending = tuple(index for index, result in run.results.items()
                    if result.request_state != "not_started" and result.status != "online"
                    and isinstance(run.preflights.get(index), RestartPreflight)
                    and run.preflights[index].identity is not None)
    if not pending:
        return
    cancel = Event()
    progress.bind("<Destroy>", lambda event: cancel.set() if event.widget is progress else None, add="+")

    def check(index):
        try:
            return index, recheck_restart_status(*run.targets[index], run.preflights[index],
                                                run.known_boot_ids, cancel)
        except RestartCancelled:
            return index, RestartResult("stopped", "Lesende Nachprüfung abgebrochen.")
        except (OSError, ValueError) as error:
            record_failure(error)
            return index, RestartResult("error", "Nachprüfung fehlgeschlagen. SSH-Zugang und Ziel prüfen.")

    def read_status():
        with ThreadPoolExecutor(max_workers=min(run.limit, len(pending))) as pool:
            return dict(pool.map(check, pending))

    def completed(results):
        progress.show_rechecks(results)
        progress.recheck_status("Lesende Nachprüfung abgeschlossen.")
        progress.enable_recheck(start)

    def failed(_error):
        progress.recheck_status("Nachprüfung konnte nicht abgeschlossen werden.")
        progress.enable_recheck(start)

    def start():
        progress.disable_recheck()
        progress.recheck_status("SSH, Boot-ID und konfigurierte Sollzustände werden lesend geprüft …")
        run_worker(progress, read_status, completed, failed)

    progress.enable_recheck(start)


def open_restart_templates(app, sessions=None):
    from .dialogs_restart_templates import RestartTemplatesDialog
    window = RestartTemplatesDialog(app, sessions or [])
    return window


def open_service_status_templates(app, sessions=None):
    from .dialogs_restart_templates import RestartTemplatesDialog
    return RestartTemplatesDialog(app, sessions or [], status_only=True)
