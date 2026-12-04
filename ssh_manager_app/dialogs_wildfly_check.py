"""Configure and test one WildFly instance for a restart-template service."""
from __future__ import annotations

from threading import Event
import tkinter as tk
from tkinter import font, ttk
from tkinter.scrolledtext import ScrolledText

from .ui_components import fit_window_to_parent
from .wildfly_deployments import validate_wildfly_settings
from .window_policy import AppWindow
from .workers import run_worker


class _TextResizeHandle(ttk.Button):
    """Resize one multiline field in whole rows, using drag or keyboard."""

    MIN_ROWS, MAX_ROWS = 2, 20

    def __init__(self, parent, area):
        super().__init__(parent, text="↕ Feldhöhe ändern (ziehen oder ↑ / ↓)",
                         cursor="sb_v_double_arrow", style="Quick.TButton",
                         command=lambda: self._resize_by(1))
        self.area = area
        self._drag_origin = None
        self.bind("<ButtonPress-1>", self._begin)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._finish)
        self.bind("<Up>", lambda _: self._resize_by(-1))
        self.bind("<Down>", lambda _: self._resize_by(1))

    def _begin(self, event):
        if not self.instate(("disabled",)):
            self.focus_set()
            line = font.Font(root=self, font=self.area.cget("font")).metrics("linespace")
            self._drag_origin = (event.y_root, int(self.area.cget("height")), max(1, line))
        return "break"

    def _drag(self, event):
        if self._drag_origin is not None and not self.instate(("disabled",)):
            origin_y, rows, line = self._drag_origin
            self._set_height(rows + round((event.y_root - origin_y) / line))
        return "break"

    def _finish(self, event):
        self._drag(event)
        self._drag_origin = None
        return "break"

    def _resize_by(self, rows):
        if not self.instate(("disabled",)):
            self._set_height(int(self.area.cget("height")) + rows)
        return "break"

    def _set_height(self, rows):
        rows = max(self.MIN_ROWS, min(self.MAX_ROWS, rows))
        if rows != int(self.area.cget("height")):
            self.area.configure(height=rows)


