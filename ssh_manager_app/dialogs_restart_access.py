"""Restart-template import preview and read-only SSH access checks."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from .ssh_failures import SSH_AUTHENTICATION_HELP
from .ui_components import fit_window_to_parent
from .window_policy import AppWindow, messagebox, single_pending
from .workers import run_worker


class RestartAccessTable(AppWindow):
    _blocks_app_shortcuts = True

    def __init__(self, owner, title, hint, targets, extra_column, *, show_folders=False):
        super().__init__(owner)
        self.title(title)
        self.bind("<Escape>", lambda _: self.destroy())
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        summary = ttk.Label(frame, text=hint, wraplength=680, justify="left")
        summary.pack(fill="x", pady=(0, 10))
        summary.bind("<Configure>", lambda event: summary.configure(wraplength=min(event.width, 680)), add="+")
        self.footer = ttk.Frame(frame)
        self.footer.pack(side="bottom", fill="x", pady=(8, 0))
        self.details = ScrolledText(frame, wrap="word", height=3, state="disabled")
        self.details.pack(side="bottom", fill="x", pady=(6, 0))
        pane = ttk.Frame(frame)
        pane.pack(fill="both", expand=True)
        pane.rowconfigure(0, weight=1)
        pane.columnconfigure(0, weight=1)
        columns = ("Server", "Ziel", "Benutzer", extra_column)
        sizes = ((145, 86), (190, 108), (100, 65), (150, 81))
        if show_folders:
            columns += ("Ordner",)
            sizes = ((178, 115), (132, 95), (78, 60), (100, 85), (125, 85))
        self.tree = ttk.Treeview(pane, columns=columns, show="headings", height=7, selectmode="browse")
        if show_folders:
            self.tree["displaycolumns"] = ("Server", "Ordner", "Ziel", "Benutzer", extra_column)
        for column, (width, minimum) in zip(columns, sizes, strict=True):
            self.tree.heading(column, text=column, anchor="w")
            self.tree.column(column, width=width, minwidth=minimum)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(pane, orient="vertical", command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(pane, orient="horizontal", command=self.tree.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        for index, values in enumerate(targets):
            self.tree.insert("", "end", iid=str(index), values=values)
        self.tree.bind("<<TreeviewSelect>>", self.show_selection, add="+")
        self.tree.selection_set("0")
        self.show_selection()

    def show_selection(self, _event=None):
        selected = self.tree.selection()
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        if selected:
            server, endpoint, user, extra = self.tree.item(selected[0], "values")[:4]
            line = f"{user}  ·  {endpoint}\n{server}  ·  {extra}" if extra else f"{user}  ·  {endpoint}\n{server}"
            detail = self.row_detail(selected[0])
            self.details.insert("1.0", f"{line}\n{detail}" if detail else line)
            self.details.see("1.0")
        self.details.configure(state="disabled")

    def row_detail(self, _row):
        return ""


class RestartImportPreview(RestartAccessTable):
    def __init__(self, owner, item, transfer):
        super().__init__(owner, "Neustart-Vorlage importieren", (
            f"„{item['name']}“ · {len(transfer['targets'])} Server\n"
            "Die aufgeführten Verbindungen werden als eigene App-Verbindungen angelegt. "
            "Bei Bedarf sudo-Passwörter auf diesem Rechner neu eingeben und anschließend den SSH-Zugang prüfen."
        ), [(row["name"], f"{row['host']}  ·  Port {row['port']}", row["user"], " / ".join(row["folders"]))
            for row in transfer["targets"]], "Verbindungsordner")
        self.result = False
        ttk.Button(self.footer, text="Importieren", command=self.accept, style="Accent.TButton").pack(side="right")
        ttk.Button(self.footer, text="Abbrechen", command=self.destroy).pack(side="right", padx=(0, 8))
        fit_window_to_parent(self, owner, 850, 530)

    def accept(self):
        self.result = True
        self.destroy()


def deploy_restart_keys(app, owner, targets):
    from .actions_remote import deploy_ssh_key
    deploy_ssh_key(app, [session for session, _user, _checks in targets], owner=owner,
                   target_users={session.key: user for session, user, _checks in targets})


def check_access(targets, limit, cancel):
    from .mass_restart import RestartCancelled, SSH_HOST_KEY_HELP, read_restart_identity

    def probe(target):
        try:
            session, user, _checks = target
            status, detail = read_restart_identity(session, user, cancel)
        except RestartCancelled:
            return "Abgebrochen", "SSH-Zugang wurde nicht geprüft."
        if status == "identity":
            return "OK", "SSH-Anmeldung und Linux-Ziel bestätigt."
        if detail == SSH_AUTHENTICATION_HELP:
            return "Anmeldung abgelehnt", detail
        if detail == SSH_HOST_KEY_HELP:
            return "Hostschlüssel nicht verifiziert", detail
        if status == "connection":
            return "Verbindungsfehler", detail
        return "SSH-Prüfung fehlgeschlagen", detail

    with ThreadPoolExecutor(max_workers=limit, thread_name_prefix="restart-ssh-check") as pool:
        return list(pool.map(probe, targets))


class RestartAccessCheck(RestartAccessTable):
    def __init__(self, owner, app, targets, limit):
        self.errors = {}
        super().__init__(owner, "SSH-Zugang prüfen", (
            "Die Prüfung verwendet dieselbe SSH-Anmeldung und Hostschlüssel-Prüfung wie der Massen-Neustart. "
            "Sie liest nur die Maschinen- und Boot-ID auf den Zielservern."
        ), [(s.display_name, s.display_name if s.is_ssh_config_session else f"{s.hostname}  ·  Port {s.port}",
             user, "Prüft …") for s, user, _checks in targets], "SSH-Status")
        self.app, self.targets = app, targets
        self.authentication_errors = []
        self.cancel = Event()
        self.bind("<Destroy>", self.stop, add="+")
        ttk.Button(self.footer, text="Schließen", command=self.destroy).pack(side="right")
        self.install = ttk.Button(self.footer, text="SSH-Key für abgelehnte Ziele…",
                                  state="disabled", command=self.install_keys)
        self.install.pack(side="left")
        fit_window_to_parent(self, owner, 890, 530)
        run_worker(self, lambda: check_access(targets, limit, self.cancel), self.show_results, self.failed)

    def stop(self, event):
        if event.widget is self:
            self.cancel.set()

    def row_detail(self, row):
        return self.errors.get(row, "")

    def show_results(self, results):
        for index, (status, detail) in enumerate(results):
            row = str(index)
            self.tree.set(row, "SSH-Status", status)
            if status != "OK":
                self.errors[row] = detail
            if detail == SSH_AUTHENTICATION_HELP:
                self.authentication_errors.append(self.targets[index])
        if self.authentication_errors:
            self.install.configure(state="normal")
        self.show_selection()

    def failed(self, _error):
        self.show_results([("Prüfung fehlgeschlagen", "SSH-Prüfung konnte nicht abgeschlossen werden.")] * len(self.targets))
        messagebox.showwarning("SSH-Zugang nicht geprüft", "Bitte die SSH-Prüfung erneut starten.", parent=self)

    @single_pending
    def install_keys(self):
        if self.authentication_errors:
            deploy_restart_keys(self.app, self, self.authentication_errors)
