"""Choose draft targets, review read-only WildFly findings and explicitly adopt them."""
from dataclasses import dataclass, replace
from threading import Event
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from .ui_components import fit_window_to_parent
from .wildfly_deployments import WildFlyInventory, wildfly_ssh_user
from .window_policy import AppWindow, single_pending
from .wildfly_discovery import AUTH_BLOCKED, AUTH_REQUIRED, discover_targets, local_verify, password_verify

AUTH_BLOCK_HINT = ("Das SSH-Konto kann den Management-Port nicht eindeutig dem WildFly-Prozess zuordnen. "
                   "Darum bleibt die Anmeldung gesperrt: Die App sendet kein Passwort an einen unbestätigten Prozess.")
from .workers import run_worker


@dataclass(frozen=True)
class DiscoveryTarget:
    row: object
    session: object
    user: str
    fingerprint: tuple


class WildFlyDiscoveryDialog(AppWindow):
    _blocks_app_shortcuts = True

    def __init__(self, parent, targets, apply, *, key_setup=None):
        super().__init__(parent)
        self.title("WildFly erkennen")
        self.bind("<Escape>", lambda _: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.targets = targets
        self.apply = apply
        self.key_setup = key_setup
        self.probe_user = tk.StringVar(self, value="de-nb-statist" if key_setup else "")
        self.validate_targets = lambda targets: None
        self.cancel = Event()
        self.running = False
        self.entries = {}
        self.states = {}
        self.inventories = {}
        self.credential_dialog = None
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="WildFly erkennen", style="DialogTitle.TLabel").pack(anchor="w")
        ttk.Label(body, wraplength=690, justify="left", text=(
            "Die Suche erkennt die laufenden WildFly-Instanzen und liest per SSH die aktiven Scanner-Verzeichnisse "
            "und Deployments aus. Wähle einen Treffer für die Vorschau. „Auswahl übernehmen“ trägt den Vorschlag "
            "in den Entwurf ein. Der aktuelle Stand wird damit als Soll vorgeschlagen, nicht als fehlerfrei bewertet."),
            style="Muted.TLabel").pack(anchor="w", pady=(4, 8))
        picker = ttk.Frame(body)
        picker.pack(fill="x")
        self.hosts = self.table(picker, ("server", "user"), ("Server im Entwurf", "SSH-Benutzer"), (360, 140), 4)
        for i, t in enumerate(targets):
            self.hosts.insert("", "end", iid=str(i), values=(t.session.display_name, t.user))
        if len(targets) == 1:
            self.hosts.selection_set("0")
        selector = ttk.Frame(body)
        selector.pack(fill="x", pady=(4, 9))
        self.select_all = ttk.Button(selector, text="Alle Server auswählen",
                                     command=lambda: self.hosts.selection_set(*self.hosts.get_children()))
        self.select_all.pack(side="left")
        self.start_button = ttk.Button(selector, text="Ausgewählte Server durchsuchen", command=self.start,
                                       style="Accent.TButton")
        self.start_button.pack(side="right")
        self.key_button = None
        if key_setup is not None:
            access = ttk.Frame(body)
            access.pack(fill="x", pady=(0, 7))
            ttk.Label(access, text="WildFly-SSH-Benutzer:").pack(side="left")
            self.user_entry = ttk.Entry(access, textvariable=self.probe_user, width=20)
            self.user_entry.pack(side="left", padx=6)
            self.key_button = ttk.Button(access, text="WildFly-SSH-Schlüssel übertragen…", command=self.transfer_key)
            self.key_button.pack(side="right")
            ttk.Label(body, wraplength=735, justify="left", style="Muted.TLabel", text=(
                "Dieser Benutzer gilt nur für die lesende WildFly-Prüfung. Leer lassen für den bisherigen SSH-Zugang. "
                "Die Schlüsselübertragung betrifft die oben ausgewählten Server und ändert den Neustart-Benutzer nicht."
            )).pack(anchor="w", pady=(0, 8))
            self.probe_user.trace_add("write", self.user_changed)
        grid = ttk.Frame(body)
        grid.pack(fill="both", expand=True)
        self.results = self.table(grid, ("server", "unit", "endpoint", "state"),
                                  ("Server", "Dienst", "Management", "Status"), (120, 150, 150, 245), 6)
        self.detail = tk.StringVar(self)
        ttk.Label(body, textvariable=self.detail, justify="left", wraplength=740,
                  style="Muted.TLabel").pack(anchor="w", pady=6)
        self.preview = ScrolledText(body, wrap="word", height=4, width=48, state="disabled")
        self.preview.pack(fill="x", pady=(0, 7))
        self.status = tk.StringVar(self, value="Wähle Server aus und starte die Suche.")
        ttk.Label(body, textvariable=self.status, wraplength=740, justify="left").pack(anchor="w", pady=(0, 7))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        self.verify_button = ttk.Button(buttons, text="Auswahl erneut einlesen", command=self.verify)
        self.verify_button.pack(side="left")
        self.auth_button = ttk.Button(buttons, text="Mit Anmeldung prüfen…", command=self.ask_credentials)
        self.auth_button.pack(side="left", padx=5)
        self.apply_button = ttk.Button(buttons, text="Auswahl übernehmen", command=self.accept, style="Accent.TButton")
        self.apply_button.pack(side="right")
        ttk.Button(buttons, text="Schließen", command=self.destroy).pack(side="right", padx=6)
        self.hosts.bind("<<TreeviewSelect>>", lambda _: self.controls())
        self.results.bind("<<TreeviewSelect>>", lambda _: self.controls())
        self.controls()
        fit_window_to_parent(self, parent, 850, 725 if key_setup else 670, min_height=575)

    @staticmethod
    def table(frame, cols, labels, widths, height):
        tree = ttk.Treeview(frame, columns=cols, show="headings", selectmode="extended", height=height)
        bar = ttk.Scrollbar(frame, command=tree.yview)
        bar.pack(side="right", fill="y")
        tree.configure(yscrollcommand=bar.set)
        tree.pack(fill="both", expand=True)
        for key, label, width in zip(cols, labels, widths):
            tree.heading(key, text=label)
            tree.column(key, width=width, minwidth=70, stretch=True)
        return tree

    def selected(self):
        return [r for r in self.results.selection() if r in self.entries]

    def user_changed(self, *_):
        self.inventories.clear()
        self.set_states([(r, "Gefunden – noch nicht geprüft") for r in self.entries])
        self.controls()

    def with_probe_user(self, finding):
        login = wildfly_ssh_user(self.probe_user.get().strip())
        return replace(finding, settings={**finding.settings, "ssh_user": login}) if login else finding

    @single_pending
    def transfer_key(self):
        if self.running or not self.key_setup:
            return
        chosen = [self.targets[int(i)] for i in self.hosts.selection()]
        if not chosen or not self.current(chosen):
            return
        try:
            login = wildfly_ssh_user(self.probe_user.get().strip())
        except ValueError as error:
            self.status.set(str(error))
            return
        if login:
            self.key_setup(self, chosen, login, lambda: self.current(chosen))

    def controls(self):
        selected = self.selected()
        for button, enabled in ((self.start_button, bool(self.hosts.selection())),
                                (self.select_all, True), (self.verify_button, bool(selected)),
                                (self.apply_button, bool(selected)),
                                (self.auth_button, bool(selected) and all(
                                    self.states[r] == AUTH_REQUIRED for r in selected))):
            button.state(("!disabled",) if enabled and not self.running else ("disabled",))
        if self.key_button is not None:
            enabled = bool(self.hosts.selection() and self.probe_user.get().strip()) and not self.running
            self.key_button.state(("!disabled",) if enabled else ("disabled",))
            self.user_entry.state(("disabled",) if self.running else ("!disabled",))
        lines = []
        if len(selected) == 1:
            _, f, _ = self.entries[selected[0]]
            lines.append(f"CLI: {f.settings['cli_path']}\nBasisverzeichnis: {f.settings['base_dir']}")
            lines.append(self.states[selected[0]])
        elif len(selected) > 1:
            lines.append(f"{len(selected)} Treffer ausgewählt. Je Dienst nur eine Instanz übernehmen.")
        if any(self.states[r] == AUTH_BLOCKED for r in selected):
            lines.append(AUTH_BLOCK_HINT)
        self.detail.set("\n".join(lines))
        inventory = self.inventories.get(selected[0]) if len(selected) == 1 else None
        if inventory is not None:
            rows = ["Soll-Deployments (Vorschlag):", *(inventory.expected or ("Keine erkannt.",)),
                    "", "Aktive Scanner-Verzeichnisse:", *(inventory.scanner_dirs or ("Keine aktiv.",))]
        else:
            rows = ["Wähle einen Treffer, um ausgelesene Deployments und Scanner-Verzeichnisse zu sehen."]
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", "\n".join(rows))
        self.preview.configure(state="disabled")

    def work(self, job, finish):
        if self.running:
            return
        self.running = True
        self.controls()

        def done(payload):
            self.running = False
            finish(payload)
            self.controls()

        def failed(_):
            self.running = False
            self.status.set("Die Abfrage konnte nicht abgeschlossen werden.")
            self.controls()

        run_worker(self, job, done, failed)

    def current(self, targets):
        try:
            self.validate_targets(targets)
        except ValueError as error:
            self.status.set(str(error))
            return False
        return True

    def start(self):
        if self.running:
            return
        chosen = [self.targets[int(i)] for i in self.hosts.selection()]
        if not chosen or not self.current(chosen):
            return
        self.results.delete(*self.results.get_children())
        self.entries.clear()
        self.states.clear()
        self.inventories.clear()
        self.status.set("WildFly-Suche läuft …")
        cancel = self.cancel

        def finish(results):
            for target, result in zip(chosen, results):
                if not result.candidates:
                    self.results.insert("", "end", values=(target.session.display_name, "", "", result.note))
                for finding in result.candidates:
                    settings = finding.settings
                    address = settings["address"]
                    if ":" in address:
                        address = f"[{address}]"
                    endpoint = f"{'HTTPS' if settings['https'] else 'HTTP'} {address}:{settings['port']}"
                    status = "Gefunden · noch nicht geprüft"
                    row = self.results.insert("", "end", values=(target.session.display_name, finding.unit, endpoint, status))
                    self.entries[row] = (target, finding, result.identity)
                    self.states[row] = status
            if self.entries:
                self.results.selection_set(next(iter(self.entries)))
                self._verify_rows(tuple(self.entries))
            else:
                self.status.set("Keine WildFly-Instanz erkannt.")

        requests = [(t.session, t.user, ()) for t in chosen]
        self.work(lambda: discover_targets(requests, cancel), finish)

    def set_states(self, values):
        for row, label in values:
            self.states[row] = label
            self.results.set(row, "state", label)

    def verify(self):
        self._verify_rows(self.selected())

    def _verify_rows(self, rows):
        if self.running:
            return
        selected = [(r, self.entries[r]) for r in rows]
        if not selected or not self.current([target for _, (target, _, _) in selected]):
            return
        try:
            selected = [(r, (t, self.with_probe_user(f), identity)) for r, (t, f, identity) in selected]
        except ValueError as error:
            self.status.set(str(error))
            return
        for row, _ in selected:
            self.inventories.pop(row, None)
        self.set_states([(row, "Wird eingelesen …") for row, _ in selected])
        self.status.set("Aktive Scanner-Verzeichnisse und Deployments werden lesend eingelesen …")
        cancel = self.cancel

        def job():
            from concurrent.futures import ThreadPoolExecutor

            def check(entry):
                row, (target, finding, identity) = entry
                return row, local_verify(target.session, target.user, finding, identity, cancel)

            with ThreadPoolExecutor(max_workers=min(6, len(selected))) as executor:
                return list(executor.map(check, selected))

        def finish(values):
            states = []
            for row, result in values:
                if isinstance(result, WildFlyInventory):
                    self.inventories[row] = result
                    if result.scanner_dirs and not result.expected:
                        result = "Scanner erkannt; keine Soll-Deployments ableitbar"
                    else:
                        result = "Eingelesen – Vorschlag verfügbar"
                states.append((row, result))
            self.set_states(states)
            if any(label == AUTH_REQUIRED for _, label in states):
                needing = [row for row, label in states if label == AUTH_REQUIRED]
                self.results.selection_set(*needing)
                self.status.set("Für die markierten Treffer wird eine Management-Anmeldung benötigt.")
            elif any(label == AUTH_BLOCKED for _, label in states):
                self.status.set("Adressen und Pfade sind Vorschläge aus der Konfiguration. "
                                "Du kannst sie übernehmen; die Management-Anmeldung wurde nicht bestätigt.")
            elif any("SSH-Schlüssel für " in label for _, label in states):
                self.status.set("SSH-Schlüssel nicht akzeptiert. Wähle die betroffenen Server oben aus und nutze „WildFly-SSH-Schlüssel übertragen…“.")
            elif any(row in self.inventories for row, _ in states):
                self.status.set("Einlesen abgeschlossen. Prüfe die Vorschläge und übernimm sie bei Bedarf in den Entwurf.")
            else:
                self.status.set("Keine Deployment-Daten eingelesen. Details stehen beim jeweiligen Treffer.")

        self.work(job, finish)

    def ask_credentials(self):
        if self.running or self.credential_dialog:
            return
        selected = self.selected()
        if not selected or not all(self.states[r] == AUTH_REQUIRED for r in selected):
            return
        self.credential_dialog = DiscoveryCredentials(
            self, lambda value: self.on_credentials(selected, value))

    def on_credentials(self, selected, credentials):
        self.credential_dialog = None
        if credentials is None or self.running or self.cancel.is_set():
            return
        jobs = [(r, self.entries[r]) for r in selected if self.states.get(r) == AUTH_REQUIRED]
        if not jobs or not self.current([target for _, (target, _, _) in jobs]):
            return
        cancel = self.cancel
        labels = {"verified": "Mit Anmeldung geprüft", "denied": "Anmeldung/Leserecht abgelehnt",
                  "changed": "Endpunkt nicht mehr eindeutig", "unavailable": "Anmeldung nicht prüfbar (Digest/TLS)",
                  "cancelled": "Abgebrochen"}
        self.status.set("Management-Anmeldung wird einmal je ausgewählter Instanz geprüft …")

        def job():
            login, secret = credentials
            values = []
            for row, (target, finding, identity) in jobs:
                if cancel.is_set():
                    break
                state = password_verify(target.session, target.user, finding, identity, login, secret, cancel)
                values.append((row, labels[state]))
                if state != "verified":
                    # Avoid trying the same possibly wrong password on further hosts.
                    break
            return values

        def finish(values):
            self.set_states(values)
            # Keep unsuccessful/remaining rows retryable only via a fresh local verification.
            self.status.set("Diese Anmeldung testet nur Management-Zugangsdaten. Zum Einlesen und für spätere "
                            "Neustart-Prüfungen braucht die App einen leseberechtigten SSH-Zugang, z. B. das Dienstkonto.")

        self.work(job, finish)

    def accept(self):
        if self.running:
            return
        selected = self.selected()
        if not selected:
            return
        try:
            choices = []
            for row in selected:
                target, finding, _ = self.entries[row]
                finding = self.with_probe_user(finding)
                if row in self.inventories:
                    fields = self.inventories[row].template_fields()
                    finding = replace(finding, settings={**finding.settings, **fields})
                choices.append((target, finding))
            self.apply(choices)
        except ValueError as error:
            self.status.set(str(error))
            return
        self.destroy()

    def destroy(self):
        self.cancel.set()
        if self.credential_dialog:
            self.credential_dialog.close()
        super().destroy()


