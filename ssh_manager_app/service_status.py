"""One-shot, read-only status checks using the shared restart-template targets."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import queue
import threading
import tkinter as tk
from .window_policy import AppWindow
from tkinter import ttk

from .mass_restart import RestartCancelled, inspect_wildfly_deployments
from .restart_runtime import probe_unit
from .result_table import ResultTableTools
from .themes import appearance_accent, palette_for_theme
from .ui_components import fit_window_to_parent


@dataclass(frozen=True)
class ServiceStatus:
    actual: str
    outcome: str
    detail: str = ""


def check_unit(session, user, check, *, cancel=None):
    if "wildfly" in check:
        try:
            outcome, actual, detail = inspect_wildfly_deployments(
                session, user, check["unit"], check["wildfly"], cancel if cancel is not None else threading.Event(),
            )
        except RestartCancelled:
            return ServiceStatus("nicht geprüft", "Nicht geprüft", "Prüfung abgebrochen")
        return ServiceStatus(actual, {"ok": "Soll erfüllt", "mismatch": "Abweichung", "error": "Fehler"}[outcome], detail)
    kind, state = probe_unit(session, user, check["unit"])
    if kind != "state":
        actual = "nicht vorhanden" if state == "Dienst nicht vorhanden" else "nicht geprüft"
        return ServiceStatus(actual, "Fehler", state)
    matches = state == check["expected"]
    return ServiceStatus(state, "Soll erfüllt" if matches else "Abweichung")


def _cell_summary(text, limit=72):
    """Fit the first useful line in a Treeview cell; keep the original elsewhere."""
    line = next((line for raw in text.splitlines() if (line := " ".join(raw.split()))), "")
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


class _DetailTools(ResultTableTools):
    """Keep clipboard/export behavior but present readable details on selection."""

    def __init__(self, owner, tree, parent, error_rows, row_values):
        super().__init__(owner, tree, parent, error_rows, row_values=row_values)
        section = ttk.Frame(parent)
        section.pack(fill="x", pady=(5, 0), before=self.text)
        self.text.pack_forget()
        scroll = ttk.Scrollbar(section, orient="vertical", command=self.text.yview)
        scroll.pack(side="right", fill="y")
        self.text.configure(height=6, padx=8, pady=5, yscrollcommand=scroll.set)
        self.text.pack(in_=section, side="left", fill="both", expand=True)
        self.text.lift(section)  # The text is a sibling created before its packing container.
        self.show_selection()

    def snapshot(self, mode):
        headers, rows = super().snapshot(mode)
        headers[-1] = "Details"
        return headers, rows

    def show_selection(self, _event=None):
        _, rows = self.snapshot("selection")
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        if not rows:
            self.text.insert("1.0", "Wähle eine Zeile, um die vollständigen Prüfdetails zu sehen.")
        for index, (host, user, unit, expected, actual, outcome, detail) in enumerate(rows):
            if index:
                self.text.insert("end", "\n\n")
            self.text.insert("end", f"{host}\n{unit} · {outcome}\nSoll: {expected}   Ist: {actual}   Benutzer: {user}")
            if detail:
                self.text.insert("end", "\n\n" + detail)
        self.text.configure(state="disabled")


class _TaskProgress(tk.Canvas):
    """One thin, theme-aware track, shown only while checks are pending."""

    def __init__(self, parent, appearance):
        self.appearance = appearance
        self.fraction = 0.0
        super().__init__(parent, height=8, borderwidth=0, highlightthickness=0)
        self.bind("<Configure>", self._draw)
        self.bind("<<ThemeChanged>>", self._draw, add="+")

    def set(self, completed, total):
        self.fraction = completed / total if total else 0
        self._draw()

    def _draw(self, _event=None):
        palette = palette_for_theme(getattr(self.appearance, "theme", "default"))
        self.configure(background=palette.bg)
        self.delete("all")
        width = self.winfo_width()
        if width <= 8:
            return
        self.create_line(4, 4, width - 4, 4, width=4, capstyle="round", fill=palette.surface_alt)
        if self.fraction:
            end = 4 + max(1, round((width - 8) * self.fraction))
            self.create_line(4, 4, end, 4, width=4, capstyle="round", fill=appearance_accent(self.appearance))


class ServiceStatusDialog(AppWindow):
    def __init__(self, app, name, targets, max_parallel=0):
        super().__init__(app)
        self.title("Massendienststatus · " + name)
        self.cancel = threading.Event()
        self.finished = False
        self.full_rows, self.outcomes = {}, {}
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        header = ttk.Frame(self, padding=14)
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text="Dienststatus", style="DialogTitle.TLabel").pack(anchor="w")
        self.summary = tk.StringVar(value="Dienststatus wird geprüft …")
        summary_label = ttk.Label(header, textvariable=self.summary)
        summary_label.pack(anchor="w", pady=(4, 0))
        parallel_text = f"maximal {max_parallel} Server gleichzeitig" if max_parallel else "alle Server parallel"
        hint = ttk.Label(header, text=f"Lesende Prüfung · {parallel_text} · Dienste werden nicht verändert",
                         style="Muted.TLabel")
        hint.pack(anchor="w", pady=(2, 0))

        def wrap_header(event):
            for label in (summary_label, hint):
                label.configure(wraplength=max(200, event.width - 28))

        header.bind("<Configure>", wrap_header)
        appearance = getattr(getattr(app, "settings", None), "appearance", None)
        self.progress = _TaskProgress(header, appearance)
        self.progress.pack(fill="x", pady=(5, 0))
        body = ttk.Frame(self, padding=(14, 0, 14, 6))
        body.grid(row=1, column=0, sticky="nsew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        columns = ("host", "user", "unit", "expected", "actual", "outcome", "detail")
        self.tree = ttk.Treeview(body, columns=columns, show="headings", height=8)
        for col, title, width, minimum in zip(
            columns, ("Server", "Benutzer", "Dienst", "Soll", "Ist", "Ergebnis", "Kurzinfo"),
            (292, 100, 194, 66, 94, 123, 194), (230, 82, 155, 60, 72, 100, 120), strict=True,
        ):
            self.tree.heading(col, text=title, anchor="w")
            self.tree.column(col, width=width, minwidth=minimum, anchor="w",
                             stretch=col in {"host", "unit", "detail"})
        self.tree.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(body, orient="horizontal", command=self.tree.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.jobs = []
        for session, user, checks in targets:
            rows = []
            for check in checks or [None]:
                values = (user, check["unit"] if check else "-", check["expected"] if check else "-",
                          "-", "Noch nicht geprüft", "")
                row = self.tree.insert("", "end", values=(_cell_summary(session.display_name), *values))
                self.full_rows[row] = (f"{session.display_name} ({session.hostname}:{session.port})", *values)
                rows.append((row, check))
            self.jobs.append((session, user, rows))
        tools = ttk.Frame(body)
        tools.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.table_tools = _DetailTools(self, self.tree, tools,
            lambda: [row for row, result in self.outcomes.items() if result in ("Fehler", "Abweichung")],
            row_values=lambda row: self.full_rows[row])
        footer = ttk.Frame(self, padding=(14, 4, 14, 12))
        footer.grid(row=2, column=0, sticky="ew")
        self.stop = ttk.Button(footer, text="Prüfung abbrechen", command=self.stop_checks)
        self.stop.pack(side="right")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _: self.close())
        fit_window_to_parent(self, app, 1150, 600, min_width=700, min_height=535)

    def update_row(self, row, result):
        values = list(self.full_rows[row])
        values[4:] = [result.actual, result.outcome, result.detail]
        self.full_rows[row] = tuple(values)
        self.outcomes[row] = result.outcome
        shown = list(self.tree.item(row, "values"))
        shown[4:] = [_cell_summary(result.actual), result.outcome, _cell_summary(result.detail)]
        self.tree.item(row, values=shown)
        self.progress.set(len(self.outcomes), len(self.full_rows))
        self.summary.set(f"{len(self.outcomes)} von {len(self.full_rows)} Prüfungen abgeschlossen")
        if row in self.tree.selection():
            self.table_tools.show_selection()

    def finish(self):
        self.finished = True
        self.progress.pack_forget()
        results = list(self.outcomes.values())
        self.summary.set(f"Abgeschlossen: {results.count('Soll erfüllt')} Soll erfüllt · "
                         f"{results.count('Abweichung')} Abweichungen · {results.count('Fehler')} Fehler · "
                         f"{results.count('Nicht geprüft')} nicht geprüft")
        self.stop.configure(text="Schließen", state="normal", command=self.close)

    def stop_checks(self):
        self.cancel.set()
        self.stop.configure(state="disabled", text="Laufende Abfragen werden beendet …")

    def close(self):
        self.cancel.set()
        self.destroy()


def run_service_status(app, name, targets, *, max_parallel=0):
    """Read systemd and optional WildFly states once, without reboot or sudo."""
    from .parallelism import worker_count
    window = ServiceStatusDialog(app, name, targets, max_parallel)
    reports = queue.Queue()
    cancel = window.cancel
    jobs = ([(session, user, [row]) for session, user, rows in window.jobs for row in rows]
            if not max_parallel else list(window.jobs))
    workers = worker_count(len(jobs), max_parallel)
    def work(job):
        session, user, rows = job
        for row, check in rows:
            if cancel.is_set():
                result = ServiceStatus("nicht geprüft", "Nicht geprüft", "Prüfung abgebrochen")
            elif check is None:
                result = ServiceStatus("—", "Nicht geprüft", "Keine Dienste hinterlegt")
            else:
                try:
                    result = check_unit(session, user, check, cancel=cancel)
                except Exception as error:
                    from .errors import record_failure
                    record_failure(error)
                    result = ServiceStatus("nicht geprüft", "Fehler", "Dienststatus konnte nicht gelesen werden")
            reports.put((row, result))
    def coordinate():
        try:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="service-status") as executor:
                futures = [executor.submit(work, job) for job in jobs]
                for future in futures:
                    future.result()
        except Exception as error:
            from .errors import record_failure
            record_failure(error)
        finally:
            reports.put(None)
    def pump():
        if not window.winfo_exists():
            cancel.set()
            return
        while True:
            try:
                event = reports.get_nowait()
            except queue.Empty:
                break
            if event is None:
                for row in window.full_rows.keys() - window.outcomes.keys():
                    window.update_row(row, ServiceStatus("nicht geprüft", "Fehler", "Hintergrundprüfung konnte nicht ausgeführt werden"))
                window.finish()
                return
            window.update_row(*event)
        window.after(50, pump)
    try:
        threading.Thread(target=coordinate, daemon=True).start()
    except (RuntimeError, OSError):
        reports.put(None)
    pump()
    return window