class WildFlyCheckDialog(AppWindow):
    _blocks_app_shortcuts = True

    def __init__(self, parent, unit, existing, make_probe, *, status_only=False):
        super().__init__(parent)
        self.saved = False
        self.result = None
        self.cancel = Event()
        self.running = False
        self.make_probe = make_probe
        existing = existing or {}
        self.title("WildFly-Deployment-Prüfung")
        self.bind("<Escape>", lambda _: self.destroy())
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(3, weight=1)
        ttk.Label(body, text=f"WildFly-Deployments prüfen · {unit}", style="DialogTitle.TLabel").grid(
            row=0, columnspan=2, sticky="w", pady=(0, 5))
        explanation = (
            "Ohne WildFly-Prüfung siehst du nur den Dienststatus von systemd. Ein aktiver Dienst heißt noch nicht, "
            "dass die Anwendungen bereit sind."
            if status_only else
            "Ohne WildFly-Prüfung prüft die App nur, ob der Dienst laut systemd läuft. Das heißt noch nicht, "
            "dass die Anwendungen bereit sind. Mit WildFly-Prüfung ermittelt die Planprüfung vor dem Neustart "
            "die erwarteten Anwendungen. Danach wartet die App, bis sie wieder bereit sind."
        )
        self.explanation = ttk.Label(body, text=explanation, style="Muted.TLabel", wraplength=670, justify="left")
        self.explanation.grid(row=1, columnspan=2, sticky="ew", pady=(0, 8))
        body.bind("<Configure>", lambda event: self.explanation.configure(wraplength=max(200, event.width - 28)), add="+")
        self.enabled = tk.BooleanVar(self, value=True)
        self.enable_button = ttk.Checkbutton(body, text="Diese Deployment-Prüfung für den Dienst verwenden",
                                             variable=self.enabled, command=self.update_controls)
        self.enable_button.grid(row=2, columnspan=2, sticky="w", pady=(0, 7))
        scroll = ttk.Frame(body)
        scroll.grid(row=3, columnspan=2, sticky="nsew")
        scroll.columnconfigure(0, weight=1)
        scroll.rowconfigure(0, weight=1)
        canvas = tk.Canvas(scroll, height=365, width=620, highlightthickness=0,
                           background=ttk.Style(self).lookup("TFrame", "background"))
        canvas.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(scroll, command=canvas.yview, orient="vertical")
        bar.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=bar.set)
        form = ttk.Frame(canvas, padding=(0, 0, 8, 0))
        form.columnconfigure(1, weight=1)
        form_window = canvas.create_window((0, 0), window=form, anchor="nw")
        hints = []

        def fit_form(event):
            canvas.itemconfigure(form_window, width=event.width)
            for hint in hints:
                hint.configure(wraplength=max(140, event.width - 170))

        canvas.bind("<Configure>", fit_form)
        form.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))

        def scroll_form(event):
            if isinstance(event.widget, tk.Text) and event.widget.yview() != (0.0, 1.0):
                return None
            if event.num == 4 or event.delta > 0:
                canvas.yview_scroll(-2, "units")
            elif event.num == 5 or event.delta < 0:
                canvas.yview_scroll(2, "units")
            return "break"

        def reveal_focus(event):
            widget = event.widget
            top = widget.winfo_rooty() - canvas.winfo_rooty()
            bottom = top + widget.winfo_height()
            bounds = canvas.bbox(form_window)
            if bounds and bounds[3] > 0 and (top < 0 or bottom > canvas.winfo_height()):
                # Keep the start of a field visible even if the entire field is taller than the viewport.
                offset = top if top < 0 or widget.winfo_height() >= canvas.winfo_height() else bottom - canvas.winfo_height()
                canvas.yview_moveto((canvas.canvasy(0) + offset) / bounds[3])

        def bind_scroll(widget):
            if isinstance(widget, (ttk.Entry, ttk.Checkbutton, _TextResizeHandle, tk.Text)):
                widget.bind("<FocusIn>", reveal_focus, add="+")
            for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                widget.bind(sequence, scroll_form, add="+")
            for child in widget.winfo_children():
                bind_scroll(child)

        def add_hint(parent, text):
            hint = ttk.Label(parent, text=text, style="Muted.TLabel", wraplength=500, justify="left")
            hint.pack(anchor="w")
            hints.append(hint)

        self.inputs = []
        self.fields = {}
        for row, (key, caption, default, hint) in enumerate((
            ("cli_path", "WildFly-CLI", "", "Damit fragt die App WildFly nach den Anwendungen. "
                "Vollständiger Pfad auf dem Server, z. B. /opt/wildfly/bin/jboss-cli.sh."),
            ("base_dir", "Basisverzeichnis", "", "Gegencheck für die richtige WildFly-Instanz, besonders bei "
                "mehreren Instanzen auf demselben Server. Beispiel: /opt/wildfly/standalone."),
            ("address", "Management-IP", "127.0.0.1",
                "Über diese Adresse erreicht die App die WildFly-Verwaltung vom SSH-Ziel aus. "
                "127.0.0.1 nur verwenden, wenn die Instanz dort lauscht."),
            ("port", "Management-Port", 9990, "Port der WildFly-Verwaltung für diese Instanz. Häufig 9990."),
            ("ssh_user", "WildFly-SSH-Benutzer", "", "Nur für die lesende WildFly-Prüfung. Benötigt einen akzeptierten SSH-Schlüssel. "
                "Leer lassen, um den SSH-Benutzer der Serververbindung zu verwenden; der Neustart bleibt davon unberührt."),
        ), 0):
            ttk.Label(form, text=caption).grid(row=row, column=0, sticky="nw", padx=(0, 10), pady=(6, 0))
            value = self.fields[key] = tk.StringVar(self, value=existing.get(key, default))
            control = ttk.Frame(form)
            control.grid(row=row, column=1, sticky="ew", pady=(0, 3))
            entry = ttk.Entry(control, textvariable=value)
            entry.pack(fill="x")
            add_hint(control, hint)
            self.inputs.append(entry)
        self.https = tk.BooleanVar(self, value=existing.get("https", False))
        transport = ttk.Checkbutton(form, text="HTTPS (nur wenn der Management-Zugang TLS verlangt)", variable=self.https)
        transport.grid(row=5, column=1, sticky="w", pady=(0, 3))
        self.inputs.append(transport)
        self.lists = {}
        self.resize_handles = {}
        automatic = ("Leer lassen, wenn kein Scanner aktiv ist: Die App prüft dann die aktuell aktiven Deployments."
                     if status_only else
                     "Leer lassen, wenn kein Scanner aktiv ist: Die Vorprüfung nimmt dann die aktuell aktiven Deployments als Soll.")
        for row, (key, caption, hint) in enumerate((
            ("expected", "Soll-Deployments", "Welche Anwendungen müssen bereit sein? "
                "Je Zeile ein Name ohne Pfad, z. B. webclient.war. Eine feste Liste meldet auch, wenn eine "
                "Pflichtanwendung jetzt schon fehlt. " + automatic),
            ("scanner_dirs", "Scanner-Verzeichnisse", "Ohne aktiven Deployment-Scanner leer lassen. "
                "Sonst alle vom Scanner überwachten absoluten Pfade eintragen, je Zeile einen "
                "(z. B. /opt/wildfly/standalone/deployments), und die Soll-Deployments angeben. "
                "Die App gleicht die Verzeichnisse ab und liest dort Fehlermarker."),
        ), 6):
            ttk.Label(form, text=caption).grid(row=row, column=0, sticky="nw", pady=4, padx=(0, 10))
            section = ttk.Frame(form)
            section.grid(row=row, column=1, sticky="ew", pady=(0, 3))
            area = ScrolledText(section, wrap="none", height=2, width=28)
            area.pack(fill="x")
            area.insert("1.0", "\n".join(existing.get(key, [])))
            self.lists[key] = area
            resize = self.resize_handles[key] = _TextResizeHandle(section, area)
            resize.pack(fill="x", pady=(1, 2))
            add_hint(section, hint)
            self.inputs.extend((area, resize))
        bind_scroll(canvas)
        self.output = ScrolledText(body, wrap="word", height=3, width=40, state="disabled")
        self.output.grid(row=4, columnspan=2, sticky="nsew", pady=(4, 7))
        buttons = ttk.Frame(body)
        buttons.grid(row=5, columnspan=2, sticky="ew")
        self.test_button = ttk.Button(buttons, text="Lesende Prüfung testen", command=self.test)
        self.test_button.pack(side="left")
        self.save_button = ttk.Button(buttons, text="Übernehmen", command=self.save, style="Accent.TButton")
        self.save_button.pack(side="right")
        ttk.Button(buttons, text="Abbrechen", command=self.destroy).pack(side="right", padx=6)
        self.show("„Lesende Prüfung testen“ zeigt den aktuellen Status. Es werden keine Felder ausgefüllt "
                  "oder geändert. „Übernehmen“ fügt die Prüfung zum Dienst hinzu. "
                  "Die Vorlage speicherst du danach separat.")
        self.update_controls()
        fit_window_to_parent(self, parent, 790, 710, min_height=440)

    def update_controls(self):
        enabled = self.enabled.get()
        active = enabled and not self.running
        for widget in self.inputs:
            widget.configure(state="normal" if active else "disabled")
            if isinstance(widget, _TextResizeHandle):
                widget.configure(cursor="sb_v_double_arrow" if active else "")
        self.test_button.configure(state="normal" if enabled and not self.running else "disabled")
        for button in (self.enable_button, self.save_button):
            button.configure(state="disabled" if self.running else "normal")

    def collect(self):
        values = {name: variable.get() for name, variable in self.fields.items()}
        try:
            values["port"] = int(values["port"])
        except ValueError:
            raise ValueError("WildFly: gültigen Management-Port angeben.") from None
        values["ssh_user"] = values["ssh_user"].strip()
        values["https"] = self.https.get()
        for name, widget in self.lists.items():
            values[name] = [line.strip() for line in widget.get("1.0", "end-1c").splitlines() if line.strip()]
        return validate_wildfly_settings(values)

    def show(self, text):
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", text)
        self.output.configure(state="disabled")

    def test(self):
        if self.running or not self.enabled.get():
            return
        try:
            work = self.make_probe(self.collect())
        except ValueError as error:
            self.show(str(error))
            return
        self.running = True
        self.update_controls()
        self.show("Lesende Deployment-Abfrage läuft …")
        labels = {"ok": "Erfolgreich", "mismatch": "Abweichung", "error": "Prüfung fehlgeschlagen"}

        def finish(result):
            outcome, state, detail = result
            self.running = False
            self.update_controls()
            self.show(f"{labels[outcome]} · systemd {state}\n{detail}")

        run_worker(self, lambda: work(self.cancel), finish,
                   lambda _: finish(("error", "nicht geprüft", "Hintergrundabfrage konnte nicht abgeschlossen werden.")))

    def save(self):
        if self.running:
            return
        try:
            self.result = self.collect() if self.enabled.get() else None
        except ValueError as error:
            self.show(str(error))
            return
        self.saved = True
        self.destroy()

    def destroy(self):
        self.cancel.set()
        super().destroy()
