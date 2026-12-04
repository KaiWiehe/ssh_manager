"""Editable restart tables, saved templates and read-only per-host service browsing."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import replace
from functools import partial
from pathlib import Path
from queue import Empty
from threading import Event
import tkinter as tk
from .window_policy import AppWindow, owner_alive, single_pending, wait_for_window
from tkinter import ttk
from .window_policy import messagebox
import uuid

from .restart_templates import (all_connections, folder_paths, new_template, resolve_targets, service_check,
                                target_fingerprint, validate_library, validate_template)
from .restart_runtime import MODE_LABELS
from .ui_chrome import post_menu
from .ui_components import fit_window_to_parent, install_context_help
from .workers import run_worker
from .restart_passwords import seal, unseal, passwords_for_run
from .restart_template_library_ui import TemplateLibraryTree, TemplateOrganizationDialog
from .dialogs_restart_access import RestartAccessTable, deploy_restart_keys
from .session_catalog import sort_connections
from .tree import SessionTree
from .wildfly_deployments import wildfly_plan_text


def modal(window, parent, title, width=820, height=520, *, blocking=True):
    """Legacy layout helper; every window is now independently usable."""
    window.title(title)
    fit_window_to_parent(window, parent, width, height)


class SaveTemplateChoice(AppWindow):
    def __init__(self, parent, name):
        super().__init__(parent)
        self.result = None
        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Wie möchtest du die geänderte Vorlage speichern?").pack(anchor="w")
        self.name = tk.StringVar(value=name + " – Kopie")
        ttk.Label(body, text="Name für eine neue Vorlage:").pack(anchor="w", pady=(14, 4))
        ttk.Entry(body, textvariable=self.name).pack(fill="x")
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=14)
        for label, choice in (("Als neue Vorlage speichern", "new"), ("Bestehende überschreiben", "overwrite"), ("Abbrechen", "cancel")):
            ttk.Button(buttons, text=label, command=lambda c=choice: self.choose(c)).pack(side="left", padx=(0, 6))
        modal(self, parent, "Vorlage speichern", 690, 220)

    def choose(self, choice):
        self.result = (choice, self.name.get().strip()) if choice != "cancel" else None
        self.destroy()


class ConnectionPicker(AppWindow):
    _blocks_app_shortcuts = True

    def __init__(self, parent, app, excluded_keys):
        super().__init__(parent)
        self.result = None
        sessions = all_connections(app)
        counts = Counter(session.key for session in sessions)
        ambiguous = sum(count > 1 for key, count in counts.items() if key not in excluded_keys)
        self.available = deepcopy(sort_connections(
            session for session in sessions if session.key not in excluded_keys and counts[session.key] == 1
        ))
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Name, Hostname oder Ordner suchen").pack(anchor="w")
        self.query = tk.StringVar(self)
        entry = ttk.Entry(frame, textvariable=self.query)
        entry.pack(fill="x", pady=(4, 0))
        images = (getattr(app, "_img_unchecked", None), getattr(app, "_img_checked", None))
        if None in images:
            from .core import _create_checkbox_images
            images = _create_checkbox_images(self)
        notes = getattr(app, "_notes", {})
        self.tree = SessionTree(
            frame, self.available, *images, self.selection_changed,
            initial_open_folders=app._tree.get_open_folders(),
            initial_session_colors=app._tree.get_session_colors(),
            notes_getter=lambda key: notes.get(key, ""),
            toolbar_settings=app.settings.toolbar, selection_only=True,
        )
        self.tree.pack(fill="both", expand=True, pady=10)
        if ambiguous:
            ttk.Label(frame, text=f"Mehrdeutige Verbindungsreferenzen ausgeblendet: {ambiguous}",
                      style="Muted.TLabel").pack(anchor="w", pady=(0, 8))
        bar = ttk.Frame(frame)
        bar.pack(fill="x")
        ttk.Button(bar, text="Alle Ordner aufklappen", command=self.tree.expand_all).pack(side="left")
        self.accept_button = ttk.Button(bar, text="Server übernehmen", command=self.accept, state="disabled")
        self.accept_button.pack(side="right")
        ttk.Button(bar, text="Abbrechen", command=self.destroy).pack(side="right", padx=8)
        self.query.trace_add("write", lambda *_: self.tree.filter(self.query.get()))
        self.bind("<Escape>", lambda _: self.destroy())
        self.bind("<Control-f>", lambda _: entry.focus_set())
        modal(self, parent, "Server hinzufügen", 950, 620)
        entry.focus_set()

    def selection_changed(self, count):
        hidden = len(self.tree.hidden_selected_keys())
        suffix = f", {hidden} verborgen" if hidden else ""
        self.accept_button.configure(text=f"Server übernehmen ({count}{suffix})" if count else "Server übernehmen",
                                     state="normal" if count else "disabled")

    def accept(self):
        selected = {session.key for session in self.tree.get_selected_sessions()}
        if selected:
            self.result = [session for session in self.available if session.key in selected]
            self.destroy()


class ServicePicker(AppWindow):
    def __init__(self, parent, session, user, on_accept):
        super().__init__(parent)
        self.on_accept = on_accept
        self.entries, self.visible, self.chosen = [], [], set()
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"Dienste auf {session.display_name} · Benutzer: {user}", wraplength=650).pack(anchor="w")
        self.status = tk.StringVar(value="Lesende SSH-Abfrage läuft …")
        ttk.Label(frame, textvariable=self.status, wraplength=650).pack(anchor="w", pady=8)
        self.query = tk.StringVar()
        ttk.Entry(frame, textvariable=self.query).pack(fill="x")
        self.list = tk.Listbox(frame, selectmode="extended", exportselection=False, height=14)
        self.list.pack(fill="both", expand=True, pady=8)
        self.query.trace_add("write", lambda *_: self.filter())
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        ttk.Label(buttons, text="Strg/Umschalt für Mehrfachauswahl").pack(side="left")
        self.accept_button = ttk.Button(buttons, text="Auswahl übernehmen", command=self.accept, state="disabled")
        self.accept_button.pack(side="right")
        ttk.Button(buttons, text="Abbrechen", command=self.destroy).pack(side="right", padx=6)
        modal(self, parent, "Services durchsuchen", 740, 520)
        session = replace(session, ssh_user_override=user if session.is_ssh_config_session else "")
        from .remote_browser import list_services
        run_worker(self, lambda: list_services(session, user), self.loaded,
                   self.load_failed)

    def load_failed(self, error):
        from .ssh_failures import SshQueryError
        detail = str(error) if isinstance(error, SshQueryError) else "Dienste konnten nicht gelesen werden. SSH-Benutzer, Zugang und systemd prüfen."
        self.status.set(detail)
        messagebox.showerror("Dienste nicht gelesen", detail, parent=self)

    def loaded(self, entries):
        self.entries = [name for _, name in entries]
        self.status.set(f"{len(entries)} Dienste gefunden. Die Abfrage ändert keine Dienste.")
        self.accept_button.configure(state="normal")
        self.filter()

    def filter(self):
        for i in self.list.curselection():
            self.chosen.add(self.visible[i])
        for i, name in enumerate(self.visible):
            if i not in self.list.curselection():
                self.chosen.discard(name)
        self.visible = [name for name in self.entries if self.query.get().casefold() in name.casefold()]
        self.list.delete(0, "end")
        for i, name in enumerate(self.visible):
            self.list.insert("end", name)
            if name in self.chosen:
                self.list.selection_set(i)

    def accept(self):
        self.filter()
        self.on_accept(sorted(self.chosen, key=str.casefold))
        self.destroy()


class ServiceChecks(ttk.Frame):
    """Keep inactive editors compact and only construct service widgets on demand."""

    def __init__(self, parent, checks, on_browse, on_resize=None, *, on_wildfly):
        super().__init__(parent)
        self.fields = []
        self.wildfly = {}
        self._pending_checks = deepcopy(checks)
        self.expanded = False
        self.on_browse = on_browse
        self.on_wildfly = on_wildfly
        self.on_resize = on_resize
        self.columnconfigure(0, weight=1)
        self.summary = ttk.Button(self, width=39, command=self.toggle_editor)
        self.summary.grid(row=0, column=0, sticky="w")
        self.controls = ttk.Frame(self)
        self.controls.columnconfigure(0, weight=1)
        self.addrow = ttk.Button(self.controls, text="Weitere Dienste auswählen…", command=on_browse)
        self.addrow.grid(row=0, column=0, sticky="ew", pady=3)
        self._update_summary()

    def _update_summary(self):
        count = len(self._pending_checks) if self._pending_checks is not None else len(self.fields)
        if self.expanded:
            label = "Dienste einklappen"
        elif not count:
            label = "Dienste auswählen…"
        else:
            first = (self._pending_checks or self.values())[0]
            unit = first["unit"] if len(first["unit"]) <= 28 else first["unit"][:27] + "…"
            label = unit + (" · aktiv" if first["expected"] == "active" else " · inaktiv")
            if count > 1:
                label += f" +{count - 1}"
        self.summary.configure(text=label)

    def toggle_editor(self):
        if not self.expanded and not (self._pending_checks or self.fields):
            self.on_browse()
            return
        self._show_editor(not self.expanded)

    def _show_editor(self, expanded):
        if expanded == self.expanded:
            return
        if expanded and self._pending_checks is not None:
            pending, self._pending_checks = self._pending_checks, None
            for check in pending:
                self._add(check["unit"], check["expected"], check.get("wildfly"))
        self.expanded = expanded
        if expanded:
            self.controls.grid(row=1, column=0, sticky="ew")
        else:
            self.controls.grid_remove()
        self._update_summary()
        if self.on_resize:
            self.on_resize()

    def add(self, name, expected="active", wildfly=None):
        self._show_editor(True)
        self._add(name, expected, wildfly)
        if self.on_resize:
            self.on_resize()

    def _add(self, name, expected="active", wildfly=None):
        row = ttk.Frame(self.controls)
        row.grid(row=len(self.fields), column=0, sticky="ew", pady=2)
        row.columnconfigure(0, weight=1)
        unit, want = tk.StringVar(value=name), tk.StringVar(value="aktiv" if expected == "active" else "inaktiv")
        label = ttk.Label(row, textvariable=unit, width=25, cursor="hand2", padding=(4, 5))
        label.grid(row=0, column=0, sticky="ew")
        label.bind("<Button-1>", lambda _: self.on_browse())
        field = (row, unit, want)
        want_picker = ttk.Combobox(row, textvariable=want, values=("aktiv", "inaktiv"), state="readonly", width=7)
        want_picker.grid(row=0, column=1, padx=4)
        want_picker.bind("<<ComboboxSelected>>", lambda _: self.update_wildfly_button(field))
        row.wildfly_button = ttk.Button(row, width=10, command=lambda: self.on_wildfly(field))
        row.wildfly_button.grid(row=0, column=2, padx=(0, 4))
        ttk.Button(row, text="×", width=3, command=lambda: self.remove(field)).grid(row=0, column=3)
        self.fields.append(field)
        self.set_wildfly(field, wildfly)
        self.addrow.grid_configure(row=len(self.fields))

    def remove(self, field):
        self.fields.remove(field)
        self.wildfly.pop(field[0], None)
        field[0].destroy()
        for i, (row, _, _) in enumerate(self.fields):
            row.grid_configure(row=i)
        self.addrow.grid_configure(row=len(self.fields))
        if not self.fields:
            self._show_editor(False)
        elif self.on_resize:
            self.on_resize()

    def update_wildfly_button(self, field):
        row, _, want = field
        active = want.get() == "aktiv"
        row.wildfly_button.configure(text="WildFly ✓" if active and row in self.wildfly else "WildFly…",
                                      state="normal" if active else "disabled")

    def set_wildfly(self, field, settings):
        row, _, _ = field
        if settings is None:
            self.wildfly.pop(row, None)
        else:
            self.wildfly[row] = settings
        self.update_wildfly_button(field)

    def values(self):
        if self._pending_checks is not None:
            return deepcopy(self._pending_checks)
        values = []
        for row, unit, want in self.fields:
            check = service_check(unit.get(), "active" if want.get() == "aktiv" else "inactive")
            if check["expected"] == "active" and row in self.wildfly:
                check["wildfly"] = deepcopy(self.wildfly[row])
            values.append(check)
        return values


class RestartTargetTable:
    """Give each server its own canvas window so Tk can unmap offscreen rows."""

    DIVIDER_SPACE = 7

    def __init__(self, canvas):
        self.canvas = canvas
        self.rows = []
        self.pending_layout = None
        self.scroll_top = None
        self.region = None
        self.header = ttk.Frame(canvas, style="RestartTableHead.TFrame")
        for i, title in enumerate(("Server / Ziel", "Benutzer", "Dienste / Sollzustand", "Aktionen")):
            ttk.Label(self.header, text=title, style="RestartTableHead.TLabel", padding=(6, 7)).grid(row=0, column=i, sticky="w")
        self.add_window(self.header)
        canvas.bind("<Configure>", self.schedule_layout)
        canvas.bind("<<ThemeChanged>>", self.schedule_layout)
        canvas.bind("<Destroy>", self.cancel_layout)

    def add_window(self, frame):
        frame.columnconfigure(2, weight=1)
        # Columns with variable content report their own natural width.
        frame.cells = tuple(frame.grid_slaves(row=0, column=i)[0] for i in range(4))
        frame.item = self.canvas.create_window(0, 0, anchor="nw", window=frame, state="hidden")
        frame.layout_height = None
        frame.column_widths = None
        frame.bind("<Configure>", lambda event: self.row_resized(frame, event.height))
        self.schedule_layout()

    def row_resized(self, frame, height):
        if height != frame.layout_height:
            self.schedule_layout()

    def append(self, row):
        self.rows.append(row)
        row.divider = self.canvas.create_line(0, 0, 0, 0, state="hidden")
        self.add_window(row)

    def focus_adjacent(self, row, direction):
        index = self.rows.index(row) + direction
        if not 0 <= index < len(self.rows):
            return None
        next_row = self.rows[index]
        bounds = self.canvas.bbox(next_row.item)
        if not bounds or self.region is None:
            return None
        top = self.canvas.canvasy(0)
        viewport = self.canvas.winfo_height()
        if bounds[1] < top or bounds[3] > top + viewport:
            edge = bounds[1] if direction > 0 else max(bounds[1], bounds[3] - viewport)
            self.canvas.yview_moveto(edge / self.region[3])
        widget = next_row.user_input if direction > 0 else next_row.remove_button
        widget.focus_set()
        return "break"

    def remove(self, index):
        row = self.rows.pop(index)
        bounds = self.canvas.bbox(row.item)
        if bounds:
            top = self.canvas.canvasy(0)
            start, end = bounds[1], bounds[3] + self.DIVIDER_SPACE
            # Keep the surviving content above the viewport at the same offset.
            adjustment = min(max(top - start, 0), end - start)
            if self.scroll_top is None:
                self.scroll_top = top
            self.scroll_top -= adjustment
        self.canvas.delete(row.item, row.divider)
        row.destroy()
        self.schedule_layout()

    def schedule_layout(self, _event=None):
        if self.pending_layout is None:
            self.pending_layout = self.canvas.after_idle(self.layout)

    def cancel_layout(self, event):
        if event.widget is self.canvas and self.pending_layout is not None:
            self.canvas.after_cancel(self.pending_layout)
            self.pending_layout = None

    def layout(self):
        canvas = self.canvas
        # Finish nested pack/grid size requests even for unmapped server rows.
        # Keep the pending marker set so Configure events cannot reenter layout.
        canvas.update_idletasks()
        self.pending_layout = None
        if not canvas.winfo_exists():
            return
        frames = [self.header, *self.rows]
        # The user and service cells have six pixels of padding on each side.
        columns = tuple(max(frame.cells[i].winfo_reqwidth() + (12 if i in (1, 2) and frame is not self.header else 0)
                            for frame in frames) for i in range(4))
        width = max(canvas.winfo_width(), sum(columns))
        divider = ttk.Style(canvas).lookup("RestartDivider.TFrame", "background")
        top = 0
        for i, frame in enumerate(frames):
            if frame.column_widths != columns:
                for column, minimum in enumerate(columns):
                    frame.columnconfigure(column, minsize=minimum)
                frame.column_widths = columns
            canvas.coords(frame.item, 0, top)
            if frame.layout_height is None or self.region is None or width != self.region[2]:
                canvas.itemconfigure(frame.item, width=width, state="normal")
            frame.layout_height = frame.winfo_reqheight()
            top += frame.layout_height
            if frame is not self.header:
                if i < len(self.rows):
                    canvas.coords(frame.divider, 0, top + 5, width, top + 5)
                    canvas.itemconfigure(frame.divider, fill=divider, state="normal")
                    top += self.DIVIDER_SPACE
                else:
                    canvas.itemconfigure(frame.divider, state="hidden")
        region = (0, 0, width, top)
        if self.region != region:
            canvas.configure(scrollregion=region)
            self.region = region
        if self.scroll_top is not None:
            canvas.yview_moveto(self.scroll_top / max(1, top))
            self.scroll_top = None


class RestartPreview(RestartAccessTable):
    def __init__(self, parent, template, targets, *, verify_current=lambda: None):
        self.result = None
        self.approved = None
        self.running = False
        self.revision = 0
        self.cancel = Event()
        self.verify_current = verify_current
        self.template, self.targets = template, targets
        self.per_connection = template.get("password_per_connection", False)
        self.confirm_all_count = len(targets) if template["mode"] == "all_parallel" else 0
        self.findings = {}
        self.plans = {}
        self.routes = {}
        rows = []
        for index, ((session, user, checks), stored) in enumerate(zip(targets, template["targets"], strict=True)):
            route = session.display_name if session.is_ssh_config_session else self.endpoint_text(session.hostname, session.port)
            self.routes[str(index)] = route
            folder = " / ".join(session.folder_path) or "Oberste Ebene"
            rows.append((session.display_name, route, user, "Noch nicht geprüft", folder))
            plan = ["Ordner: " + folder, f"{'SSH-Alias' if session.is_ssh_config_session else 'Verbindung'}: {route}"]
            if self.per_connection:
                plan.append("sudo: " + ("Passwort hinterlegt" if stored.get("password_protected") else "ohne Passwort"))
            if not checks:
                plan.append("Keine Dienstprüfung konfiguriert")
            for check in checks:
                plan.append(f"{check['unit']} → {'aktiv' if check['expected'] == 'active' else 'inaktiv'}")
                if "wildfly" in check:
                    plan.append(wildfly_plan_text(check["wildfly"]))
            self.plans[str(index)] = "\n".join(plan)
        mode = template["mode"]
        parallel = {"serial": "Einzeln", "parallel": f"Bis zu {template['max_parallel']} gleichzeitig",
                    "all_parallel": "Alle gleichzeitig"}[mode]
        behavior = {"pause": "Wartende Starts pausieren bei Fehlern",
                    "stop": "Wartende Starts entfallen bei Fehlern",
                    "continue": "Wartende Starts laufen bei Fehlern weiter"}[template["on_error"]]
        if self.confirm_all_count:
            behavior = "Ohne Fehlerpause"
        super().__init__(parent, f"Massen-Neustart · {template['name']}",
                         f"{len(targets)} Server · {parallel} · {behavior}\n"
                         f"Fristen je Server: SSH-Rückkehr {template['reboot_timeout']} s · "
                         f"Dienste danach {template['service_timeout']} s",
                         rows, "Vorprüfung", show_folders=True)
        self.bind("<Destroy>", lambda event: self.cancel.set() if event.widget is self else None, add="+")
        self.details.configure(height=6)
        self.status = tk.StringVar(self)
        self.state_label = ttk.Label(self.footer, textvariable=self.status, wraplength=800, justify="left")
        self.state_label.pack(fill="x", pady=(0, 7))
        self.state_label.bind("<Configure>", lambda event: self.state_label.configure(wraplength=event.width), add="+")
        self.password = tk.StringVar(self, value="" if self.per_connection else unseal(template.get("password_protected", "")))
        self._password_var = self.password
        self.password_entry = None
        if not self.per_connection:
            field = ttk.Frame(self.footer)
            field.pack(fill="x", pady=(0, 8))
            ttk.Label(field, text="Gemeinsames sudo-Passwort für diesen Lauf").pack(side="left")
            self.password_entry = ttk.Entry(field, textvariable=self.password, show="•", width=22)
            self.password_entry.pack(side="left", padx=8)
        if self.confirm_all_count:
            warning = f"Bis zu {len(targets)} Server können gleichzeitig ausfallen."
            warning_label = ttk.Label(self.footer, text=warning, style="Warning.TLabel", justify="left")
            warning_label.pack(fill="x", pady=(0, 6))
            warning_label.bind("<Configure>", lambda event: warning_label.configure(wraplength=event.width), add="+")
        buttons = ttk.Frame(self.footer)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Schließen", command=self.destroy).pack(side="left")
        ttk.Button(buttons, text="Plan kopieren", command=self.copy_plan).pack(side="left", padx=8)
        self.key_button = ttk.Button(self.footer, text="SSH-Key für abgelehnte Ziele…", command=self.install_keys)
        self.buttons = buttons
        self.check_button = ttk.Button(buttons, text="Plan prüfen", command=self.start_check, style="Accent.TButton")
        self.start_button = ttk.Button(buttons, text=f"{len(targets)} Server neu starten", command=self.accept,
                                       style="Danger.TButton", state="disabled")
        self.start_button.pack(side="right")
        self.check_button.pack(side="right", padx=8)
        self.password.trace_add("write", self.invalidate)
        self.invalidate()
        fit_window_to_parent(self, parent, 1020, min(740, 520 + 24 * len(targets)), min_width=600, min_height=450)

    def row_detail(self, row):
        finding = self.findings.get(row, "")
        return "\n\n".join(part for part in (finding, self.plans[row]) if part)

    @staticmethod
    def endpoint_text(host, port):
        return f"[{host}]:{port}" if ":" in host and not host.startswith("[") else f"{host}:{port}"

    def invalidate(self, *_):
        self.revision += 1
        self.approved = None
        self.failed_authentication = []
        self.key_button.pack_forget()
        self.start_button.configure(state="disabled")
        self.check_button.configure(style="Accent.TButton")
        self.status.set("Plan prüfen verbindet sich per SSH und löst keinen Neustart aus.")
        self.findings.clear()
        for row in self.tree.get_children():
            self.tree.set(row, "Vorprüfung", "Noch nicht geprüft")
            self.tree.set(row, "Ziel", self.routes[row])
        self.show_selection()

    @single_pending
    def install_keys(self):
        try:
            self.verify_current()
        except ValueError as error:
            self.invalidate()
            self.status.set(str(error))
            return
        if self.failed_authentication:
            deploy_restart_keys(self.master.app, self, self.failed_authentication)

    def copy_plan(self):
        lines = [self.title()]
        for row in self.tree.get_children():
            server, endpoint, user, status, _ = self.tree.item(row, "values")
            lines.append(f"{server} · {endpoint} · {user} · {status}\n{self.row_detail(row)}")
        self.clipboard_clear()
        self.clipboard_append("\n\n".join(lines))

    def start_check(self):
        from .errors import record_failure
        from .mass_restart import MassRestartRun
        if self.running:
            return
        self.invalidate()
        try:
            self.verify_current()
            secrets = passwords_for_run(self.template, self.targets, self.password.get())
            passwords = [secrets[s.key] for s, _, _ in self.targets]
            secrets.clear()
            run = MassRestartRun(self.template, self.targets, passwords, self.cancel,
                                 record_error=record_failure, check_only=True)
        except ValueError as error:
            self.status.set(str(error))
            return
        self.running = True
        revision = self.revision
        self.check_button.configure(state="disabled", text="Prüfung läuft …")
        if self.password_entry:
            self.password_entry.configure(state="disabled")
        self.status.set("Vorprüfung läuft · 0 Neustarts ausgelöst")

        def pump():
            run.tick()
            visible = owner_alive(self)
            changed = set()
            while True:
                try:
                    _, index, state, detail = run.events.get_nowait()
                except Empty:
                    break
                if visible:
                    row = str(index)
                    self.findings[row] = detail
                    if state == "preflight":
                        self.tree.set(row, "Vorprüfung", "Prüft …")
                    else:
                        self.tree.set(row, "Vorprüfung", "Bereit" if state == "online" else "Blockiert")
                    changed.add(row)
            if visible and changed.intersection(self.tree.selection()):
                self.show_selection()
            if run.done:
                if visible:
                    self.show_check_results(run, revision)
            elif owner_alive(self._root()):
                self._root().after(70, pump)

        pump()

    def show_check_results(self, run, revision):
        from .mass_restart import RestartPreflight
        from .ssh_failures import SSH_AUTHENTICATION_HELP

        self.running = False
        self.check_button.configure(state="normal", text="Erneut prüfen")
        if self.password_entry:
            self.password_entry.configure(state="normal")
        if self.revision != revision:
            self.invalidate()
            return
        approved = tuple(run.results[i] for i in range(len(self.targets)))
        for index, result in enumerate(approved):
            identity = getattr(result, "identity", None)
            if identity and identity.endpoint:
                address, port = identity.endpoint.rsplit(" ", 1)
                row = str(index)
                self.tree.set(row, "Ziel", self.endpoint_text(address, port))
        self.show_selection()
        ready = sum(isinstance(result, RestartPreflight) and result.status == "online" and result.identity is not None
                    for result in approved)
        findings = sum(bool(getattr(result, "wildfly_before", ())) for result in approved)
        summary = f"{ready} von {len(approved)} Servern bereit · 0 Neustarts ausgelöst"
        if findings:
            summary += f" · {findings} mit WildFly-Vorbefund"
        if ready == len(approved):
            try:
                self.verify_current()
            except ValueError as error:
                self.status.set(str(error))
                return
            self.approved = approved
            self.status.set(summary + " · Start kann bestätigt werden")
            self.start_button.configure(state="normal")
            self.check_button.configure(style="TButton")
        else:
            self.status.set("Start gesperrt · " + summary)
            self.failed_authentication = [target for target, result in zip(self.targets, approved, strict=True)
                                          if result.status == "error" and SSH_AUTHENTICATION_HELP in result.detail]
            if self.failed_authentication:
                self.key_button.pack(anchor="w", before=self.buttons, pady=(0, 6))

    @single_pending
    def accept(self):
        approved = self.approved
        if approved is None:
            return
        if self.confirm_all_count and not messagebox.askyesno(
            "Alle parallelen Neustarts bestätigen",
            f"Alle {self.confirm_all_count} Server parallel neu starten? Sie können gleichzeitig ausfallen.",
            parent=self,
        ):
            return
        if not owner_alive(self) or self.approved is not approved:
            return
        try:
            self.verify_current()
        except ValueError as error:
            self.invalidate()
            self.status.set(str(error))
            return
        self.result = self.password.get(), approved
        self.destroy()

    def destroy(self):
        self.cancel.set()
        if hasattr(self, "password"):
            self.password.set("")
        super().destroy()


class RestartScriptPreview(AppWindow):
    def __init__(self, parent, name, script):
        super().__init__(parent)
        self.script = script
        self.bind("<Escape>", lambda _event: self.destroy())
        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)
        heading = ttk.Frame(frame)
        heading.pack(fill="x")
        title = ttk.Label(heading, text=name, style="DialogTitle.TLabel", justify="left")
        title.pack(fill="x")
        hint = ttk.Label(heading, text="Zum Ausführen im Terminal --execute angeben. sudo-Passwörter werden bei Bedarf abgefragt.",
                         justify="left")
        hint.pack(fill="x", pady=(4, 10))

        def wrap_heading(event):
            title.configure(wraplength=event.width)
            hint.configure(wraplength=event.width)

        heading.bind("<Configure>", wrap_heading)

        source = ttk.Frame(frame)
        source.pack(fill="both", expand=True)
        source.columnconfigure(0, weight=1)
        source.rowconfigure(0, weight=1)
        self.text = tk.Text(source, wrap="none", font="TkFixedFont", height=20, width=75)
        vertical = ttk.Scrollbar(source, orient="vertical", command=self.text.yview)
        horizontal = ttk.Scrollbar(source, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.text.insert("1.0", script)
        self.text.configure(state="disabled")

        buttons = ttk.Frame(frame)
        buttons.pack(side="bottom", fill="x", pady=(12, 0), before=source)
        ttk.Button(buttons, text="Python-Datei speichern…", command=self.save,
                   style="Accent.TButton").pack(side="right")
        ttk.Button(buttons, text="Schließen", command=self.destroy).pack(side="right", padx=8)
        modal(self, parent, "Massen-Neustart – Skriptvorschau", 890, 660)

    @single_pending
    def save(self):
        from .file_picker import asksaveasfilename
        from .storage import atomic_write_text

        path = asksaveasfilename(parent=self, title="Python-Skript speichern", initialfile="massen-neustart.py",
                                 defaultextension=".py", filetypes=[("Python-Dateien", "*.py")])
        if not path:
            return
        try:
            output = Path(path)
            if output.suffix.lower() != ".py":
                raise ValueError("Bitte die Dateiendung .py verwenden.")
            atomic_write_text(output, self.script)
        except (OSError, ValueError) as error:
            messagebox.showerror("Skript nicht gespeichert", str(error), parent=self)
            return
        self.destroy()


class RestartTemplatesDialog(AppWindow):
    _blocks_app_shortcuts = True

    def __init__(self, app, selection, *, status_only=False):
        super().__init__(app)
        self.status_only = status_only
        self.app, self.selection = app, list(selection)
        self.template = None
        self.original = None
        self.rows = []
        self.password_fields = []
        self._exporting_transfer = False
        try:
            self.library = validate_library(deepcopy(app._initial_toolbar_search_texts.get("restart_templates", {"schema": 1, "items": []})))
        except ValueError as error:
            messagebox.showerror("Neustart-Vorlagen", str(error) + "\nGespeicherte Daten bleiben unverändert.", parent=app)
            self.destroy()
            return
        install_context_help(self, "restart_templates")
        self.notebook = ttk.Notebook(self, style="Restart.TNotebook")
        self.notebook.pack(fill="both", expand=True, padx=14, pady=10)
        self.library_frame = ttk.Frame(self.notebook, padding=10)
        self.editor = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.library_frame, text="Vorlagen")
        self.notebook.add(self.editor, text="Vorlage bearbeiten")
        self._build_library()
        self.status = tk.StringVar()
        footer = ttk.Frame(self, padding=(14, 4))
        footer.pack(fill="x")
        ttk.Button(footer, text="Schließen", command=self.close).pack(side="right")
        ttk.Label(footer, textvariable=self.status, style="Muted.TLabel").pack(side="left", fill="x", expand=True)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _: self.close())
        self.refresh_library()
        self.notebook.bind("<<NotebookTabChanged>>", self.sync_library, add="+")
        self.bind("<FocusIn>", self.sync_library, add="+")
        modal(self, app, "Massendienststatus" if status_only else "Massen-Neustarts", 1150, 800, blocking=False)
        if selection:
            self.create(selection)
        else:
            ttk.Label(self.editor, text="Eine Vorlage öffnen oder aus ausgewählten Servern erstellen.").pack(pady=30)

    def _build_library(self):
        ttk.Label(self.library_frame, text="Vorlagen für Neustarts und Dienststatus", style="DialogTitle.TLabel").pack(anchor="w", pady=(0, 10))
        pane = ttk.Frame(self.library_frame)
        pane.pack(fill="both", expand=True)
        self.list = TemplateLibraryTree(pane)
        scroll = ttk.Scrollbar(pane, orient="vertical", command=self.list.yview)
        scroll.pack(side="right", fill="y")
        self.list.configure(yscrollcommand=scroll.set)
        self.list.pack(side="left", fill="both", expand=True)
        self.list.bind("<Double-1>", self._open_clicked)
        self.list.bind("<Return>", lambda _: self.open_selected())
        ttk.Label(self.library_frame, style="Muted.TLabel",
                  text="Aktionen: Rechtsklick auf Vorlage, Ordner oder freien Bereich · Umschalt+F10").pack(
                      anchor="w", pady=(8, 0))
        self.list.bind("<Button-3>", self._library_context_from_pointer)
        self.list.bind("<Shift-F10>", self._library_context_from_keyboard)
        self.list.bind("<Menu>", self._library_context_from_keyboard)

    def _library_context_from_pointer(self, event):
        row = self.list.identify_row(event.y)
        if row:
            if row not in self.list.selection():
                self.list.selection_set(row)
            self.list.focus(row)
        else:
            self.list.selection_remove(*self.list.selection())
        self.list.focus_set()
        self._show_library_context(event.x_root, event.y_root)
        return "break"

    def _library_context_from_keyboard(self, _event):
        selected = self.list.selection()
        row = self.list.focus()
        if selected and row not in selected:
            row = selected[0]
        if selected and row:
            self.list.see(row)
        bounds = self.list.bbox(row) if selected and row else ()
        x, y = (bounds[0] + 8, bounds[1] + bounds[3]) if bounds else (8, 24)
        self._show_library_context(self.list.winfo_rootx() + x, self.list.winfo_rooty() + y)
        return "break"

    def _show_library_context(self, x, y):
        menu = tk.Menu(self.list, tearoff=False)
        templates = self.selected_templates()
        folder = self.selected_folder()
        targets = set(self.list.selection())

        def target_action(command):
            # A popup is modeless; do not act on a different row if another
            # window refreshed the template library while the menu was open.
            if owner_alive(self) and targets == set(self.list.selection()):
                command()

        def scoped(label, command, **options):
            menu.add_command(label=label, command=lambda: target_action(command), **options)

        if len(templates) == 1:
            scoped("Öffnen / bearbeiten", self.open_selected)
            scoped("Vorlage übertragen (JSON)…", self.export_transfer,
                   state="disabled" if self._exporting_transfer else "normal")
        if folder or templates:
            scoped("Verschieben…" if len(templates) > 1 else "Organisieren…", self.organize_selected)
        if folder or len(templates) == 1:
            scoped("Löschen…", self.delete_selected)
        if menu.index("end") is not None:
            menu.add_separator()

        menu.add_command(label="Aus Auswahl erstellen", command=self.create)
        menu.add_command(label="Vorlage importieren…", command=self.import_transfer)
        scoped("Neuer Unterordner…" if folder else "Neuer Ordner…", self.create_folder)
        return post_menu(menu, x, y, destroy_menu=True)

    def _open_clicked(self, event):
        row = self.list.identify_row(event.y)
        if row and self.list.selection() == (row,):
            self.open_selected()

    def selected_folder(self):
        selected = self.list.selection()
        return self.list.folder_rows.get(selected[0]) if len(selected) == 1 else None

    def selected_templates(self):
        selected = self.list.selection()
        return selected if all(row not in self.list.folder_rows for row in selected) else ()

    def refresh_library(self, *, reveal=()):
        self.list.refresh(self.library, reveal=reveal)

    def export_transfer(self):
        from .restart_template_transfer import build_transfer, write_transfer
        from .file_picker import asksaveasfilename

        selected = self.selected_templates()
        if self._exporting_transfer or len(selected) != 1:
            return
        try:
            library = self.current_library()
            item = next((i for i in library["items"] if i["id"] == selected[0]), None)
            if item is None:
                raise ValueError("Die gewählte Vorlage wurde gelöscht.")
            connections = deepcopy(all_connections(self.app))
        except ValueError as error:
            messagebox.showwarning("Vorlage nicht exportiert", str(error), parent=self)
            return

        def finish():
            if owner_alive(self):
                self._exporting_transfer = False

        def failed(error):
            finish()
            messagebox.showwarning("Vorlage nicht exportiert", str(error), parent=self)

        def save_file(transfer):
            try:
                path = asksaveasfilename(parent=self, title="Neustart-Vorlage exportieren", defaultextension=".json",
                                         initialfile="neustart-vorlage.json", filetypes=(("Neustart-Vorlage", "*.json"),))
                if path and owner_alive(self):
                    write_transfer(Path(path), transfer)
                    self.status.set(f"„{item['name']}“ exportiert · {len(transfer['targets'])} Server")
            except (OSError, ValueError) as error:
                failed(error)
            finally:
                finish()

        self._exporting_transfer = True
        run_worker(self, lambda: build_transfer(item, connections), save_file, failed)

    @single_pending
    def import_transfer(self):
        from .actions_ui import build_visible_sessions
        from .dialogs_restart_access import RestartImportPreview
        from .file_picker import askopenfilename
        from .restart_template_transfer import prepare_import, read_transfer
        from .storage import save_restart_template_import

        path = askopenfilename(parent=self, title="Neustart-Vorlage importieren", filetypes=(("Neustart-Vorlage", "*.json"),))
        if not path or not owner_alive(self):
            return
        try:
            transfer = read_transfer(Path(path))
            _, preview_item, _ = prepare_import(transfer, self.current_library())
            preview = RestartImportPreview(self, preview_item, transfer)
            if not wait_for_window(self, preview) or not preview.result:
                return
            current_library = self.current_library()
            library, item, sessions = prepare_import(transfer, current_library)
            if item["name"] != preview_item["name"]:
                raise ValueError("Die Vorlagenliste hat sich geändert. Bitte den Import erneut öffnen.")
            all_sessions = [*self.app._app_sessions, *sessions]
            save_restart_template_import(self.app._app_sessions, current_library, library, sessions)
        except (OSError, ValueError) as error:
            messagebox.showerror("Vorlage nicht importiert", str(error), parent=self)
            return
        self.app._app_sessions = all_sessions
        self.app._initial_toolbar_search_texts["restart_templates"] = deepcopy(library)
        self.app._sessions = build_visible_sessions(self.app)
        self.app._tree.refresh(self.app._sessions)
        self.library = library
        self.refresh_library(reveal=((item["id"], False),))
        self.status.set(f"„{item['name']}“ importiert · {len(sessions)} Server · SSH-Zugang im Editor prüfen")

    def sync_library(self, _event=None):
        if self.notebook.select() != str(self.library_frame):
            return
        if self.app._initial_toolbar_search_texts.get("restart_templates", {"schema": 1, "items": []}) == self.library:
            return
        try:
            current = self.current_library()
        except ValueError:
            return  # Actions report validation errors with their own context.
        if self.library != current:
            self.library = current
            self.refresh_library()

    @single_pending
    def create_folder(self):
        folder = {"id": uuid.uuid4().hex, "name": "", "parent": self.selected_folder() or ""}
        self.edit_organization(folder=folder, new_folder=True)

    @single_pending
    def organize_selected(self):
        folder_id = self.selected_folder()
        selected = set(self.selected_templates())
        if not folder_id and not selected:
            return
        try:
            library = self.current_library()
            if folder_id:
                folder = next((entry for entry in library.get("folders", []) if entry["id"] == folder_id), None)
                if folder is None:
                    raise ValueError("Der Ordner wurde in einem anderen Fenster gelöscht.")
                self.edit_organization(folder=folder)
            else:
                templates = [item for item in library["items"] if item["id"] in selected]
                if len(templates) != len(selected):
                    raise ValueError("Eine ausgewählte Vorlage wurde in einem anderen Fenster gelöscht.")
                self.edit_organization(templates=templates)
        except ValueError as error:
            messagebox.showwarning("Auswahl aktualisieren", str(error), parent=self)

    def edit_organization(self, *, folder=None, new_folder=False, templates=()):
        try:
            library = self.current_library()
            folders = library.get("folders", [])
            if new_folder and folder["parent"] and not any(entry["id"] == folder["parent"] for entry in folders):
                raise ValueError("Der übergeordnete Ordner wurde inzwischen gelöscht.")
            dialog = TemplateOrganizationDialog(self, folders, folder=folder, templates=templates)
            if not wait_for_window(self, dialog) or dialog.result is None:
                return
            library = self.current_library()
            destination = dialog.result["folder" if folder is None else "parent"]
            if destination and folder_paths(folders).get(destination) != folder_paths(library.get("folders", [])).get(destination):
                raise ValueError("Der gewählte Ordner wurde inzwischen umbenannt, verschoben oder gelöscht. Bitte erneut auswählen.")
            if folder is not None:
                folders = library.setdefault("folders", [])
                if not new_folder and folder not in folders:
                    raise ValueError("Der Ordner wurde inzwischen geändert oder gelöscht.")
                library["folders"] = [entry for entry in folders if entry["id"] != folder["id"]]
                library["folders"].append({**folder, **dialog.result})
                self.persist(library, reveal=((folder["id"], True),))
                self.status.set("Ordner gespeichert.")
            else:
                if any(item not in library["items"] for item in templates):
                    raise ValueError("Eine ausgewählte Vorlage wurde inzwischen geändert oder gelöscht.")
                selected = {item["id"]: item for item in templates}
                library["items"] = [{**item, **dialog.result} if item["id"] in selected else item
                                    for item in library["items"]]
                self.persist(library, reveal=tuple((key, False) for key in selected))
                if self.original is not None and selected.get(self.original["id"]) == self.original:
                    updated = next(item for item in self.library["items"] if item["id"] == self.original["id"])
                    for field in ("folder", "color"):
                        if field in updated:
                            self.template[field] = updated[field]
                        else:
                            self.template.pop(field, None)
                    self.original = deepcopy(updated)
                self.status.set("Vorlage organisiert." if len(selected) == 1 else f"{len(selected)} Vorlagen verschoben.")
        except (ValueError, OSError) as error:
            messagebox.showerror("Änderung nicht gespeichert", str(error), parent=self)

    def delete_selected(self):
        folder_id = self.selected_folder()
        if folder_id:
            self.delete_folder(folder_id)
        else:
            self.delete_template()

    @single_pending
    def delete_folder(self, folder_id):
        try:
            def find_empty_folder(library):
                folders = library.get("folders", [])
                folder = next((entry for entry in folders if entry["id"] == folder_id), None)
                if folder is None:
                    raise ValueError("Der Ordner wurde inzwischen gelöscht.")
                if (any(entry.get("parent") == folder_id for entry in folders)
                        or any(item.get("folder") == folder_id for item in library["items"])):
                    raise ValueError("Der Ordner ist belegt. Zuerst seine Vorlagen und Unterordner verschieben.")
                return folder

            folder = find_empty_folder(self.current_library())
            if not messagebox.askyesno("Ordner löschen", f'Leeren Ordner „{folder["name"]}“ löschen?', parent=self):
                return
            if not owner_alive(self):
                return
            library = self.current_library()
            if find_empty_folder(library) != folder:
                raise ValueError("Der Ordner wurde inzwischen geändert.")
            library["folders"].remove(folder)
            self.persist(library)
            self.status.set("Ordner gelöscht.")
        except (ValueError, OSError) as error:
            messagebox.showwarning("Ordner nicht gelöscht", str(error), parent=self)

    def discard_ok(self):
        if self.template is None:
            return True
        try:
            dirty = self.collect() != self.original
        except ValueError:
            dirty = True
        if not dirty:
            return True
        answer = messagebox.askyesnocancel("Ungespeicherte Änderungen", "Änderungen vor dem Verlassen speichern?", parent=self)
        return self.save() if answer else answer is False

    def close(self):
        if self.discard_ok():
            self.destroy()

    def clear_passwords(self):
        for variable in getattr(self, "password_fields", []):
            variable.set("")
        if hasattr(self, "common_password"):
            self.common_password.set("")

    def destroy(self):
        self.clear_passwords()
        super().destroy()

    def create(self, selection=None):
        selected = list(selection) if selection is not None else self.app._tree.get_selected_sessions()
        if not selected:
            messagebox.showinfo("Server auswählen", "Links im Hauptfenster Server anhaken und Massen-Neustarts erneut öffnen. Alternativ eine gespeicherte Vorlage öffnen.", parent=self)
            return
        if self.discard_ok():
            self.load(new_template(selected), existing=False)

    def open_selected(self):
        selected = self.selected_templates()
        if len(selected) == 1 and self.discard_ok():
            try:
                self.library = self.current_library()
                current = next((i for i in self.library["items"] if i["id"] == selected[0]), None)
                self.refresh_library()
                if current is None:
                    raise ValueError("Vorlage wurde in einem anderen Fenster gelöscht.")
                self.load(current)
            except ValueError as error:
                messagebox.showwarning("Vorlage neu öffnen", str(error), parent=self)

    def load(self, template, existing=True):
        self.template = deepcopy(template)
        self.original = deepcopy(template) if existing else None
        self.build_editor()
        self.notebook.select(self.editor)

    def build_editor(self):
        self.clear_passwords()
        for child in self.editor.winfo_children():
            child.destroy()
        self.rows = []
        self.password_fields = []
        self.password_widgets = []
        header = ttk.Frame(self.editor)
        header.pack(fill="x", pady=(0, 10))
        ttk.Label(header, text="Vorlagenname").pack(side="left", padx=(0, 8))
        self.name = tk.StringVar(value=self.template["name"])
        ttk.Entry(header, textvariable=self.name, width=40).pack(side="left", fill="x", expand=True)
        toolbar = ttk.Frame(self.editor)
        toolbar.pack(fill="x", pady=(0, 10))
        ttk.Label(toolbar, text="Quick-Access-User:").pack(side="left")
        self.quick = tk.StringVar(value=self.app.settings.default_user)
        ttk.Combobox(toolbar, textvariable=self.quick, values=list(self.app.settings.quick_users), width=16).pack(side="left", padx=8)
        ttk.Button(toolbar, text="Leere Benutzer füllen", command=self.fill_users).pack(side="left")
        ttk.Button(toolbar, text="Server hinzufügen…", command=self.add_targets).pack(side="right")
        if not self.status_only:
            self.wildfly_discovery_button = ttk.Button(toolbar, text="WildFly erkennen…", command=self.discover_wildfly)
            self.wildfly_discovery_button.pack(side="right", padx=(0, 6))
        passwords = ttk.Frame(self.editor)
        if not self.status_only:
            passwords.pack(fill="x", pady=(0, 10))
        self.password_per_connection = tk.BooleanVar(value=self.template.get("password_per_connection", False))
        ttk.Checkbutton(passwords, text="Passwort je Verbindung", variable=self.password_per_connection,
                        command=self.toggle_password_mode).pack(side="left", padx=(0, 12))
        ttk.Label(passwords, text="sudo-Passwort:").pack(side="left")
        self.common_password = self.password_variable(self.template.get("password_protected", ""))
        ttk.Entry(passwords, textvariable=self.common_password, show="•", width=22).pack(side="left", padx=8)
        self.fill_password_button = ttk.Button(passwords, text="Leere Passwörter füllen", command=self.fill_passwords)
        self.fill_password_button.pack(side="left")
        hint = ("Dienststatus: einmalige lesende Prüfung aller Dienste parallel. Keine sudo-Passwörter erforderlich."
                if self.status_only else "Passwörter werden mit der Vorlage verschlüsselt für dein Windows-Konto gespeichert. Leere Felder: ohne sudo-Passwort.")
        ttk.Label(self.editor, text=hint, style="Muted.TLabel", wraplength=1000).pack(anchor="w", pady=(0, 6))
        if self.common_password._unreadable and not self.status_only:
            ttk.Label(self.editor, text="Gemeinsames Passwort nicht lesbar – neu eingeben oder Feld bearbeiten, um es zu leeren.",
                      style="Error.TLabel").pack(anchor="w")
        ttk.Label(self.editor, text="Dienste je Server aufklappen oder auswählen. Der Sollzustand gilt pro Dienst.",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 6))
        scroll = ttk.Frame(self.editor)
        scroll.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(scroll, highlightthickness=0, yscrollincrement=1)
        vertical = ttk.Scrollbar(scroll, orient="vertical", command=self.canvas.yview)
        horizontal = ttk.Scrollbar(scroll, orient="horizontal", command=self.canvas.xview)
        vertical.pack(side="right", fill="y")
        horizontal.pack(side="bottom", fill="x")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.canvas.configure(background=ttk.Style(self).lookup("TFrame", "background"))
        self.target_table = RestartTargetTable(self.canvas)
        self._install_scroll()
        self._bind_scroll(self.canvas)
        self.append_target_rows(self.template["targets"])
        self.toggle_password_mode()
        options = ttk.LabelFrame(self.editor, text="Ablauf", padding=8)
        self.options = {}
        self.option_widgets = {}
        fields = (("mode", "Ablauf", tuple(MODE_LABELS.values())), ("max_parallel", "Max. gleichzeitig", None),
                  ("on_error", "Bei Fehlern", ("pausieren und nachfragen", "weitere stoppen", "weiterlaufen")),
                  ("reboot_timeout", "Neustart / SSH (s)", None), ("service_timeout", "Danach Services (s)", None))
        for col, (key, title, values) in enumerate(fields):
            options.columnconfigure(col, weight=1)
            ttk.Label(options, text=title).grid(row=0, column=col, sticky="w", padx=4)
            value = self.template[key]
            if key == "mode":
                value = MODE_LABELS[value]
            if key == "on_error":
                value = {"pause": "pausieren und nachfragen", "stop": "weitere stoppen", "continue": "weiterlaufen"}[value]
            var = tk.StringVar(value=str(value))
            self.options[key] = var
            if values:
                widget = ttk.Combobox(options, textvariable=var, values=values, state="readonly", width=23 if key == "on_error" else 27)
            else:
                widget = ttk.Spinbox(options, textvariable=var, from_=1, to=128 if key == "max_parallel" else 3600, width=7)
            widget.grid(row=1, column=col, sticky="ew", padx=4, pady=4)
            self.option_widgets[key] = widget
        self.options["mode"].trace_add("write", lambda *_: self.update_execution_mode())
        self.update_execution_mode()
        footer = ttk.Frame(self.editor)
        # Reserve the controls before giving the connection table the remaining height.
        footer.pack(side="bottom", fill="x", before=scroll)
        if not self.status_only:
            options.pack(side="bottom", fill="x", pady=10, before=scroll)
        left, right = ttk.Frame(footer), ttk.Frame(footer)
        footer.columnconfigure(1, weight=1)
        left.grid(row=0, column=0, sticky="w")
        right.grid(row=0, column=1, sticky="e")
        ttk.Button(left, text="Dienststatus prüfen", command=self.check_status,
                   style="Accent.TButton" if self.status_only else "TButton").pack(side="left")
        ttk.Button(right, text="Speichern…", command=self.save).pack(side="right", padx=(6, 0))
        if not self.status_only:
            ttk.Button(left, text="Neustartskript exportieren (Python)…", command=self.export_script).pack(side="left", padx=6)
            ttk.Button(right, text="Plan prüfen…", command=self.preview, style="Accent.TButton").pack(side="right")

        access = ttk.Frame(self.editor)
        access.pack(side="bottom", fill="x", pady=(6, 0), before=scroll)
        ttk.Button(access, text="SSH-Zugang prüfen…", command=self.check_ssh_access).pack(side="left")
        ttk.Button(access, text="SSH-Key für alle hinzufügen…", command=self.install_ssh_keys).pack(side="left", padx=6)

        def fit_footer(event):
            compact = event.width < left.winfo_reqwidth() + right.winfo_reqwidth()
            if right.grid_info()["row"] != int(compact):
                if compact:
                    right.grid_configure(row=1, column=0, columnspan=2, pady=(6, 0))
                else:
                    right.grid_configure(row=0, column=1, columnspan=1, pady=0)

        footer.bind("<Configure>", fit_footer)

    def append_target_rows(self, targets):
        connections = {}
        for session in all_connections(self.app):
            connections.setdefault(session.key, []).append(session)
        for target in targets:
            matches = connections.get(target["key"], [])
            session = matches[0] if len(matches) == 1 else None
            label = session.display_name if session else target["label"]
            details = f"{session.hostname}:{session.port}" if session else "Verbindung mehrdeutig – entfernen und neu hinzufügen" if matches else "Verbindung fehlt – entfernen und neu hinzufügen"
            row = ttk.Frame(self.canvas)
            server = ttk.Frame(row, padding=(6, 8))
            server.grid(row=0, column=0, sticky="nw")
            row.server_name = ttk.Label(server, text=f"{len(self.rows)+1}. {label}")
            row.server_name.grid(row=0, column=0, sticky="w")
            row.server_label = label
            ttk.Label(server, text=details, wraplength=220, style="Muted.TLabel" if session else "Error.TLabel").grid(row=1, column=0, sticky="w")
            user = tk.StringVar(value=target["user"])
            credentials = ttk.Frame(row)
            credentials.grid(row=0, column=1, sticky="new", padx=6, pady=8)
            row.user_input = ttk.Combobox(credentials, textvariable=user, values=list(self.app.settings.quick_users), width=18)
            row.user_input.pack(fill="x")
            password = self.password_variable(target.get("password_protected", ""))
            self.password_fields.append(password)
            password_frame = ttk.Frame(credentials)
            ttk.Label(password_frame, text="sudo-Passwort" + (" · nicht lesbar" if password._unreadable else ""),
                      style="Error.TLabel" if password._unreadable else "Muted.TLabel").pack(anchor="w")
            ttk.Entry(password_frame, textvariable=password, show="•", width=18).pack(fill="x")
            self.password_widgets.append(password_frame)
            if self.password_per_connection.get() and not self.status_only:
                password_frame.pack(fill="x", pady=(6, 0))
            checks = ServiceChecks(row, target["checks"],
                                   lambda row=row: self.browse(self.target_table.rows.index(row)),
                                   lambda row=row: self._service_layout_changed(row),
                                   on_wildfly=lambda field, row=row: self.configure_wildfly(row, field))
            checks.grid(row=0, column=2, sticky="new", padx=6, pady=6)
            actions = ttk.Frame(row, padding=4)
            actions.grid(row=0, column=3, sticky="ne")
            row.remove_button = ttk.Button(actions, text="Server entfernen",
                                           command=lambda row=row: self.remove_target(self.target_table.rows.index(row)))
            row.remove_button.grid(row=0, column=0, sticky="ew", pady=3)
            row.remove_button.bind("<Tab>", lambda _, row=row: self.target_table.focus_adjacent(row, 1))
            for sequence in ("<Shift-Tab>", "<ISO_Left_Tab>"):
                row.user_input.bind(sequence, lambda _, row=row: self.target_table.focus_adjacent(row, -1))
            self.rows.append((user, checks))
            self.target_table.append(row)
            self._bind_scroll(row)

    def _service_layout_changed(self, row):
        self._bind_scroll(row)
        self.target_table.schedule_layout()

    def update_execution_mode(self):
        mode = self.options["mode"].get()
        self.option_widgets["max_parallel"].configure(state="normal" if mode == MODE_LABELS["parallel"] else "disabled")
        self.option_widgets["on_error"].configure(state="disabled" if mode == MODE_LABELS["all_parallel"] else "readonly")

    def _install_scroll(self):
        canvas = self.canvas
        self._wheel_tag = tag = "RestartWheel" + str(canvas)
        pending = None
        pixels = 0.0

        def flush():
            nonlocal pending, pixels
            pending = None
            step = int(pixels)
            pixels -= step
            if step:
                canvas.yview_scroll(step, "units")

        def wheel(event):
            nonlocal pending, pixels
            pixels -= event.delta * 48 / 120
            if pending is None:
                pending = canvas.after(16, flush)
            return "break"

        binding = canvas.bind_class(tag, "<MouseWheel>", wheel)

        def cleanup(event):
            if event.widget is canvas:
                if pending is not None:
                    canvas.after_cancel(pending)
                canvas.unbind_class(tag, "<MouseWheel>")
                canvas._root().deletecommand(binding)

        canvas.bind("<Destroy>", cleanup, add="+")

    def _bind_scroll(self, widget):
        # One binding tag per canvas: adding services never duplicates callbacks.
        tag = self._wheel_tag
        tags = widget.bindtags()
        if tag not in tags:
            widget.bindtags((tag,) + tags)
        for child in widget.winfo_children():
            self._bind_scroll(child)

    def fill_users(self):
        user = self.quick.get().strip()
        from .ssh_utils import connection_value
        try:
            connection_value(user, "Benutzer")
        except ValueError as error:
            messagebox.showwarning("Benutzer", str(error), parent=self)
            return
        for variable, _ in self.rows:
            if not variable.get().strip():
                variable.set(user)

    def password_variable(self, protected):
        try:
            value, unreadable = ("" if self.status_only else unseal(protected)), False
        except ValueError:
            value, unreadable = "", True
        variable = tk.StringVar(self, value=value)
        variable._sealed, variable._unreadable, variable._edited = protected, unreadable, False
        variable._readonly = self.status_only
        variable.trace_add("write", lambda *_: setattr(variable, "_edited", True))
        return variable

    @staticmethod
    def collect_password(variable):
        if variable._readonly:
            return variable._sealed
        if variable._unreadable and not variable._edited:
            return variable._sealed  # Never silently erase an unreadable imported credential.
        variable._sealed = seal(variable.get(), variable._sealed)
        variable._unreadable = False
        return variable._sealed

    def toggle_password_mode(self):
        enabled = self.password_per_connection.get() and not self.status_only
        for widget in self.password_widgets:
            if enabled:
                widget.pack(fill="x", pady=(6, 0))
            else:
                widget.pack_forget()
        self.fill_password_button.configure(state="normal" if enabled else "disabled")
        self.target_table.schedule_layout()

    def fill_passwords(self):
        if not self.password_per_connection.get():
            return
        if self.common_password._unreadable and not self.common_password._edited:
            messagebox.showwarning("Passwort", "Gemeinsames Passwort nicht lesbar. Bitte neu eingeben.", parent=self)
            return
        password = self.common_password.get()
        for variable in self.password_fields:
            if not variable.get() and not (variable._unreadable and not variable._edited):
                variable.set(password)

    def collect(self):
        item = self.collect_settings()
        item["password_protected"] = self.collect_password(self.common_password)
        for target, password in zip(item["targets"], self.password_fields):
            target["password_protected"] = self.collect_password(password)
        return item

    def collect_settings(self):
        item = {"id": self.template["id"], "name": self.name.get().strip(),
                "max_parallel": self.template["max_parallel"], "password_per_connection": self.password_per_connection.get()}
        item.update({field: self.template[field] for field in ("folder", "color") if field in self.template})
        item["targets"] = []
        for target, (user, checks) in zip(self.template["targets"], self.rows, strict=True):
            entry = {field: target[field] for field in ("key", "label", "endpoint") if field in target}
            entry.update(user=user.get().strip(), checks=checks.values())
            item["targets"].append(entry)
        item["mode"] = next(key for key, label in MODE_LABELS.items() if label == self.options["mode"].get())
        item["on_error"] = {"pausieren und nachfragen": "pause", "weitere stoppen": "stop", "weiterlaufen": "continue"}[self.options["on_error"].get()]
        for key in ("max_parallel", "reboot_timeout", "service_timeout"):
            if key == "max_parallel" and item["mode"] != "parallel":
                try:
                    value = int(self.options[key].get())
                    if 1 <= value <= 128:
                        item[key] = value
                except ValueError:
                    pass  # Disabled fields do not block the selected mode.
                continue
            try:
                item[key] = int(self.options[key].get())
            except ValueError as error:
                raise ValueError("Parallelität und Wartezeiten müssen ganze Zahlen sein.") from error
        return item

    def ssh_targets(self):
        targets = {"targets": [{**target, "user": user.get().strip(), "checks": []}
                               for target, (user, _checks) in zip(self.template["targets"], self.rows)]}
        if not targets["targets"]:
            raise ValueError("Mindestens einen Server hinzufügen.")
        from .ssh_utils import connection_value
        for target in targets["targets"]:
            if not target["user"]:
                raise ValueError(f"Benutzer fehlt: {target['label']}")
            connection_value(target["user"], "Benutzer")
        return resolve_targets(targets, all_connections(self.app))

    @single_pending
    def check_ssh_access(self):
        from .dialogs_restart_access import RestartAccessCheck
        try:
            targets = self.ssh_targets()
        except ValueError as error:
            messagebox.showwarning("SSH-Zugang nicht geprüft", str(error), parent=self)
            return
        window = RestartAccessCheck(self, self.app, targets, len(targets))
        wait_for_window(self, window)

    @single_pending
    def install_ssh_keys(self):
        from .dialogs_restart_access import deploy_restart_keys
        try:
            targets = self.ssh_targets()
        except ValueError as error:
            messagebox.showwarning("SSH-Key nicht übertragen", str(error), parent=self)
            return
        deploy_restart_keys(self.app, self, targets)

    @single_pending
    def export_script(self):
        from .restart_export import render_restart_script

        def needs_password(variable):
            if variable._unreadable and not variable._edited:
                return bool(variable._sealed)
            return bool(variable.get())

        try:
            template = validate_template(self.collect_settings(), runnable=True)
            targets = resolve_targets(template, all_connections(self.app))
            per_connection = template["password_per_connection"]
            script = render_restart_script(
                template, targets,
                common_password_required=not per_connection and needs_password(self.common_password),
                target_passwords_required=[per_connection and needs_password(field) for field in self.password_fields],
            )
        except (OSError, ValueError, SyntaxError) as error:
            messagebox.showwarning("Skript konnte nicht erstellt werden", str(error), parent=self)
            return
        self.wait_window(RestartScriptPreview(self, template["name"], script))

    @single_pending
    def check_status(self):
        if not self.save():
            return
        try:
            template = validate_template(self.template, runnable=True)
            targets = resolve_targets(template, all_connections(self.app))
            from .service_status import run_service_status
            run_service_status(self.app, template["name"], targets, max_parallel=0)
        except ValueError as error:
            messagebox.showwarning("Dienststatus nicht gestartet", str(error), parent=self)

    def remove_target(self, index):
        self.template["targets"].pop(index)
        self.rows.pop(index)
        self.password_fields.pop(index).set("")
        self.password_widgets.pop(index)
        self.target_table.remove(index)
        for number, row in enumerate(self.target_table.rows[index:], index + 1):
            row.server_name.configure(text=f"{number}. {row.server_label}")

    def pick(self):
        keys = {target["key"] for target in self.template["targets"]}
        picker = ConnectionPicker(self, self.app, keys)
        if wait_for_window(self, picker):
            return picker.result

    @single_pending
    def add_targets(self):
        table = self.target_table
        selected = self.pick()
        if not selected or not owner_alive(table.canvas) or table is not self.target_table:
            return
        current = {session.key: [] for session in selected}
        for session in all_connections(self.app):
            if session.key in current:
                current[session.key].append(session)
        if any(current[session.key] != [session] for session in selected):
            messagebox.showwarning("Serverauswahl aktualisieren",
                                   "Eine ausgewählte Verbindung wurde geändert, verschoben oder gelöscht. "
                                   "Bitte Server erneut auswählen.", parent=self)
            return
        known = {target["key"] for target in self.template["targets"]}
        targets = [target for target in new_template(selected)["targets"] if target["key"] not in known]
        if targets:
            self.template["targets"].extend(targets)
            self.append_target_rows(targets)

    def _wildfly_target(self, row, connections):
        from .dialogs_wildfly_discovery import DiscoveryTarget
        from .ssh_utils import connection_value
        if row not in self.target_table.rows or not owner_alive(row):
            raise ValueError("Ein Server wurde aus dem Entwurf entfernt. Bitte die Suche erneut starten.")
        index = self.target_table.rows.index(row)
        user = self.rows[index][0].get().strip()
        target = self.template["targets"][index]
        if not user:
            raise ValueError(f"SSH-Benutzer fehlt: {target['label']}.")
        connection_value(user, "SSH-Benutzer")
        [resolved] = resolve_targets({"targets": [{**target, "user": user, "checks": []}]}, connections)
        session = resolved[0]
        fingerprint = tuple(target_fingerprint([resolved])[0][:-1])
        return DiscoveryTarget(row, session, user, fingerprint)

    @single_pending
    def discover_wildfly(self):
        from .dialogs_wildfly_discovery import WildFlyDiscoveryDialog

        targets = []
        unavailable = []
        table = self.target_table
        connections = all_connections(self.app)
        for row in table.rows:
            try:
                targets.append(self._wildfly_target(row, connections))
            except ValueError:
                unavailable.append(row.server_label)
        if not targets:
            messagebox.showwarning("WildFly erkennen", "Füge zuerst Server mit einem gültigen SSH-Benutzer hinzu.", parent=self)
            return

        def validate(targets):
            if not owner_alive(table.canvas) or table is not self.target_table:
                raise ValueError("Der Entwurf wurde gewechselt. Bitte WildFly-Erkennung erneut öffnen.")
            connections = all_connections(self.app)
            for target in targets:
                if self._wildfly_target(target.row, connections).fingerprint != target.fingerprint:
                    raise ValueError("SSH-Ziel oder Benutzer wurde geändert. Bitte WildFly-Erkennung erneut öffnen.")

        def apply(choices):
            validate([target for target, _ in choices])
            pending = []
            seen = set()
            from .wildfly_deployments import fill_missing_wildfly_inventory, validate_wildfly_settings

            for target, finding in choices:
                key = (target.row, finding.unit)
                if key in seen:
                    raise ValueError("Bitte je Server und Dienst nur einen WildFly-Treffer übernehmen.")
                seen.add(key)
                index = table.rows.index(target.row)
                checks = self.rows[index][1]
                existing = next((c for c in checks.values() if c["unit"] == finding.unit), None)
                settings = validate_wildfly_settings(finding.settings)
                if existing:
                    try:
                        if existing["expected"] != "active":
                            raise ValueError
                        if "wildfly" in existing:
                            settings = fill_missing_wildfly_inventory(existing["wildfly"], settings)
                    except ValueError:
                        raise ValueError(f"{target.session.display_name}: {finding.unit} ist bereits konfiguriert. "
                                         "Bestehende Einstellungen bleiben unverändert.") from None
                pending.append((checks, finding.unit, settings, existing is not None))

            for checks, unit, settings, exists in pending:
                if exists:
                    checks._show_editor(True)
                    field = next(field for field in checks.fields if field[1].get() == unit)
                    checks.set_wildfly(field, settings)
                else:
                    checks.add(unit, wildfly=settings)

        def key_setup(owner, chosen, login, revalidate):
            from .actions_remote import deploy_ssh_key

            sessions = {target.session.key: target.session for target in chosen}
            deploy_ssh_key(self.app, list(sessions.values()), owner=owner, revalidate=revalidate,
                           target_users=dict.fromkeys(sessions, login))

        dialog = WildFlyDiscoveryDialog(self, targets, apply, key_setup=key_setup)
        dialog.validate_targets = validate
        if unavailable:
            names = ", ".join(unavailable[:4]) + (" …" if len(unavailable) > 4 else "")
            dialog.status.set("Nicht auswählbar (SSH-Verbindung oder Benutzer fehlt): " + names)
        wait_for_window(self, dialog)

    @single_pending
    def configure_wildfly(self, row, field):
        from .dialogs_wildfly_check import WildFlyCheckDialog
        from .mass_restart import inspect_wildfly_deployments
        from .ssh_utils import connection_value

        index = self.target_table.rows.index(row)
        user, checks = self.rows[index]
        target = self.template["targets"][index]
        field_row, unit, want = field
        unit_name = unit.get()

        def still_current():
            return owner_alive(row) and row in self.target_table.rows and field in checks.fields and want.get() == "aktiv"

        def prepare_probe(settings):
            if not still_current():
                raise ValueError("Dienst oder Vorlage wurde geändert. Bitte Einstellungen erneut öffnen.")
            username = connection_value(user.get().strip(), "Benutzer")
            [(session, _, _)] = resolve_targets({"targets": [{**target, "user": username}]}, all_connections(self.app))
            return partial(inspect_wildfly_deployments, session, username, unit_name, settings)

        dialog = WildFlyCheckDialog(self, unit_name, checks.wildfly.get(field_row), prepare_probe,
                                    status_only=self.status_only)
        if wait_for_window(self, dialog) and dialog.saved and still_current():
            checks.set_wildfly(field, dialog.result)

    @single_pending
    def browse(self, index):
        target = self.template["targets"][index]
        user, checks = self.rows[index]
        from .ssh_utils import connection_value
        try:
            requested_user = connection_value(user.get().strip(), "Benutzer")
            [(session, _, _)] = resolve_targets({"targets": [{**target, "user": requested_user}]}, all_connections(self.app))
        except ValueError as error:
            messagebox.showwarning("Servicebrowser", str(error), parent=self)
            return
        def apply(names):
            if not checks.winfo_exists() or user.get().strip() != requested_user:
                messagebox.showwarning("Dienstauswahl verworfen", "Vorlage, Server oder Benutzer wurde während der Abfrage geändert. Bitte Dienste erneut auswählen.", parent=self)
                return
            existing = {check["unit"] for check in checks.values()}
            for name in names:
                if name not in existing:
                    checks.add(name)
            self._bind_scroll(checks)
        picker = ServicePicker(self, session, requested_user, apply)
        self.wait_window(picker)

    def persist(self, library, *, reveal=()):
        from .actions_ui import persist_ui_state
        library = validate_library(library)
        store = self.app._initial_toolbar_search_texts
        old = store.get("restart_templates")
        store["restart_templates"] = deepcopy(library)
        try:
            persist_ui_state(self.app)
        except (OSError, ValueError):
            if old is None:
                store.pop("restart_templates", None)
            else:
                store["restart_templates"] = old
            raise
        self.library = library
        self.refresh_library(reveal=reveal)

    def current_library(self):
        return validate_library(deepcopy(self.app._initial_toolbar_search_texts.get("restart_templates", {"schema": 1, "items": []})))

    @single_pending
    def save(self):
        try:
            baseline = deepcopy(self.original)
            library = self.current_library()
            if self.original is not None:
                current = next((i for i in library["items"] if i["id"] == self.original["id"]), None)
                if current != self.original:
                    raise ValueError("Vorlage wurde in einem anderen Fenster geändert oder gelöscht. Bitte unter Vorlagen erneut öffnen; lokale Änderungen zuvor bei Bedarf separat übernehmen.")
            item = validate_template(self.collect())
            editor_item = deepcopy(item)
            if item == self.original:
                return True
            if self.original is not None:
                choice = SaveTemplateChoice(self, item["name"])
                self.wait_window(choice)
                if choice.result is None:
                    return False
                mode, name = choice.result
                if mode == "new":
                    item["id"], item["name"] = uuid.uuid4().hex, name
            # The save-choice window does not block any other manager. Merge
            # against the current library only after that question has closed.
            if not self.winfo_exists():
                return False
            if self.original != baseline or validate_template(self.collect()) != editor_item:
                raise ValueError("Der Editor wurde während der Speicherauswahl geändert. Bitte die aktuelle Vorlage erneut speichern.")
            library = self.current_library()
            if self.original is not None:
                current = next((i for i in library["items"] if i["id"] == self.original["id"]), None)
                if current != self.original:
                    raise ValueError("Vorlage wurde in einem anderen Fenster geändert oder gelöscht. Bitte unter Vorlagen erneut öffnen.")
            library["items"] = [i for i in library["items"] if i["id"] != item["id"]] + [item]
            self.persist(library)
            self.template = deepcopy(next(i for i in self.library["items"] if i["id"] == item["id"]))
            self.original = deepcopy(self.template)
            self.name.set(self.template["name"])
            self.status.set("Vorlage gespeichert.")
            return True
        except (ValueError, OSError) as error:
            messagebox.showerror("Vorlage nicht gespeichert", str(error), parent=self)
            return False

    @single_pending
    def delete_template(self):
        selected = self.selected_templates()
        if len(selected) != 1:
            return
        try:
            baseline = deepcopy(next((i for i in self.current_library()["items"] if i["id"] == selected[0]), None))
            if baseline is None or not messagebox.askyesno("Vorlage löschen", "Diese Neustart-Vorlage wirklich löschen?", parent=self):
                return
            if not self.winfo_exists():
                return
            library = self.current_library()
            current = next((i for i in library["items"] if i["id"] == selected[0]), None)
            if self.list.selection() != selected or current != baseline:
                raise ValueError("Auswahl oder Vorlage wurde während der Rückfrage geändert. Bitte erneut öffnen.")
            library["items"] = [i for i in library["items"] if i["id"] != selected[0]]
            self.persist(library)
            if self.template and self.template["id"] == selected[0]:
                self.template = self.original = None
                self.clear_passwords()
                for child in self.editor.winfo_children():
                    child.destroy()
        except (ValueError, OSError) as error:
            messagebox.showerror("Löschen fehlgeschlagen", str(error), parent=self)

    @single_pending
    def preview(self):
        try:
            template = validate_template(self.collect(), runnable=True)
            targets = resolve_targets(template, all_connections(self.app))
            from .mass_restart import duplicate_restart_targets
            duplicate_restart_targets(targets)
            if not template.get("password_per_connection", False):
                unseal(template.get("password_protected", ""))
            fingerprint = target_fingerprint(targets)
        except ValueError as error:
            messagebox.showwarning("Vorlage prüfen", str(error), parent=self)
            return
        original = deepcopy(self.original)
        table = self.target_table

        def verify_current():
            if not owner_alive(self) or self.target_table is not table:
                raise ValueError("Vorlage gewechselt. Bitte Plan erneut öffnen.")
            if original is not None:
                current = next((item for item in self.current_library()["items"] if item["id"] == original["id"]), None)
                if current != self.original:
                    raise ValueError("Gespeicherte Vorlage wurde extern geändert. Bitte erneut öffnen und prüfen.")
            if validate_template(self.collect(), runnable=True) != template:
                raise ValueError("Plan wurde geändert. Bitte erneut öffnen und prüfen.")
            resolved = resolve_targets(template, all_connections(self.app))
            if target_fingerprint(resolved) != fingerprint:
                raise ValueError("Verbindungsdaten haben sich geändert. Bitte Plan erneut öffnen und prüfen.")
            return resolved

        preview = RestartPreview(self, template, targets, verify_current=verify_current)
        if not wait_for_window(self, preview) or preview.result is None:
            return
        (password, approved), preview.result = preview.result, None

        def reopen_plan():
            if (not owner_alive(self) or self.target_table is not table
                    or not self.template or self.template["id"] != template["id"]):
                return False
            self.preview()
            return True

        try:
            current = verify_current()
            from .actions_restart_templates import run_template
            run_template(self.app, template, current, password, approved=approved, reopen_plan=reopen_plan)
        except ValueError as error:
            messagebox.showwarning("Neustart nicht gestartet", str(error), parent=self)
        finally:
            password = ""