class DiscoveryCredentials(AppWindow):
    _blocks_app_shortcuts = True

    def __init__(self, parent, done):
        super().__init__(parent)
        self.title("WildFly-Management-Anmeldung")
        self.done = done
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _: self.close())
        body = ttk.Frame(self, padding=15)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text="Prüft nur, ob die Anmeldung an dieser WildFly-Instanz klappt. "
                       "Die App speichert das Passwort nicht und füllt keine Deployment-Felder aus.",
                  wraplength=380).grid(row=0, columnspan=2, sticky="w", pady=(0, 10))
        self.login, self.secret = tk.StringVar(self), tk.StringVar(self)
        for row, (label, var) in enumerate((("Management-Benutzer", self.login), ("Management-Passwort", self.secret)), 1):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", padx=(0, 6), pady=4)
            entry = ttk.Entry(body, textvariable=var, show="*" if row == 2 else "")
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            if row == 1:
                entry.focus_set()
        self.status = tk.StringVar(self)
        ttk.Label(body, textvariable=self.status, style="Error.TLabel").grid(row=3, columnspan=2, sticky="w")
        ttk.Button(body, text="Lesend prüfen", command=self.accept, style="Accent.TButton").grid(
            row=4, column=1, sticky="e", pady=(8, 0))
        ttk.Button(body, text="Abbrechen", command=self.close).grid(row=4, column=0, sticky="w", pady=(8, 0))
        self.bind("<Return>", lambda _: self.accept())
        fit_window_to_parent(self, parent, 470, 240, min_height=215)

    def accept(self):
        login, secret = self.login.get().strip(), self.secret.get()
        if (not login or ":" in login or not login.isprintable() or not secret or not secret.isprintable()
                or len(login) > 256 or len(secret) > 2048):
            self.status.set("Benutzer und gültiges Passwort eingeben.")
            return
        self.close((login, secret))

    def close(self, credentials=None):
        self.login.set("")
        self.secret.set("")
        super().destroy()
        self.done(credentials)
