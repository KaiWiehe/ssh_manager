from __future__ import annotations

from datetime import datetime
import threading
import tkinter as tk
from .window_policy import AppWindow
from tkinter import font, scrolledtext, ttk
from .window_policy import messagebox

from .secret_scripts import clear_password_fields
from .models import Session
from .ui_components import install_context_help, build_dialog_header, fit_window_to_parent


class ServerRestartDialog(AppWindow):
    """Collects the shared options for a distributed server restart."""

    def __init__(self, parent: tk.Tk, session_users: list[tuple[Session, str]]):
        super().__init__(parent)
        install_context_help(self, "server")
        self.title("Server neu starten")
        self.geometry("720x570")
        self.minsize(640, 500)
        self.result: dict | None = None
        self._password_var = tk.StringVar()
        self._show_password_var = tk.BooleanVar(value=False)
        self._service_var = tk.StringVar()
        self._timeout_var = tk.StringVar(value="5")
        self._limit_var = tk.BooleanVar(value=False)
        self._parallel_var = tk.StringVar(value="8")
        self._target_count = len(session_users)
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self._build(session_users)
        self._center_on_parent(parent)
        self.bind("<Escape>", lambda _event: self._on_cancel())

    def _build(self, session_users: list[tuple[Session, str]]) -> None:
        buttons = ttk.Frame(self, padding=(20, 8, 20, 14))
        buttons.pack(side="bottom", fill="x")
        form = ttk.Frame(self)
        form.pack(fill="both", expand=True)
        self._form_canvas = tk.Canvas(form, highlightthickness=0)
        scrollbar = ttk.Scrollbar(form, orient="vertical", command=self._form_canvas.yview)
        self._form_canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self._form_canvas.pack(side="left", fill="both", expand=True)
        frame = ttk.Frame(self._form_canvas, padding=20)
        window = self._form_canvas.create_window((0, 0), window=frame, anchor="nw")
        frame.bind("<Configure>", lambda _event: self._form_canvas.configure(scrollregion=self._form_canvas.bbox("all")))
        self._form_canvas.bind("<Configure>", lambda event: self._form_canvas.itemconfigure(window, width=event.width))
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)

        build_dialog_header(
            frame,
            f"{len(session_users)} Server parallel neu starten?",
            "Optionen prüfen, bevor der Neustart auf allen ausgewählten Hosts ausgelöst wird.",
        )
        ttk.Label(
            frame,
            text=f"Achtung: {len(session_users)} Server ausgewählt. Bereits ausgelöste Neustarts können nicht rückgängig gemacht werden.",
            style="Warning.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(0, 12))

        hosts = ttk.LabelFrame(frame, text="Server", padding=8)
        hosts.grid(row=2, column=0, sticky="nsew", pady=(0, 12))
        hosts.columnconfigure(0, weight=1)
        hosts.rowconfigure(0, weight=1)
        hosts_text = scrolledtext.ScrolledText(hosts, wrap="word", height=9)
        self._hosts_text = hosts_text
        hosts_text.grid(row=0, column=0, sticky="nsew")
        hosts_text.insert(
            "1.0",
            "\n".join(
                f"- {session.display_name} ({session.hostname})  Benutzer: {user}"
                for session, user in session_users
            ),
        )
        hosts_text.configure(state="disabled")

        options = ttk.LabelFrame(frame, text="Neustart und Prüfung", padding=10)
        options.grid(row=3, column=0, sticky="ew")
        options.columnconfigure(1, weight=1)

        ttk.Label(options, text="sudo-Passwort:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=5)
        self._password_entry = ttk.Entry(options, textvariable=self._password_var, show="•")
        self._password_entry.grid(row=0, column=1, sticky="ew", pady=5)
        ttk.Checkbutton(
            options,
            text="anzeigen",
            variable=self._show_password_var,
            command=self._toggle_password,
        ).grid(row=0, column=2, sticky="w", padx=(8, 0), pady=5)

        ttk.Label(options, text="systemd-Unit (optional):").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Entry(options, textvariable=self._service_var).grid(row=1, column=1, columnspan=2, sticky="ew", pady=5)
        ttk.Label(
            options,
            text="Leer lassen, um nur Neustart und SSH-Rückkehr zu prüfen; Beispiel: wildfly.service",
            style="Muted.TLabel",
        ).grid(row=2, column=1, columnspan=2, sticky="w", pady=(0, 5))

        ttk.Label(options, text="Maximale Wartezeit:").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=5)
        timeout = ttk.Spinbox(options, from_=1, to=60, textvariable=self._timeout_var, width=7)
        timeout.grid(row=3, column=1, sticky="w", pady=5)
        ttk.Label(options, text="Minuten").grid(row=3, column=1, sticky="w", padx=(72, 0), pady=5)
        ttk.Label(
            options,
            text="Das Passwort wird nur für diesen Lauf verwendet und nicht gespeichert.",
            style="Muted.TLabel",
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Checkbutton(options, text="Gleichzeitige Neustarts begrenzen", variable=self._limit_var,
                        command=self._toggle_limit).grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self._parallel_entry = ttk.Spinbox(options, from_=1, to=max(1, self._target_count), textvariable=self._parallel_var, width=6, state="disabled")
        self._parallel_entry.grid(row=5, column=2, sticky="w", pady=(8, 0))
        ttk.Label(options, text="Ohne Begrenzung: alle gleichzeitig. Mit Begrenzung startet der nächste Host erst nach Abschluss der Prüfung eines Hosts.",
                  style="Muted.TLabel", wraplength=560).grid(row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))

        ttk.Button(buttons, text="Server neu starten", command=self._on_ok, width=20, style="Danger.TButton").pack(side="right")
        ttk.Button(buttons, text="Abbrechen", command=self._on_cancel, width=12).pack(side="right", padx=(0, 8))
        self._bind_form_scroll(frame)
        self._password_entry.focus()

    def _bind_form_scroll(self, widget):
        if not isinstance(widget, (tk.Text, ttk.Spinbox)):
            widget.bind("<MouseWheel>", self._scroll_form, add="+")
        for child in widget.winfo_children():
            self._bind_form_scroll(child)

    def _scroll_form(self, event):
        if event.delta:
            self._form_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def _toggle_password(self) -> None:
        self._password_entry.configure(show="" if self._show_password_var.get() else "•")

    def _toggle_limit(self) -> None:
        self._parallel_entry.configure(state="normal" if self._limit_var.get() else "disabled")
        if self._limit_var.get():
            self._parallel_var.set(str(min(8, self._target_count)))

    def _on_ok(self) -> None:
        try:
            timeout_minutes = int(self._timeout_var.get().strip())
        except ValueError:
            messagebox.showwarning("Server neu starten", "Die Wartezeit muss eine ganze Zahl zwischen 1 und 60 sein.", parent=self)
            return
        if not 1 <= timeout_minutes <= 60:
            messagebox.showwarning("Server neu starten", "Die Wartezeit muss zwischen 1 und 60 Minuten liegen.", parent=self)
            return
        service = self._service_var.get().strip()
        if any(character in service for character in ("\n", "\r", "\x00")):
            messagebox.showwarning("Server neu starten", "Die systemd-Unit enthält ungültige Zeichen.", parent=self)
            return
        max_parallel = 0
        if getattr(self, "_limit_var", None) is not None and self._limit_var.get():
            try:
                max_parallel = int(self._parallel_var.get())
                if not 1 <= max_parallel <= self._target_count:
                    raise ValueError
            except ValueError:
                messagebox.showwarning("Server neu starten", "Die Anzahl paralleler Neustarts muss zwischen 1 und der Hostanzahl liegen.", parent=self)
                return
        if getattr(self, "_target_count", 0) > 5:
            mode = f"höchstens {max_parallel} gleichzeitig" if max_parallel else "alle gleichzeitig"
            if not messagebox.askyesno("Viele Server neu starten", f"{self._target_count} Server werden neu gestartet ({mode}).\n\nNeustarts jetzt auslösen?", parent=self, icon="warning"):
                return
        self.result = {
            "sudo_password": self._password_var.get(),
            "service": service,
            "timeout_seconds": timeout_minutes * 60,
        }
        self.result["max_parallel"] = max_parallel
        clear_password_fields(self)
        self.destroy()

    def _on_cancel(self) -> None:
        self.result = None
        clear_password_fields(self)
        self.destroy()

    def _center_on_parent(self, parent: tk.Tk) -> None:
        fit_window_to_parent(self, parent, 720, 570, min_width=580, min_height=440)


class ServerRestartProgressDialog(AppWindow):
    """Displays live status for all parallel restart workers."""

    TERMINAL_STATES = {"online", "error", "timeout", "stopped", "not_started"}
    STATUS_LABELS = {
        "pending": "… Wartet",
        "preflight": "… Vorprüfung",
        "restarting": "… Wird neu gestartet",
        "waiting_down": "… Warte auf Herunterfahren",
        "waiting_ssh": "… Warte auf SSH",
        "waiting_service": "… Warte auf Service",
        "online": "✓ Online",
        "error": "✗ Fehler",
        "timeout": "✗ Zeitüberschreitung",
        "stopped": "■ Überwachung gestoppt",
        "not_started": "■ Nicht gestartet",
    }

    def __init__(self, parent: tk.Tk, session_users: list[tuple[Session, str]], service: str):
        super().__init__(parent)
        self.title("Server werden neu gestartet")
        self.geometry("860x480")
        self.minsize(720, 380)
        self._cancel_event = threading.Event()
        self._finished = False
        self._service = service
        self._rows: dict[str, str] = {}
        self._full_rows: dict[str, tuple] = {}
        self._states = {session.key: "pending" for session, _user in session_users}
        # Results are a separate work window: do not grab input or force them
        # above the main window when the user returns to other connections.
        self.protocol("WM_DELETE_WINDOW", self._on_stop)
        self._build(session_users)
        self._center_on_parent(parent)
        self.bind("<Escape>", lambda _event: self._on_stop())

    @property
    def cancel_event(self) -> threading.Event:
        return self._cancel_event

    @property
    def cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def _build(self, session_users: list[tuple[Session, str]]) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        header = ttk.Frame(self, padding=(14, 14, 14, 8))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        self._summary_var = tk.StringVar(value=f"Neustart läuft… 0 von {len(session_users)} abgeschlossen")
        self._summary_label = ttk.Label(header, textvariable=self._summary_var, style="DialogTitle.TLabel", justify="left")
        self._summary_label.grid(row=0, column=0, sticky="w")
        hint = "Nach SSH wird zusätzlich geprüft: " + self._service if self._service else "Nach dem Neustart wird die SSH-Rückkehr geprüft."
        self._hint = ttk.Label(header, text=hint, style="Muted.TLabel")
        self._hint.grid(row=1, column=0, sticky="w", pady=(3, 8))
        self._progress = ttk.Progressbar(header, mode="indeterminate")
        self._progress.grid(row=2, column=0, sticky="ew")
        self._progress.start(12)

        table_frame = ttk.Frame(self, padding=(14, 0, 14, 8))
        table_frame.grid(row=1, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        self._tree = ttk.Treeview(table_frame, columns=("host", "user", "status", "detail"), show="headings", selectmode="extended")
        self._tree.heading("host", text="Server", anchor="w")
        self._tree.heading("user", text="Benutzer", anchor="w")
        self._tree.column("user", width=100, minwidth=70, anchor="w")
        self._tree.heading("status", text="Status", anchor="w")
        self._tree.heading("detail", text="Details", anchor="w")
        self._tree.column("host", width=210, minwidth=140, anchor="w")
        self._tree.column("status", width=210, minwidth=170, anchor="w")
        self._tree.column("detail", width=390, minwidth=220, anchor="w")
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scrollbar.set)
        self._tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(table_frame, orient="horizontal", command=self._tree.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self._tree.configure(xscrollcommand=horizontal.set)
        for session, _user in session_users:
            host_label = f"{session.display_name} ({session.hostname})"
            item_id = self._tree.insert("", "end", values=(host_label, _user, self.STATUS_LABELS["pending"], ""))
            self._rows[session.key] = item_id
            self._full_rows[item_id] = (host_label, _user, self.STATUS_LABELS["pending"], "")

        tools_frame = ttk.Frame(table_frame)
        tools_frame.grid(row=2, column=0, columnspan=2, sticky="ew")
        from .result_table import ResultTableTools
        self._table_tools = ResultTableTools(self, self._tree, tools_frame,
            lambda: [self._rows[key] for key, state in self._states.items() if state in {"error", "timeout"}],
            row_values=lambda row: self._full_rows[row])

        footer = ttk.Frame(self, padding=(14, 4, 14, 14))
        footer.grid(row=2, column=0, sticky="ew")
        self._stop_button = ttk.Button(footer, text="Überwachung stoppen", command=self._on_stop, width=22, style="Danger.TButton")
        self._stop_button.pack(side="right")

    def update_host(self, session_key: str, state: str, detail: str = "") -> None:
        item_id = self._rows.get(session_key)
        if item_id is None:
            return
        self._states[session_key] = state
        values = list(self._tree.item(item_id, "values"))
        values[2] = self.STATUS_LABELS.get(state, state)
        values[3] = detail
        self._full_rows[item_id] = tuple(values)
        values[3] = " · ".join(detail.splitlines())
        self._tree.item(item_id, values=values)
        if item_id in self._tree.selection():
            self._table_tools.show_selection()
        completed = sum(state in self.TERMINAL_STATES for state in self._states.values())
        self._summary_var.set(f"Neustart läuft… {completed} von {len(self._states)} abgeschlossen")

    def finish(self) -> None:
        self._finished = True
        try:
            self._progress.stop()
        except tk.TclError:
            pass
        online = sum(state == "online" for state in self._states.values())
        failed = sum(state in {"error", "timeout"} for state in self._states.values())
        stopped = sum(state == "stopped" for state in self._states.values())
        not_started = sum(state == "not_started" for state in self._states.values())
        parts = [f"{online} online"]
        if failed:
            parts.append(f"{failed} fehlgeschlagen")
        if stopped:
            parts.append(f"{stopped} nicht weiter überwacht")
        if not_started:
            parts.append(f"{not_started} nicht gestartet")
        self._summary_var.set("Abgeschlossen: " + ", ".join(parts))
        self._stop_button.configure(text="Schließen", command=self.destroy, style="Accent.TButton")
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def offer_ssh_key_install(self, command) -> None:
        ttk.Button(self._stop_button.master, text="SSH-Key für abgelehnte Ziele…",
                   command=command).pack(side="left")

    def _on_stop(self) -> None:
        if self._finished:
            clear_password_fields(self)
            self.destroy()
            return
        if self._cancel_event.is_set():
            return
        confirmed = messagebox.askyesno(
            "Überwachung stoppen",
            "Die lokale Überwachung wird beendet. Noch wartende Server werden nicht neu gestartet. Bereits ausgelöste Server-Neustarts laufen weiter.\n\nÜberwachung wirklich stoppen?",
            parent=self,
        )
        if confirmed:
            self._cancel_event.set()
            self._stop_button.configure(state="disabled", text="Überwachung wird beendet…")

    def _center_on_parent(self, parent: tk.Tk) -> None:
        fit_window_to_parent(self, parent, 1020, 650, min_width=680, min_height=420)


class MassRestartProgressDialog(ServerRestartProgressDialog):
    """Keep admission, boot evidence and service results visible independently."""

    def __init__(self, parent, name, targets):
        super().__init__(parent, [(session, user) for session, user, _ in targets], "")
        self.title("Massen-Neustart · " + name)
        self._name = name
        self._targets = targets
        self._started_at = datetime.now().astimezone()
        self._results = {}
        self._rechecks = {}
        self._summary_var.set("Start wird erneut geprüft · 0 Neustarts ausgelöst")
        self._summary_label.grid_configure(sticky="ew")
        self._summary_label.bind("<Configure>", lambda event: self._summary_label.configure(wraplength=event.width), add="+")
        self._hint.configure(text="Nachweis je Server: Neustartanforderung, neuer Boot und konfigurierte Sollzustände.")
        self._stop_button.configure(text="Überwachung beenden")
        columns = (
            ("host", "Server", 150), ("user", "Benutzer", 80), ("status", "Status", 125), ("detail", "Details", 180),
            ("request", "Anforderung", 100), ("boot", "Boot / SSH", 95),
            ("services", "Dienste", 100), ("wildfly", "WildFly", 100),
        )
        self._tree["columns"] = tuple(column for column, _, _ in columns)
        heading_font = font.Font(root=self, font=ttk.Style(self).lookup("Treeview.Heading", "font") or "TkHeadingFont")
        for column, title, width in columns:
            minimum = max(width - 20, heading_font.measure(title) + 18)
            self._tree.heading(column, text=title, anchor="w")
            self._tree.column(column, width=max(width, minimum), minwidth=minimum)
        self._tree["displaycolumns"] = ("host", "user", "status", "request", "boot", "services", "wildfly", "detail")
        for session, _, checks in targets:
            row = self._rows[session.key]
            values = (*self._full_rows[row], "Wartet", "Offen", "Offen" if checks else "Keine Prüfung",
                      "Offen" if any("wildfly" in check for check in checks) else "Keine Prüfung")
            self._full_rows[row] = values
            self._tree.item(row, values=values)
        footer = self._stop_button.master
        self._copy_button = ttk.Button(footer, text="Zusammenfassung kopieren", command=self.copy_summary)
        self._copy_button.pack(side="left")
        self._copy_button.configure(state="disabled")
        self._recheck_button = ttk.Button(footer, text="Offenen Status erneut prüfen", state="disabled")

    def set_phase(self, phase):
        if phase != "restart":
            self._summary_var.set("Start wird erneut geprüft · 0 Neustarts ausgelöst")

    def record_result(self, index, result):
        self._results[index] = result
        self._update_evidence(index)

    def show_live_evidence(self, index, request, boot):
        session, _, checks = self._targets[index]
        row = self._rows[session.key]
        values = list(self._full_rows[row])
        values[4:6] = ("Bestätigt" if request == "confirmed" else "Unklar", "Bestätigt" if boot else "Offen")
        if boot and checks:
            values[6] = "Prüft …"
            if any("wildfly" in check for check in checks):
                values[7] = "Prüft …"
        self._full_rows[row] = tuple(values)
        values[3] = " · ".join(values[3].splitlines())
        self._tree.item(row, values=values)
        if row in self._tree.selection():
            self._table_tools.show_selection()

    def show_paused_failures(self, failures):
        rows = [self._rows[self._targets[index][0].key] for index, _ in failures]
        if rows:
            self._tree.selection_set(rows)
            self._tree.see(rows[0])
            self._table_tools.open_details()

    def enable_recheck(self, command):
        self._recheck_button.configure(state="normal", command=command)
        if not self._recheck_button.winfo_manager():
            self._recheck_button.pack(side="left", padx=8)

    def disable_recheck(self):
        self._recheck_button.configure(state="disabled")

    def offer_plan_recheck(self, reopen):
        def open_plan():
            if not reopen():
                self.recheck_status("Die ursprüngliche Vorlage ist geschlossen. Bitte im Vorlageneditor erneut öffnen.")
        ttk.Button(self._stop_button.master, text="Plan erneut prüfen…", command=open_plan).pack(side="left", padx=8)

    def show_rechecks(self, results):
        self._rechecks.update(results)
        for index in results:
            self._update_evidence(index)
        self._summary_var.set(self._summary())

    def recheck_status(self, text):
        self._table_tools.status.set(text)

    def _update_evidence(self, index):
        session, _, checks = self._targets[index]
        result = self._results[index]
        latest = self._rechecks.get(index)
        live_evidence = latest if latest and latest.boot_confirmed else result
        row = self._rows[session.key]
        values = list(self._full_rows[row])
        request = {"not_started": "Nicht ausgelöst", "confirmed": "Bestätigt", "unknown": "Unklar"}[result.request_state]
        boot = "Bestätigt" if live_evidence.boot_confirmed else "Offen" if result.request_state != "not_started" else "—"
        outcomes = {"ok": "Soll erfüllt", "mismatch": "Abweichung", "open": "Offen", "": "Offen"}
        services = outcomes[live_evidence.services] if checks else "Keine Prüfung"
        wildfly = outcomes[live_evidence.deployments] if any("wildfly" in check for check in checks) else "Keine Prüfung"
        values[2] = self.STATUS_LABELS.get(result.status, result.status)
        values[3] = result.detail
        if latest:
            values[3] += "\n\nLesende Nachprüfung\n" + latest.detail
            values[2] = "✓ Nachprüfung OK" if latest.status == "online" else "Nachprüfung offen"
        values[4:] = request, boot, services, wildfly
        self._full_rows[row] = tuple(values)
        values[3] = " · ".join(values[3].splitlines())
        self._tree.item(row, values=values)
        if row in self._tree.selection():
            self._table_tools.show_selection()

    def _summary(self):
        evidence = [self._full_rows[self._rows[session.key]][4:] for session, _, _ in self._targets]
        boots = sum(boot == "Bestätigt" for _, boot, _, _ in evidence)
        services_ok = sum(services == "Soll erfüllt" for _, _, services, _ in evidence)
        deployments_ok = sum(wildfly == "Soll erfüllt" for _, _, _, wildfly in evidence)
        skipped = sum(request == "Nicht ausgelöst" for request, _, _, _ in evidence)
        open_count = sum(self._needs_clarification(index) for index in range(len(self._targets)))
        return (f"{boots} Boot bestätigt · {services_ok} Dienste erfüllt · {deployments_ok} WildFly erfüllt · "
                f"{skipped} nicht ausgelöst · {open_count} Klärung nötig")

    def finish(self):
        super().finish()
        self._progress.grid_remove()
        self._summary_var.set(self._summary())
        self._copy_button.configure(state="normal")

    def _needs_clarification(self, index):
        row = self._rows[self._targets[index][0].key]
        request, boot, services, wildfly = self._full_rows[row][4:]
        if request == "Nicht ausgelöst":
            return self._results[index].status == "error"
        latest = self._rechecks.get(index, self._results[index])
        return (request == "Unklar" or boot == "Offen" or
                any(value in ("Offen", "Abweichung") for value in (services, wildfly)) or
                latest.status != "online")

    def copy_summary(self):
        lines = [f"Massen-Neustart · {self._name} · {self._started_at:%d.%m.%Y %H:%M %Z}",
                 f"{len(self._targets)} Server · {self._summary()}"]
        for index, (session, user, _) in enumerate(self._targets):
            _, _, status, detail, request, boot, services, wildfly = self._full_rows[self._rows[session.key]]
            if request == "Nicht ausgelöst" or self._needs_clarification(index):
                lines.append(f"{session.display_name} ({user}) · {status} · Anforderung {request} · Boot {boot}\n{detail}")
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        self._table_tools.status.set("Zusammenfassung kopiert.")
