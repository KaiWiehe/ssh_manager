from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
import subprocess
import tkinter as tk
from .window_policy import AppWindow
from pathlib import Path
from . import file_picker as filedialog
from tkinter import scrolledtext, ttk
from .window_policy import messagebox

from . import AppSettings, AppearanceSettings, ImportSettings, SourceVisibilitySettings, ToolbarSettings, WindowsTerminalSettings, WinSCPSettings, settings_to_dict
from .ssh_utils import connection_value
from .constants import _SSH_CONFIG_FILE
from .dialogs_toast import ToastNotification
from .storage import load_settings_from_path, atomic_write_text
from .workers import run_worker


class SshConfigInspectDialog(AppWindow):
    """
    Modaler Dialog der die effektive SSH-Konfiguration eines Alias anzeigt (ssh -G <alias>).
    """

    def __init__(self, parent: tk.Tk, alias: str):
        super().__init__(parent)
        install_context_help(self, "sources")
        self.title(f"SSH-Konfiguration: {alias}")
        self.resizable(True, True)
        self.geometry("600x450")
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._build(alias)
        self._center_on_parent(parent)

    def _build(self, alias: str) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        txt_frame = ttk.Frame(self, padding=(8, 8, 8, 4))
        txt_frame.grid(row=0, column=0, sticky="nsew")
        txt_frame.columnconfigure(0, weight=1)
        txt_frame.rowconfigure(0, weight=1)

        txt = tk.Text(txt_frame, wrap="none", font=("Consolas", 9))
        vsb = ttk.Scrollbar(txt_frame, orient="vertical", command=txt.yview)
        hsb = ttk.Scrollbar(txt_frame, orient="horizontal", command=txt.xview)
        txt.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        txt.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        txt.insert("1.0", "SSH-Konfiguration wird geladen …")
        txt.configure(state="disabled")

        def worker():
            result = subprocess.run(
                ["ssh", "-G", "--", connection_value(alias)],
                capture_output=True, text=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return result.stdout or result.stderr or "(keine Ausgabe)"

        def show(output):
            txt.configure(state="normal")
            txt.delete("1.0", "end")
            txt.insert("1.0", output)
            txt.configure(state="disabled")

        run_worker(self, worker, show, lambda error: show("SSH-Konfiguration konnte nicht abgefragt werden. Bitte SSH-Installation und Alias prüfen."))

        btn_frame = ttk.Frame(self, padding=(8, 4, 8, 8))
        btn_frame.grid(row=1, column=0)
        ttk.Button(btn_frame, text="Schließen", command=self.destroy, width=12).pack()

    def _center_on_parent(self, parent: tk.Tk) -> None:
        self.update_idletasks()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        px = parent.winfo_x()
        py = parent.winfo_y()
        w = self.winfo_reqwidth()
        h = self.winfo_reqheight()
        x = px + (pw - w) // 2
        y = py + (ph - h) // 2
        self.geometry(f"+{x}+{y}")


# ---------------------------------------------------------------------------
# MoveFolderDialog
# ---------------------------------------------------------------------------


class SettingsView(ttk.Frame):
    """Einstellungsansicht im Hauptfenster."""

    THEME_LABELS = {
        "default": "Modern Light (Standard)",
        "modern_light": "Eleos Light (hell)",
        "dark_neutral": "Dark Neutral",
        "midnight": "Midnight",
    }
    ACCENT_COLORS = [
        ("Standardakzent · je Design", "#5b78a6", ""),
        ("Nordblau · dezent", "#4f6f8f", ""),
        ("Rauchblau · dezent", "#4f8096", ""),
        ("Salbei · dezent", "#5f8a72", ""),
        ("Waldgrün · dezent", "#3f7d5b", ""),
        ("Moos · dezent", "#71824a", ""),
        ("Sand · dezent", "#a37b4b", ""),
        ("Kupfer · dezent", "#a76545", ""),
        ("Ziegel · dezent", "#a95656", ""),
        ("Pflaume · dezent", "#80658f", ""),
        ("Mauve · dezent", "#9a6079", ""),
        ("Graphit · dezent", "#5f6b7a", ""),
        ("Blau · kräftig", "#2563eb", ""),
        ("Türkis · kräftig", "#14b8a6", ""),
        ("Grün · kräftig", "#22c55e", ""),
        ("Amber · kräftig", "#f59e0b", ""),
        ("Violett · kräftig", "#a855f7", ""),
        ("Pink · kräftig", "#ec4899", ""),
    ]
    FONT_FAMILIES = ["Segoe UI", "Arial", "Calibri", "Consolas", "Cascadia Mono", "Verdana"]

    STARTUP_LABELS = {
        "remember": "Letzten Ordnerzustand merken",
        "expanded": "Alle Ordner ausgeklappt starten",
        "collapsed": "Alle Ordner eingeklappt starten",
    }
    TITLE_MODE_LABELS = {
        "default": "Wie bisher",
        "name": "Nur Session-Name",
        "host": "Nur Hostname",
        "user_host": "Benutzer@Host",
        "name_host": "Name (Host)",
    }
    SSH_OPEN_MODE_LABELS = {
        "windows_terminal": "Windows Terminal – Verbindungen als Tabs öffnen (Standard)",
        "herdr": "Herdr (bisherige Terminalversion)",
        "herdr_app": "Herdr App (Windows)",
    }
    WINSCP_OPEN_MODE_LABELS = {
        "tabs": "Als Tabs im vorhandenen/gleichen Fenster",
        "windows": "Jede Verbindung in eigenem Fenster",
    }

    def __init__(self, parent: tk.Widget, app: "SSHManagerApp"):
        super().__init__(parent, padding=0)
        self._app = app
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._default_user_var = tk.StringVar()
        self._host_timeout_var = tk.StringVar()
        self._startup_expand_var = tk.StringVar()
        self._profile_name_var = tk.StringVar()
        self._title_mode_var = tk.StringVar()
        self._ssh_open_mode_var = tk.StringVar()
        self._winscp_open_mode_var = tk.StringVar()
        self._theme_var = tk.StringVar()
        self._accent_var = tk.StringVar()
        self._ui_font_family_var = tk.StringVar()
        self._ui_font_size_var = tk.StringVar()
        self._tree_font_family_var = tk.StringVar()
        self._tree_font_size_var = tk.StringVar()
        self._tree_row_height_var = tk.StringVar()
        self._toolbar_vars: dict[str, tk.BooleanVar] = {}
        self._source_visibility_vars: dict[str, tk.BooleanVar] = {}
        self._use_tab_color_var = tk.BooleanVar()
        self._winscp_include_username_var = tk.BooleanVar()
        self._filezilla_include_username_var = tk.BooleanVar()
        self._section_frames: dict[str, ttk.Frame] = {}
        self._nav_buttons: dict[str, ttk.Button] = {}
        self._active_section = "general"
        self._build()
        self.load_from_app()

    def _build(self) -> None:
        self.configure(style="SettingsRoot.TFrame")
        root = ttk.Frame(self, style="SettingsRoot.TFrame", padding=0)
        root.grid(row=0, column=0, sticky="nsew")
        root.columnconfigure(0, minsize=210)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)
        self._root_frame = root

        nav = ttk.Frame(root, style="SettingsNav.TFrame", padding=(16, 20))
        nav.grid(row=0, column=0, sticky="nsew")
        nav.columnconfigure(0, minsize=184)
        self._nav = nav

        content_wrap = ttk.Frame(root, style="SettingsContent.TFrame", padding=(28, 24, 28, 20))
        content_wrap.grid(row=0, column=1, sticky="nsew")
        content_wrap.columnconfigure(0, weight=1)
        content_wrap.rowconfigure(1, weight=1)

        header = ttk.Frame(content_wrap, style="SettingsContent.TFrame")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="Einstellungen", style="SettingsTitle.TLabel").grid(row=0, column=0, sticky="w")
        from .help import open_help
        ttk.Button(header, text="Was passiert hier?", command=lambda: open_help(self._app, "settings")).grid(row=0, column=1, sticky="e")
        ttk.Label(header, text="Verbindungen, Darstellung und Bedienung anpassen.", style="SettingsSubtitle.TLabel").grid(row=1, column=0, sticky="w", pady=(4, 0))

        scroll_wrap = ttk.Frame(content_wrap, style="SettingsContent.TFrame")
        scroll_wrap.grid(row=1, column=0, sticky="nsew")
        scroll_wrap.columnconfigure(0, weight=1)
        scroll_wrap.rowconfigure(0, weight=1)

        canvas_bg = ttk.Style().lookup("SettingsContent.TFrame", "background") or self.cget("background")
        self._content_canvas = tk.Canvas(scroll_wrap, highlightthickness=0, borderwidth=0, background=canvas_bg)
        self._content_canvas.grid(row=0, column=0, sticky="nsew")
        self._content_vscrollbar = ttk.Scrollbar(scroll_wrap, orient="vertical", command=self._content_canvas.yview)
        self._content_hscrollbar = ttk.Scrollbar(scroll_wrap, orient="horizontal", command=self._content_canvas.xview)
        self._content_canvas.configure(xscrollcommand=self._on_xscroll, yscrollcommand=self._on_yscroll)

        self._content_host = ttk.Frame(self._content_canvas, style="SettingsContent.TFrame")
        self._content_host.columnconfigure(0, weight=1)
        self._content_host.rowconfigure(0, weight=1)
        self._content_window = self._content_canvas.create_window((0, 0), window=self._content_host, anchor="nw")
        self._content_host.bind("<Configure>", self._on_scroll_content_configured)
        self._content_canvas.bind("<Configure>", self._on_scroll_canvas_configured)
        self._bind_mousewheel(self._content_canvas)
        self._bind_mousewheel(self._content_host)

        actions = ttk.Frame(content_wrap, style="SettingsActions.TFrame", padding=(0, 16, 0, 0))
        actions.grid(row=2, column=0, sticky="ew")
        ttk.Separator(actions, orient="horizontal").pack(fill="x", pady=(0, 14))
        ttk.Button(actions, text="Speichern", command=self._save, style="Accent.TButton").pack(side="right")
        ttk.Button(actions, text="Zurück", command=lambda: self._cancel_and_show_main_view()).pack(side="right", padx=(0, 8))

        sections = [
            ("general", "Allgemein"),
            ("sources", "Quellen / Ansicht"),
            ("appearance", "Design"),
            ("users", "Schnellauswahl-Benutzer"),
            ("presets", "Tunnel / Dienste"),
            ("toolbar", "Toolbar"),
            ("columns", "Spalten"),
            ("terminal", "Terminal"),
            ("shortcuts", "Tastenkürzel"),
            ("transfer", "Export / Import"),
            ("reset", "Zurücksetzen"),
        ]
        ttk.Label(nav, text="Bereiche", style="SettingsNavTitle.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 10))
        for idx, (key, label) in enumerate(sections, start=1):
            btn = ttk.Button(nav, text=label, command=lambda k=key: self._show_section(k), style="SettingsNav.TButton", width=22)
            btn.grid(row=idx, column=0, sticky="ew", pady=2)
            self._nav_buttons[key] = btn

        self._section_frames["general"] = self._build_general_section()
        self._section_frames["sources"] = self._build_sources_section()
        self._section_frames["appearance"] = self._build_appearance_section()
        self._section_frames["users"] = self._build_users_section()
        self._section_frames["presets"] = self._build_presets_section()
        self._section_frames["toolbar"] = self._build_toolbar_section()
        self._section_frames["columns"] = self._build_columns_section()
        self._section_frames["terminal"] = self._build_terminal_section()
        self._section_frames["shortcuts"] = self._build_shortcuts_section()
        self._section_frames["transfer"] = self._build_transfer_section()
        self._section_frames["reset"] = self._build_reset_section()
        self._style_content_controls(self._content_host)
        self._bind_mousewheel_recursive(self._content_host)
        self._show_section(self._active_section)

    def _style_content_controls(self, widget: tk.Misc) -> None:
        """Keep controls on white/dark setting cards instead of inheriting the page background."""
        for child in widget.winfo_children():
            if isinstance(child, ttk.Label) and not child.cget("style"):
                child.configure(style="SettingsValue.TLabel")
            elif isinstance(child, ttk.Checkbutton) and not child.cget("style"):
                child.configure(style="Settings.TCheckbutton")
            elif isinstance(child, ttk.Radiobutton) and not child.cget("style"):
                child.configure(style="Settings.TRadiobutton")
            self._style_content_controls(child)

    def _on_scroll_content_configured(self, _event=None) -> None:
        self._update_scroll_region()

    def _on_scroll_canvas_configured(self, _event: tk.Event) -> None:
        self._update_scroll_region()

    def _update_scroll_region(self) -> None:
        if not hasattr(self, "_content_canvas") or not hasattr(self, "_content_window"):
            return
        viewport = self._content_canvas.master
        width, height = viewport.winfo_width(), viewport.winfo_height()
        if width <= 1 or height <= 1:
            return
        content_width = self._content_host.winfo_reqwidth()
        content_height = self._content_host.winfo_reqheight()
        vwidth = self._content_vscrollbar.winfo_reqwidth()
        hheight = self._content_hscrollbar.winfo_reqheight()
        # Derive visibility from the full viewport, not a canvas that has
        # already lost width/height to whichever scrollbar was mapped first.
        horizontal = content_width > width
        vertical = content_height > height - (hheight if horizontal else 0)
        horizontal = horizontal or (vertical and content_width > width - vwidth)
        window_width = max(content_width, width - (vwidth if vertical else 0))
        window_height = max(content_height, height - (hheight if horizontal else 0))
        extent = (window_width, window_height)
        if extent != getattr(self, "_content_extent", None):
            self._content_extent = extent
            self._content_canvas.itemconfigure(self._content_window, width=window_width, height=window_height)
            self._content_canvas.configure(scrollregion=(0, 0, window_width, window_height))
        self._set_scrollbar_visibility(self._content_vscrollbar, vertical, row=0, column=1, sticky="ns")
        self._set_scrollbar_visibility(self._content_hscrollbar, horizontal, row=1, column=0, sticky="ew")

    def _set_scrollbar_visibility(self, scrollbar: ttk.Scrollbar, visible: bool, *, row: int, column: int, sticky: str) -> None:
        managed = scrollbar.winfo_manager() == "grid"
        if visible and not managed:
            scrollbar.grid(row=row, column=column, sticky=sticky)
        elif not visible and managed:
            scrollbar.grid_remove()

    def _bind_mousewheel(self, widget: tk.Widget) -> None:
        widget.bind("<MouseWheel>", self._on_mousewheel, add="+")
        widget.bind("<Button-4>", self._on_mousewheel, add="+")
        widget.bind("<Button-5>", self._on_mousewheel, add="+")

    def _bind_mousewheel_recursive(self, widget: tk.Widget) -> None:
        self._bind_mousewheel(widget)
        for child in widget.winfo_children():
            self._bind_mousewheel_recursive(child)

    def _on_xscroll(self, first: str, last: str) -> None:
        self._content_hscrollbar.set(first, last)

    def _on_yscroll(self, first: str, last: str) -> None:
        self._content_vscrollbar.set(first, last)

    def _on_mousewheel(self, event: tk.Event) -> None:
        if not hasattr(self, "_content_canvas") or not self._content_vscrollbar.winfo_ismapped():
            return
        if getattr(event, "num", None) == 4:
            delta = -3
        elif getattr(event, "num", None) == 5:
            delta = 3
        else:
            delta = -1 * int(event.delta / 120)
        first, last = self._content_canvas.yview()
        if (delta < 0 and first <= 0) or (delta > 0 and last >= 1):
            return
        self._content_canvas.yview_scroll(delta, "units")

    def _build_section_frame(self, title: str, description: str) -> ttk.Frame:
        frame = ttk.Frame(self._content_host, style="SettingsCard.TFrame", padding=(28, 24, 28, 28))
        frame.grid(row=0, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text=title, style="SettingsSectionTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(frame, text=description, style="SettingsHint.TLabel").grid(row=1, column=0, sticky="w", pady=(6, 22))
        return frame

    def _build_general_section(self) -> ttk.Frame:
        frame = self._build_section_frame("Allgemein", "Globale Vorgaben für Auswahl, Host-Checks und Baumzustand.")
        form = ttk.Frame(frame, style="SettingsGroup.TFrame", padding=(16, 12))
        form.grid(row=2, column=0, sticky="nw", pady=(0, 4))
        form.columnconfigure(0, minsize=220)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Standardbenutzer:").grid(row=0, column=0, sticky="w", pady=6, padx=(0, 12))
        self._default_user_combo = ttk.Combobox(form, textvariable=self._default_user_var, state="readonly", width=32)
        self._default_user_combo.grid(row=0, column=1, sticky="ew", pady=6)
        ttk.Label(form, text="Hosts prüfen Timeout (s):").grid(row=1, column=0, sticky="w", pady=6, padx=(0, 12))
        ttk.Entry(form, textvariable=self._host_timeout_var, width=10).grid(row=1, column=1, sticky="w", pady=6)
        ttk.Label(form, text="Ordner beim Start:").grid(row=2, column=0, sticky="w", pady=6, padx=(0, 12))
        self._startup_expand_combo = ttk.Combobox(form, textvariable=self._startup_expand_var, values=list(self.STARTUP_LABELS.values()), state="readonly", width=32)
        self._startup_expand_combo.grid(row=2, column=1, sticky="ew", pady=6)
        return frame

    def _build_sources_section(self) -> ttk.Frame:
        frame = self._build_section_frame("Quellen / Ansicht", "Steuert nur, was in der Hauptansicht angezeigt wird. Nichts davon löscht Verbindungen.")
        items = [
            ("show_winscp", "WinSCP", "Standardmäßig an"),
            ("show_ssh_config", "SSH Config", "Standardmäßig an"),
            ("show_filezilla_config", "FileZilla Config", "Neuer Weg, standardmäßig aus"),
            ("show_app_connections", "Eigene App-Verbindungen", "Standardmäßig an"),
            ("show_favorites", "Favoriten", "Eigener Bereich oben im Tree"),
            ("show_recent", "Zuletzt verwendet", "Die letzten geöffneten Verbindungen"),
        ]
        grid = ttk.Frame(frame, style="SettingsGroup.TFrame", padding=(16, 14))
        grid.grid(row=2, column=0, sticky="nw", pady=(0, 4))
        for row, (key, label, hint) in enumerate(items):
            var = tk.BooleanVar()
            self._source_visibility_vars[key] = var
            ttk.Checkbutton(grid, text=label, variable=var, command=self._on_source_visibility_changed).grid(row=row * 2, column=0, sticky="w", pady=(0, 2))
            ttk.Label(grid, text=hint, style="SettingsHint.TLabel").grid(row=row * 2 + 1, column=0, sticky="w", pady=(0, 8), padx=(24, 0))
        import_grid = ttk.LabelFrame(frame, text="Import-Optionen", style="SettingsGroup.TLabelframe", padding=(16, 12))
        import_grid.grid(row=3, column=0, sticky="ew", pady=(18, 0))
        ttk.Checkbutton(
            import_grid,
            text="WinSCP-Benutzer importieren",
            variable=self._winscp_include_username_var,
            command=self._on_import_settings_changed,
        ).grid(row=0, column=0, sticky="w", pady=(0, 4))
        ttk.Checkbutton(
            import_grid,
            text="FileZilla-Benutzer importieren",
            variable=self._filezilla_include_username_var,
            command=self._on_import_settings_changed,
        ).grid(row=1, column=0, sticky="w", pady=(0, 4))
        ttk.Label(
            import_grid,
            text="Aus = importierte User ignorieren; feste Benutzer kannst du danach in der App setzen.",
            style="SettingsHint.TLabel",
        ).grid(row=2, column=0, sticky="w", pady=(4, 0), padx=(24, 0))

        winscp_grid = ttk.LabelFrame(frame, text="WinSCP öffnen", style="SettingsGroup.TLabelframe", padding=(16, 12))
        winscp_grid.grid(row=4, column=0, sticky="ew", pady=(18, 0))
        winscp_grid.columnconfigure(0, minsize=220)
        winscp_grid.columnconfigure(1, minsize=360)
        ttk.Label(winscp_grid, text="Verhalten:", style="SettingsValue.TLabel").grid(row=0, column=0, sticky="w", pady=6, padx=(0, 12))
        self._winscp_open_mode_combo = ttk.Combobox(
            winscp_grid,
            textvariable=self._winscp_open_mode_var,
            values=list(self.WINSCP_OPEN_MODE_LABELS.values()),
            state="readonly",
            width=42,
        )
        self._winscp_open_mode_combo.grid(row=0, column=1, sticky="ew", pady=6)
        ttk.Label(
            winscp_grid,
            text="Default: Tabs. Für einzelne Fenster wird WinSCP mit /newinstance gestartet.",
            style="SettingsHint.TLabel",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0), padx=(24, 0))
        self._add_section_tools(frame, 5, "sources")
        return frame

    def _build_appearance_section(self) -> ttk.Frame:
        frame = self._build_section_frame("Design", "Wähle das Farbschema und die Akzentfarbe für alle Ansichten.")
        grid = ttk.Frame(frame, style="SettingsPanel.TFrame")
        grid.grid(row=2, column=0, sticky="nw")
        grid.columnconfigure(0, minsize=220)
        grid.columnconfigure(1, minsize=260)

        ttk.Label(grid, text="Theme:", style="SettingsValue.TLabel").grid(row=0, column=0, sticky="nw", pady=6, padx=(0, 12))
        theme_list = tk.Listbox(grid, height=len(self.THEME_LABELS), exportselection=False, activestyle="none")
        theme_list.grid(row=0, column=1, sticky="ew", pady=6)
        for label in self.THEME_LABELS.values():
            theme_list.insert("end", label)
        theme_list.bind("<<ListboxSelect>>", self._on_theme_list_selected)
        self._theme_list = theme_list

        ttk.Label(grid, text="Akzentfarbe:", style="SettingsValue.TLabel").grid(row=1, column=0, sticky="nw", pady=(16, 6), padx=(0, 12))
        accent_list = tk.Listbox(grid, height=12, exportselection=False, activestyle="none")
        accent_list.grid(row=1, column=1, sticky="ew", pady=(16, 6))
        for index, (name, hex_color, _swatch) in enumerate(self.ACCENT_COLORS):
            accent_list.insert("end", f"■ {name}  {hex_color}")
            accent_list.itemconfig(index, foreground=hex_color, selectforeground="#ffffff")
        accent_list.bind("<<ListboxSelect>>", self._on_accent_list_selected)
        self._accent_list = accent_list

        font_form = ttk.Frame(frame, style="SettingsPanel.TFrame")
        font_form.grid(row=3, column=0, sticky="nw", pady=(20, 0))
        font_form.columnconfigure(0, minsize=220)
        font_form.columnconfigure(1, minsize=180)
        ttk.Label(font_form, text="UI-Schriftart:", style="SettingsValue.TLabel").grid(row=0, column=0, sticky="w", pady=6, padx=(0, 12))
        self._ui_font_family_combo = ttk.Combobox(font_form, textvariable=self._ui_font_family_var, values=self.FONT_FAMILIES, state="readonly", width=24)
        self._ui_font_family_combo.grid(row=0, column=1, sticky="ew", pady=6)
        self._ui_font_family_combo.bind("<<ComboboxSelected>>", self._on_appearance_changed)
        ttk.Label(font_form, text="UI-Schriftgröße:", style="SettingsValue.TLabel").grid(row=1, column=0, sticky="w", pady=6, padx=(0, 12))
        self._ui_font_size_spin = ttk.Spinbox(font_form, from_=8, to=14, textvariable=self._ui_font_size_var, width=8, command=self._on_appearance_changed)
        self._ui_font_size_spin.grid(row=1, column=1, sticky="w", pady=6)
        self._ui_font_size_spin.bind("<KeyRelease>", self._on_appearance_changed)
        ttk.Label(font_form, text="Tree-Schriftart:", style="SettingsValue.TLabel").grid(row=2, column=0, sticky="w", pady=(16, 6), padx=(0, 12))
        self._tree_font_family_combo = ttk.Combobox(font_form, textvariable=self._tree_font_family_var, values=self.FONT_FAMILIES, state="readonly", width=24)
        self._tree_font_family_combo.grid(row=2, column=1, sticky="ew", pady=(16, 6))
        self._tree_font_family_combo.bind("<<ComboboxSelected>>", self._on_appearance_changed)
        ttk.Label(font_form, text="Tree-Schriftgröße:", style="SettingsValue.TLabel").grid(row=3, column=0, sticky="w", pady=6, padx=(0, 12))
        self._tree_font_size_spin = ttk.Spinbox(font_form, from_=8, to=16, textvariable=self._tree_font_size_var, width=8, command=self._on_appearance_changed)
        self._tree_font_size_spin.grid(row=3, column=1, sticky="w", pady=6)
        self._tree_font_size_spin.bind("<KeyRelease>", self._on_appearance_changed)
        ttk.Label(font_form, text="Tree-Zeilenhöhe:", style="SettingsValue.TLabel").grid(row=4, column=0, sticky="w", pady=6, padx=(0, 12))
        self._tree_row_height_spin = ttk.Spinbox(font_form, from_=22, to=44, textvariable=self._tree_row_height_var, width=8, command=self._on_appearance_changed)
        self._tree_row_height_spin.grid(row=4, column=1, sticky="w", pady=6)
        self._tree_row_height_spin.bind("<KeyRelease>", self._on_appearance_changed)

        ttk.Label(frame, text="Hinweis: Bei manchen nativen Windows-Menüs greift Tkinter-Design nur eingeschränkt.", style="SettingsHint.TLabel").grid(row=4, column=0, sticky="w", pady=(14, 0))
        self._add_section_tools(frame, 5, "appearance")
        return frame

    def _add_section_tools(self, frame: ttk.Frame, row: int, section: str) -> None:
        tools = ttk.Frame(frame, style="SettingsPanel.TFrame")
        tools.grid(row=row, column=0, sticky="w", pady=(18, 0))
        ttk.Button(tools, text="Gespeicherten Stand wiederherstellen", command=lambda s=section: self._restore_section(s)).pack(side="left")
        ttk.Button(tools, text="Bereich zurücksetzen", command=lambda s=section: self._reset_section(s)).pack(side="left", padx=(8, 0))

    def _build_users_section(self) -> ttk.Frame:
        frame = self._build_section_frame("Schnellauswahl-Benutzer", "Ein Benutzer pro Zeile. Reihenfolge bleibt erhalten und wird in den Dialogen genutzt.")
        self._quick_users_text = scrolledtext.ScrolledText(frame, wrap="word", height=18)
        self._quick_users_text.grid(row=2, column=0, sticky="nsew")
        frame.rowconfigure(2, weight=1)
        return frame

    def _build_presets_section(self):
        frame = self._build_section_frame("Tunnel / Dienste", "Vorgaben bearbeiten, erweitern oder entfernen. Freie Eingaben bleiben möglich.")
        ttk.Label(frame, text="Tunnel: je Zeile Name | lokaler Port | Zielport").grid(row=2, column=0, sticky="w")
        self._tunnel_presets_text = scrolledtext.ScrolledText(frame, height=8, wrap="none")
        self._tunnel_presets_text.grid(row=3, column=0, sticky="ew", pady=8)
        ttk.Label(frame, text="Dienste: ein Dienstname je Zeile").grid(row=4, column=0, sticky="w")
        self._service_presets_text = scrolledtext.ScrolledText(frame, height=8)
        self._service_presets_text.grid(row=5, column=0, sticky="ew", pady=8)
        return frame

    def _build_toolbar_section(self) -> ttk.Frame:
        frame = self._build_section_frame("Toolbar", "Lege fest, welche Buttons oben sichtbar sind. Änderungen wirken direkt.")
        grid = ttk.Frame(frame, style="SettingsPanel.TFrame")
        grid.grid(row=2, column=0, sticky="nw")
        grid.columnconfigure(0, minsize=260)
        grid.columnconfigure(1, minsize=260)
        toolbar_items = [
            ("show_select_all", "Alle auswählen"),
            ("show_deselect_all", "Alle abwählen"),
            ("show_expand_all", "Ausklappen"),
            ("show_collapse_all", "Einklappen"),
            ("show_add_connection", "+ Verbindung"),
            ("show_reload", "Neu laden"),
            ("show_open_tunnel", "Tunnel öffnen…"),
            ("show_run_remote_command", "Befehl ausführen…"),
            ("show_deploy_certificate_files", "Dateien übertragen…"),
            ("show_replace_certificates", "Zertifikate ersetzen…"),
            ("show_check_hosts", "Hosts prüfen"),
            ("show_restart_servers", "Server neu starten…"),
        ]
        for idx, (key, label) in enumerate(toolbar_items):
            var = tk.BooleanVar()
            self._toolbar_vars[key] = var
            ttk.Checkbutton(grid, text=label, variable=var, command=self._on_toolbar_changed).grid(row=idx // 2, column=idx % 2, sticky="w", padx=(0, 28), pady=6)

        extras = ttk.LabelFrame(frame, text="Einzelne Aktionen als Schnellauswahl", padding=10)
        extras.grid(row=3, column=0, sticky="ew", pady=12)
        extras.columnconfigure(0, weight=1)
        self._extra_toolbar_vars = {key: tk.BooleanVar(self) for key in self._app._extra_toolbar_catalog}
        self._toolbar_query = tk.StringVar(self)
        search = ttk.Frame(extras)
        search.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        search.columnconfigure(1, weight=1)
        ttk.Label(search, text="Aktionen suchen:").grid(row=0, column=0, padx=(0, 8))
        ttk.Entry(search, textvariable=self._toolbar_query).grid(row=0, column=1, sticky="ew")
        tree = self._extra_toolbar_tree = ttk.Treeview(extras, columns=("action",), show="tree headings",
                                                      height=8, selectmode="browse")
        tree.heading("#0", text="An", anchor="center")
        tree.column("#0", width=42, minwidth=42, stretch=False, anchor="center")
        tree.heading("action", text="Aktion", anchor="w")
        tree.column("action", width=490, minwidth=160)
        tree.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(extras, command=tree.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        tree.configure(yscrollcommand=scrollbar.set)
        ttk.Label(extras, text="Klick auf An oder Leertaste schaltet die Aktion um.", style="SettingsHint.TLabel").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

        def toggle(event):
            item = tree.identify_row(event.y) if event.type == tk.EventType.ButtonPress else tree.focus()
            if event.type == tk.EventType.ButtonPress and tree.identify_column(event.x) != "#0":
                return None
            if item:
                key = self._extra_toolbar_visible[item]
                var = self._extra_toolbar_vars[key]
                var.set(not var.get())
                tree.item(item, text="✓" if var.get() else "○")
                tree.focus(item)
                tree.selection_set(item)
                self._on_toolbar_changed()
                return "break"
            return None

        tree.bind("<Button-1>", toggle)
        tree.bind("<space>", toggle)
        self._toolbar_query.trace_add("write", self._render_extra_toolbar)
        self._add_section_tools(frame, 4, "toolbar")
        return frame

    def _render_extra_toolbar(self, *_):
        tree = self._extra_toolbar_tree
        query = self._toolbar_query.get().casefold().split()
        focus_key = getattr(self, "_extra_toolbar_visible", {}).get(tree.focus())
        if children := tree.get_children():
            tree.delete(*children)
        self._extra_toolbar_visible = {}
        for index, (key, (label, _)) in enumerate(self._app._extra_toolbar_catalog.items()):
            if all(word in label.casefold() for word in query):
                item = str(index)
                self._extra_toolbar_visible[item] = key
                tree.insert("", "end", iid=item, text="✓" if self._extra_toolbar_vars[key].get() else "○", values=(label,))
                if key == focus_key:
                    tree.focus(item)
                    tree.selection_set(item)
        tree.yview_moveto(0)

    def _build_columns_section(self) -> ttk.Frame:
        frame = self._build_section_frame("Spalten", "Lege fest, welche Tabellenspalten sichtbar sind und ziehe die sichtbaren Header in die gewünschte Reihenfolge.")
        visibility = ttk.Frame(frame, style="SettingsPanel.TFrame")
        visibility.grid(row=2, column=0, sticky="nw")
        column_items = [
            ("show_username_column", "Benutzer"),
            ("show_hostname_column", "Hostname"),
            ("show_port_column", "Port"),
            ("show_notes_column", "Notizen"),
        ]
        for idx, (key, label) in enumerate(column_items):
            var = tk.BooleanVar()
            self._toolbar_vars[key] = var
            ttk.Checkbutton(visibility, text=label, variable=var, command=self._on_column_visibility_changed).grid(row=0, column=idx, sticky="w", padx=(0, 18), pady=6)

        order_frame = ttk.Frame(frame, style="SettingsPanel.TFrame")
        order_frame.grid(row=3, column=0, sticky="ew", pady=(20, 0))
        ttk.Label(order_frame, text="Reihenfolge der sichtbaren Spalten:", style="SettingsValue.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        self._column_order_frame = ttk.Frame(order_frame, style="SettingsPanel.TFrame")
        self._column_order_frame.grid(row=1, column=0, sticky="w")
        self._column_order_keys: list[str] = []
        self._column_header_widgets: dict[object, str] = {}
        self._drag_column_key: str | None = None
        ttk.Label(order_frame, text="Tipp: Header mit gedrückter Maustaste nach links/rechts ziehen.", style="SettingsHint.TLabel").grid(row=2, column=0, sticky="w", pady=(10, 0))
        self._add_section_tools(frame, 4, "columns")
        return frame

    def _build_terminal_section(self) -> ttk.Frame:
        frame = self._build_section_frame("Terminal", "Legt fest, wo normale SSH-Verbindungen geöffnet werden.")
        form = ttk.Frame(frame, style="SettingsPanel.TFrame")
        form.grid(row=2, column=0, sticky="nw")
        form.columnconfigure(0, minsize=220)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="SSH-Verbindungen öffnen in:").grid(row=0, column=0, sticky="w", pady=6, padx=(0, 12))
        self._ssh_open_mode_combo = ttk.Combobox(
            form,
            textvariable=self._ssh_open_mode_var,
            values=list(self.SSH_OPEN_MODE_LABELS.values()),
            state="readonly",
            width=52,
        )
        self._ssh_open_mode_combo.grid(row=0, column=1, sticky="ew", pady=6)
        ttk.Label(form, text="Windows-Terminal-Profil:").grid(row=1, column=0, sticky="w", pady=6, padx=(0, 12))
        ttk.Entry(form, textvariable=self._profile_name_var, width=32).grid(row=1, column=1, sticky="ew", pady=6)
        ttk.Checkbutton(form, text="Tab-Farben an Windows Terminal übergeben", variable=self._use_tab_color_var).grid(row=2, column=0, columnspan=2, sticky="w", pady=6)
        ttk.Label(form, text="Windows-Terminal-Tab-Titel:").grid(row=3, column=0, sticky="w", pady=6, padx=(0, 12))
        self._title_mode_combo = ttk.Combobox(form, textvariable=self._title_mode_var, values=list(self.TITLE_MODE_LABELS.values()), state="readonly", width=32)
        self._title_mode_combo.grid(row=3, column=1, sticky="ew", pady=6)
        ttk.Label(
            form,
            text="Herdr App: Bereich „SSH Manager“, je Verbindung ein benannter Tab.\n"
                 "Bisheriges Herdr: Workspace „SSH Manager“. Profil, Farben und Titeloptionen gelten für Windows Terminal.",
            style="SettingsHint.TLabel",
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))
        return frame

    def _build_shortcuts_section(self) -> ttk.Frame:
        from .shortcuts import DEFAULT_ACTION_ORDER, default_shortcuts, normalize_shortcut

        frame = self._build_section_frame(
            "Tastenkürzel",
            "Klick auf ein Feld und drücke die gewünschte Taste. Esc bricht ab, Backspace löscht die Bindung.",
        )
        host = ttk.Frame(frame, style="SettingsPanel.TFrame")
        host.grid(row=2, column=0, sticky="nw")
        host.columnconfigure(0, minsize=260)
        host.columnconfigure(1, minsize=180)
        host.columnconfigure(2, weight=1)

        self._shortcut_rows: dict[str, dict] = {}
        self._shortcut_values: dict[str, str] = {}
        # Capture-state for the currently active editor.
        self._shortcut_capture_action: str | None = None

        for idx, (action_id, label, default) in enumerate(DEFAULT_ACTION_ORDER):
            ttk.Label(host, text=label).grid(row=idx, column=0, sticky="w", pady=4, padx=(0, 12))
            entry = tk.Entry(host, width=20, justify="center")
            entry.grid(row=idx, column=1, sticky="w", pady=4, padx=(0, 12))
            entry.bind("<Button-1>", lambda _e, a=action_id: self._start_shortcut_capture(a))
            entry.bind("<FocusOut>", lambda _e, a=action_id: self._cancel_shortcut_capture(a))
            entry.bind("<Key>", lambda e, a=action_id: self._on_shortcut_keypress(e, a))
            entry.configure(state="readonly")

            reset_btn = ttk.Button(host, text="Reset", width=8,
                                    command=lambda a=action_id, d=default: self._reset_shortcut(a, d))
            reset_btn.grid(row=idx, column=2, sticky="w", pady=4)
            self._shortcut_rows[action_id] = {"entry": entry, "default": default, "label": label}

        self._add_section_tools(frame, 3, "shortcuts")
        return frame

    def _shortcut_display(self, action_id: str) -> str:
        from .shortcuts import normalize_shortcut

        value = self._shortcut_values.get(action_id, "")
        return normalize_shortcut(value) or "—"

    def _refresh_shortcut_entry(self, action_id: str) -> None:
        row = self._shortcut_rows.get(action_id)
        if not row:
            return
        entry: tk.Entry = row["entry"]
        entry.configure(state="normal")
        entry.delete(0, "end")
        entry.insert(0, self._shortcut_display(action_id))
        entry.configure(state="readonly")

    def _refresh_all_shortcut_entries(self) -> None:
        for action_id in self._shortcut_rows:
            self._refresh_shortcut_entry(action_id)

    def _start_shortcut_capture(self, action_id: str) -> None:
        row = self._shortcut_rows.get(action_id)
        if not row:
            return
        # End any previous capture first.
        if self._shortcut_capture_action and self._shortcut_capture_action != action_id:
            self._cancel_shortcut_capture(self._shortcut_capture_action)
        self._shortcut_capture_action = action_id
        entry: tk.Entry = row["entry"]
        entry.configure(state="normal")
        entry.delete(0, "end")
        entry.insert(0, "Drücke Taste…")
        entry.configure(state="readonly")
        entry.focus_set()

    def _cancel_shortcut_capture(self, action_id: str) -> None:
        if self._shortcut_capture_action != action_id:
            return
        self._shortcut_capture_action = None
        self._refresh_shortcut_entry(action_id)

    def _reset_shortcut(self, action_id: str, default: str) -> None:
        from .shortcuts import find_conflict

        # Check whether the default would conflict with another active binding.
        candidate_mapping = dict(self._shortcut_values)
        candidate_mapping[action_id] = default
        conflict = find_conflict(action_id, default, {k: v for k, v in candidate_mapping.items() if k != action_id})
        if conflict:
            other_label = self._shortcut_rows.get(conflict, {}).get("label", conflict)
            messagebox.showwarning(
                "Konflikt",
                f"Der Default '{default}' ist aktuell von '{other_label}' belegt.",
                parent=self,
            )
            return
        self._shortcut_values[action_id] = default
        self._refresh_shortcut_entry(action_id)
        self._apply_shortcuts_preview()

    def _on_shortcut_keypress(self, event: tk.Event, action_id: str) -> str:
        if self._shortcut_capture_action != action_id:
            return "break"
        keysym = event.keysym
        if keysym == "Escape":
            self._cancel_shortcut_capture(action_id)
            return "break"
        if keysym in ("BackSpace", "Delete"):
            self._shortcut_values[action_id] = ""
            self._shortcut_capture_action = None
            self._refresh_shortcut_entry(action_id)
            self._apply_shortcuts_preview()
            return "break"
        # Ignore lone modifier presses; wait for the actual key.
        if keysym in ("Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R",
                     "Meta_L", "Meta_R", "Super_L", "Super_R"):
            return "break"
        candidate = self._event_to_shortcut_string(event)
        if not candidate:
            return "break"
        self._try_assign_shortcut(action_id, candidate)
        return "break"

    def _event_to_shortcut_string(self, event: tk.Event) -> str:

        mods: list[str] = []
        state = int(getattr(event, "state", 0) or 0)
        # X11 modifier state bits: 0x0004 Control, 0x0001 Shift, 0x0008 Alt(Mod1), 0x40000 Super.
        if state & 0x0004:
            mods.append("Ctrl")
        if state & 0x0001:
            mods.append("Shift")
        if state & 0x20000 or state & 0x0008:
            mods.append("Alt")
        keysym = event.keysym
        # Skip pure-modifier sym as key.
        if keysym in {"Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R"}:
            return ""
        # Normalise common keysyms to human-readable form.
        key = keysym
        replacements = {
            "Return": "Enter",
            "Escape": "Esc",
            "BackSpace": "Backspace",
            "Prior": "PageUp",
            "Next": "PageDown",
            "comma": ",",
            "period": ".",
            "semicolon": ";",
            "slash": "/",
            "minus": "-",
            "plus": "+",
            "space": "Space",
        }
        key = replacements.get(key, key)
        if len(key) == 1 and key.isalpha():
            key = key.upper()
            # Tk reports Shift+letter as the lowercase keysym + Shift state.
            # If Shift is *only* used to produce that letter, drop it (Ctrl+A vs Ctrl+Shift+A both produce 'A').
            if "Shift" in mods and not mods[0] == "Shift":
                # Keep Shift only when there is another modifier besides Shift+letter,
                # i.e. when the user really wants Ctrl+Shift+A.
                pass
        return "+".join(mods + [key]) if mods else key

    def _try_assign_shortcut(self, action_id: str, candidate: str) -> None:
        from .shortcuts import find_conflict, normalize_shortcut

        normalised = normalize_shortcut(candidate)
        if not normalised:
            messagebox.showwarning("Tastenkürzel", f"'{candidate}' konnte nicht interpretiert werden.", parent=self)
            self._cancel_shortcut_capture(action_id)
            return
        existing_mapping = {k: v for k, v in self._shortcut_values.items() if k != action_id}
        conflict = find_conflict(action_id, candidate, existing_mapping)
        if conflict:
            other_label = self._shortcut_rows.get(conflict, {}).get("label", conflict)
            messagebox.showwarning(
                "Konflikt",
                f"'{normalised}' ist bereits '{other_label}' zugewiesen. Bitte erst dort entfernen.",
                parent=self,
            )
            self._cancel_shortcut_capture(action_id)
            return
        self._shortcut_values[action_id] = candidate
        self._shortcut_capture_action = None
        self._refresh_shortcut_entry(action_id)
        self._apply_shortcuts_preview()

    def _apply_shortcuts_preview(self) -> None:
        """Push the in-progress mapping to the live ShortcutManager."""
        manager = getattr(self._app, "_shortcut_manager", None)
        if manager is not None:
            manager.apply_bindings(dict(self._shortcut_values))

    def _collect_shortcut_mapping(self) -> dict[str, str]:
        from .shortcuts import merge_with_defaults

        return merge_with_defaults(dict(getattr(self, "_shortcut_values", {})))

    def _build_transfer_section(self) -> ttk.Frame:
        frame = self._build_section_frame("Export / Import", "Speichere deine Einstellungen separat oder lade sie aus einer JSON-Datei wieder ein.")
        ttk.Button(frame, text="Einstellungen exportieren…", command=self._export_settings).grid(row=2, column=0, sticky="w", pady=(0, 8))
        ttk.Button(frame, text="Einstellungen importieren…", command=self._import_settings).grid(row=3, column=0, sticky="w")
        return frame

    def _build_reset_section(self) -> ttk.Frame:
        frame = self._build_section_frame("Zurücksetzen", "Trenne dauerhaft gespeicherte Einstellungen sauber vom aktuellen Ansichts-Zustand.")
        danger_zone = ttk.LabelFrame(frame, text="Gefahrenbereich", style="DangerZone.TLabelframe", padding=14)
        danger_zone.grid(row=2, column=0, sticky="ew")
        danger_zone.columnconfigure(0, weight=1)
        ttk.Label(
            danger_zone,
            text="Diese Aktionen überschreiben gespeicherte Anpassungen. Verbindungen und externe Quelldaten bleiben erhalten.",
            style="DangerZone.TLabel",
            wraplength=680,
            justify="left",
        ).grid(row=0, column=0, sticky="w", pady=(0, 12))
        ttk.Button(
            danger_zone,
            text="Einstellungen zurücksetzen",
            command=self._reset_settings,
            style="Danger.TButton",
        ).grid(row=1, column=0, sticky="w", pady=(0, 8))
        ttk.Button(
            danger_zone,
            text="Farben und Ordner auf Startzustand zurücksetzen",
            command=self._reset_view_state,
            style="Danger.TButton",
        ).grid(row=2, column=0, sticky="w")
        return frame

    def _export_settings(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Einstellungen exportieren",
            defaultextension=".json",
            filetypes=[("JSON-Dateien", "*.json"), ("Alle Dateien", "*.*")],
            initialfile="ssh-manager-settings.json",
        )
        if not path:
            return
        try:
            settings = self._collect_settings()
            atomic_write_text(Path(path), json.dumps(settings_to_dict(settings), ensure_ascii=False, indent=2))
        except (OSError, ValueError, TypeError) as e:
            messagebox.showerror("Export fehlgeschlagen", f"Datei konnte nicht gespeichert werden:\n{e}", parent=self)
            return
        ToastNotification(self._app, "Einstellungen exportiert")

    def _import_settings(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Einstellungen importieren",
            filetypes=[("JSON-Dateien", "*.json"), ("Alle Dateien", "*.*")],
        )
        if not path:
            return
        try:
            settings = load_settings_from_path(Path(path), require_settings=True)
        except (OSError, json.JSONDecodeError, ValueError, TypeError, AttributeError) as e:
            messagebox.showerror("Import fehlgeschlagen", f"Datei konnte nicht gelesen werden:\n{e}", parent=self)
            return
        from .actions_ui import apply_settings

        apply_settings(self._app, settings)
        self.load_from_app()
        ToastNotification(self._app, "Einstellungen importiert")

    def _show_main_view(self) -> None:
        from .actions_ui import show_main_view

        show_main_view(self._app)

    def _cancel_and_show_main_view(self) -> None:
        from .actions_ui import preview_appearance, preview_source_visibility, preview_toolbar_visibility, show_main_view

        persisted = deepcopy(getattr(self._app, "_persisted_settings", self._app.settings))
        preview_appearance(self._app, persisted.appearance)
        preview_toolbar_visibility(self._app, persisted.toolbar)
        preview_source_visibility(self._app, persisted.source_visibility)
        self._app.settings = deepcopy(persisted)
        from .ui import reapply_shortcut_bindings
        reapply_shortcut_bindings(self._app)
        self.load_from_app()
        show_main_view(self._app)

    def _show_section(self, key: str) -> None:
        self._active_section = key
        labels = {
            "general": "Allgemein",
            "sources": "Quellen / Ansicht",
            "appearance": "Design",
            "users": "Schnellauswahl-Benutzer",
            "toolbar": "Toolbar",
            "presets": "Tunnel / Dienste",
            "columns": "Spalten",
            "terminal": "Terminal",
            "shortcuts": "Tastenkürzel",
            "transfer": "Export / Import",
            "reset": "Zurücksetzen",
        }
        for section_key, frame in self._section_frames.items():
            if section_key == key:
                frame.grid()
            else:
                frame.grid_remove()
        for section_key, button in self._nav_buttons.items():
            button.configure(
                text=labels[section_key],
                style="SettingsNavActive.TButton" if section_key == key else "SettingsNav.TButton",
            )
        self._content_canvas.xview_moveto(0)
        self._content_canvas.yview_moveto(0)
        self.after_idle(self._update_scroll_region)
        if key == "toolbar" and hasattr(self, "_extra_toolbar_tree"):
            self._render_extra_toolbar()

    def load_from_app(self) -> None:
        settings = self._app.settings
        self._tunnel_presets_text.delete("1.0", "end")
        self._tunnel_presets_text.insert("1.0", "\n".join(f"{r['name']} | {r['local']} | {r['remote']}" for r in settings.tunnel_presets))
        self._service_presets_text.delete("1.0", "end")
        self._service_presets_text.insert("1.0", "\n".join(settings.service_presets))
        self._quick_users_text.delete("1.0", "end")
        self._quick_users_text.insert("1.0", "\n".join(settings.quick_users))
        self._default_user_combo.configure(values=settings.quick_users)
        self._default_user_var.set(settings.default_user)
        self._host_timeout_var.set(str(settings.host_check_timeout_seconds))
        self._startup_expand_var.set(self.STARTUP_LABELS.get(settings.startup_expand_mode, self.STARTUP_LABELS["remember"]))
        for key, var in self._toolbar_vars.items():
            var.set(bool(getattr(settings.toolbar, key)))
        for key, var in self._extra_toolbar_vars.items():
            var.set(key in settings.toolbar.extra_actions)
        if self._active_section == "toolbar":
            self._render_extra_toolbar()
        self._column_order_keys = self._visible_column_order(settings.toolbar)
        self._render_column_order_headers()
        for key, var in self._source_visibility_vars.items():
            var.set(bool(getattr(settings.source_visibility, key)))
        self._profile_name_var.set(settings.windows_terminal.profile_name)
        self._use_tab_color_var.set(settings.windows_terminal.use_tab_color)
        self._title_mode_var.set(self.TITLE_MODE_LABELS.get(settings.windows_terminal.title_mode, self.TITLE_MODE_LABELS["default"]))
        self._ssh_open_mode_var.set(self.SSH_OPEN_MODE_LABELS.get(settings.windows_terminal.ssh_open_mode, self.SSH_OPEN_MODE_LABELS["windows_terminal"]))
        self._winscp_open_mode_var.set(self.WINSCP_OPEN_MODE_LABELS.get(settings.winscp.open_mode, self.WINSCP_OPEN_MODE_LABELS["tabs"]))
        self._winscp_include_username_var.set(settings.import_settings.winscp_include_username)
        self._filezilla_include_username_var.set(settings.import_settings.filezilla_include_username)
        self._set_listbox_selection(self._theme_list, list(self.THEME_LABELS).index(settings.appearance.theme if settings.appearance.theme in self.THEME_LABELS else "default"))
        accent_values = [hex_color for _name, hex_color, _swatch in self.ACCENT_COLORS]
        accent = settings.appearance.accent_color if settings.appearance.accent_color in accent_values else accent_values[0]
        self._set_listbox_selection(self._accent_list, accent_values.index(accent))
        self._ui_font_family_var.set(settings.appearance.ui_font_family)
        self._ui_font_size_var.set(str(settings.appearance.ui_font_size))
        self._tree_font_family_var.set(settings.appearance.tree_font_family)
        self._tree_font_size_var.set(str(settings.appearance.tree_font_size))
        self._tree_row_height_var.set(str(settings.appearance.tree_row_height))
        # Shortcuts.
        from .shortcuts import merge_with_defaults

        self._shortcut_values = dict(merge_with_defaults(getattr(settings, "keyboard_shortcuts", {})))
        if hasattr(self, "_shortcut_rows"):
            self._refresh_all_shortcut_entries()

    def _set_listbox_selection(self, listbox: tk.Listbox, index: int) -> None:
        listbox.selection_clear(0, "end")
        listbox.selection_set(index)
        listbox.activate(index)
        listbox.see(index)

    def _on_theme_list_selected(self, _event=None) -> None:
        selection = self._theme_list.curselection()
        if selection:
            self._theme_var.set(list(self.THEME_LABELS)[selection[0]])
            self._on_appearance_changed()

    def _on_accent_list_selected(self, _event=None) -> None:
        selection = self._accent_list.curselection()
        if selection:
            self._accent_var.set(self.ACCENT_COLORS[selection[0]][1])
            self._on_appearance_changed()

    def _on_appearance_changed(self, _event=None) -> None:
        from .actions_ui import preview_appearance

        preview_appearance(self._app, self._collect_appearance_settings())

    def _on_toolbar_changed(self) -> None:
        from .actions_ui import preview_toolbar_visibility

        preview_toolbar_visibility(self._app, self._collect_toolbar_settings())

    def _column_label(self, key: str) -> str:
        return {
            "username": "Benutzer",
            "notes": "Notiz",
            "hostname": "Hostname",
            "port": "Port",
        }[key]

    def _column_visibility_key(self, column: str) -> str:
        return f"show_{column}_column"

    def _visible_column_order(self, toolbar: ToolbarSettings) -> list[str]:
        valid = ["username", "hostname", "port", "notes"]
        ordered = [column for column in toolbar.column_order if column in valid and getattr(toolbar, self._column_visibility_key(column), False)]
        for column in valid:
            if getattr(toolbar, self._column_visibility_key(column), False) and column not in ordered:
                ordered.append(column)
        return ordered

    def _render_column_order_headers(self) -> None:
        if not hasattr(self, "_column_order_frame"):
            return
        for child in self._column_order_frame.winfo_children():
            child.destroy()
        self._column_header_widgets = {}
        for idx, column in enumerate(self._column_order_keys):
            label = tk.Label(
                self._column_order_frame,
                text=self._column_label(column),
                relief="raised",
                borderwidth=1,
                padx=16,
                pady=7,
                cursor="hand2",
            )
            label.grid(row=0, column=idx, padx=(0, 8), sticky="w")
            self._column_header_widgets[label] = column
            label.bind("<ButtonPress-1>", lambda _e, c=column: self._start_column_drag(c))
            label.bind("<B1-Motion>", self._drag_column_over)
            label.bind("<ButtonRelease-1>", lambda _e: self._end_column_drag())

    def _start_column_drag(self, column: str) -> None:
        self._drag_column_key = column

    def _drag_column_over(self, event: tk.Event) -> None:
        source = self._drag_column_key
        target_widget = event.widget.winfo_containing(event.x_root, event.y_root)
        target_column = self._column_header_widgets.get(target_widget)
        if not source or not target_column or source == target_column or source not in self._column_order_keys or target_column not in self._column_order_keys:
            return
        source_index = self._column_order_keys.index(source)
        target_index = self._column_order_keys.index(target_column)
        self._column_order_keys.pop(source_index)
        self._column_order_keys.insert(target_index, source)
        self._render_column_order_headers()
        self._on_toolbar_changed()

    def _end_column_drag(self) -> None:
        self._drag_column_key = None

    def _on_column_visibility_changed(self) -> None:
        current = self._collect_toolbar_settings()
        self._column_order_keys = self._visible_column_order(current)
        self._render_column_order_headers()
        self._on_toolbar_changed()

    def _collect_toolbar_settings(self) -> ToolbarSettings:
        data = {key: var.get() for key, var in self._toolbar_vars.items()}
        visible_order = [column for column in getattr(self, "_column_order_keys", []) if data.get(self._column_visibility_key(column), False)]
        for column in ["username", "hostname", "port", "notes"]:
            if data.get(self._column_visibility_key(column), False) and column not in visible_order:
                visible_order.append(column)
        data["column_order"] = visible_order
        data["extra_actions"] = [key for key, var in self._extra_toolbar_vars.items() if var.get()]
        return ToolbarSettings(**data)

    def _collect_source_visibility_settings(self) -> SourceVisibilitySettings:
        return SourceVisibilitySettings(**{key: var.get() for key, var in self._source_visibility_vars.items()})

    def _collect_appearance_settings(self) -> AppearanceSettings:
        if not hasattr(self, "_theme_list") or not hasattr(self, "_accent_list"):
            return AppearanceSettings()
        theme_selection = self._theme_list.curselection()
        theme_keys = list(self.THEME_LABELS)
        theme = theme_keys[theme_selection[0]] if theme_selection else "default"
        accent_selection = self._accent_list.curselection()
        accent = self.ACCENT_COLORS[accent_selection[0]][1] if accent_selection else self.ACCENT_COLORS[0][1]
        def bounded_int(var: tk.StringVar, default: int, low: int, high: int) -> int:
            try:
                return min(high, max(low, int(var.get().strip())))
            except ValueError:
                return default

        ui_font_family = self._ui_font_family_var.get().strip() or "Segoe UI"
        if ui_font_family not in self.FONT_FAMILIES:
            ui_font_family = "Segoe UI"
        tree_font_family = self._tree_font_family_var.get().strip() or "Segoe UI"
        if tree_font_family not in self.FONT_FAMILIES:
            tree_font_family = "Segoe UI"

        return AppearanceSettings(
            theme=theme,
            accent_color=accent,
            ui_font_family=ui_font_family,
            ui_font_size=bounded_int(self._ui_font_size_var, 10, 8, 14),
            tree_font_family=tree_font_family,
            tree_font_size=bounded_int(self._tree_font_size_var, 10, 8, 16),
            tree_row_height=bounded_int(self._tree_row_height_var, 28, 22, 44),
        )

    def _on_source_visibility_changed(self) -> None:
        from .actions_ui import preview_source_visibility

        preview_source_visibility(self._app, self._collect_source_visibility_settings())

    def _on_import_settings_changed(self) -> None:
        self._app.settings.import_settings = ImportSettings(
            winscp_include_username=self._winscp_include_username_var.get(),
            filezilla_include_username=self._filezilla_include_username_var.get(),
        )
        self._on_source_visibility_changed()

    def _collect_settings(self) -> AppSettings:
        from .tool_presets import parse_tunnels, validate_services
        quick_users = [line.strip() for line in self._quick_users_text.get("1.0", "end").splitlines() if line.strip()]
        if not quick_users:
            raise ValueError("Mindestens ein Quick-User ist erforderlich.")
        tunnel_presets = parse_tunnels(self._tunnel_presets_text.get("1.0", "end"))
        service_presets = validate_services([line.strip() for line in self._service_presets_text.get("1.0", "end").splitlines() if line.strip()])
        default_user = self._default_user_var.get().strip() or quick_users[0]
        if default_user not in quick_users:
            default_user = quick_users[0]
        try:
            timeout = max(1, int(self._host_timeout_var.get().strip()))
        except ValueError as e:
            raise ValueError("Timeout muss eine ganze Zahl >= 1 sein.") from e
        startup_expand_mode = next((key for key, label in self.STARTUP_LABELS.items() if label == self._startup_expand_var.get()), "remember")
        title_mode = next((key for key, label in self.TITLE_MODE_LABELS.items() if label == self._title_mode_var.get()), "default")
        ssh_open_mode_label = getattr(getattr(self, "_ssh_open_mode_var", None), "get", lambda: self.SSH_OPEN_MODE_LABELS["windows_terminal"])()
        ssh_open_mode = next((key for key, label in self.SSH_OPEN_MODE_LABELS.items() if label == ssh_open_mode_label), "windows_terminal")
        winscp_open_mode_label = getattr(getattr(self, "_winscp_open_mode_var", None), "get", lambda: self.WINSCP_OPEN_MODE_LABELS["tabs"])()
        winscp_open_mode = next((key for key, label in self.WINSCP_OPEN_MODE_LABELS.items() if label == winscp_open_mode_label), "tabs")
        return AppSettings(
            tunnel_presets=tunnel_presets,
            service_presets=service_presets,
            quick_users=quick_users,
            default_user=default_user,
            toolbar=self._collect_toolbar_settings(),
            host_check_timeout_seconds=timeout,
            startup_expand_mode=startup_expand_mode,
            import_settings=ImportSettings(
                winscp_include_username=getattr(getattr(self, "_winscp_include_username_var", None), "get", lambda: True)(),
                filezilla_include_username=getattr(getattr(self, "_filezilla_include_username_var", None), "get", lambda: True)(),
            ),
            windows_terminal=WindowsTerminalSettings(
                profile_name=self._profile_name_var.get().strip() or "Git Bash",
                use_tab_color=self._use_tab_color_var.get(),
                title_mode=title_mode,
                ssh_open_mode=ssh_open_mode,
            ),
            winscp=WinSCPSettings(open_mode=winscp_open_mode),
            source_visibility=self._collect_source_visibility_settings(),
            appearance=self._collect_appearance_settings(),
            keyboard_shortcuts=self._collect_shortcut_mapping(),
        )

    def _save(self) -> None:
        try:
            settings = self._collect_settings()
        except ValueError as e:
            messagebox.showwarning("Einstellungen", str(e), parent=self)
            return
        from .actions_ui import apply_settings

        apply_settings(self._app, settings)
        self._app._persisted_settings = deepcopy(settings)
        self._show_main_view()

    def _restore_section(self, section: str) -> None:
        persisted = getattr(self._app, "_persisted_settings", self._app.settings)
        from .actions_ui import preview_appearance, preview_source_visibility, preview_toolbar_visibility

        if section == "appearance":
            preview_appearance(self._app, persisted.appearance)
        elif section in {"toolbar", "columns"}:
            preview_toolbar_visibility(self._app, persisted.toolbar)
        elif section == "sources":
            self._app.settings = replace(self._app.settings, import_settings=deepcopy(persisted.import_settings))
            preview_source_visibility(self._app, persisted.source_visibility)
        elif section == "shortcuts":
            from .shortcuts import merge_with_defaults
            self._shortcut_values = dict(merge_with_defaults(getattr(persisted, "keyboard_shortcuts", {})))
            self._refresh_all_shortcut_entries()
            self._apply_shortcuts_preview()
        self.load_from_app()

    def _reset_section(self, section: str) -> None:
        defaults = self._app._default_settings_factory()
        from .actions_ui import preview_appearance, preview_source_visibility, preview_toolbar_visibility

        if section == "appearance":
            preview_appearance(self._app, defaults.appearance)
        elif section in {"toolbar", "columns"}:
            preview_toolbar_visibility(self._app, defaults.toolbar)
        elif section == "sources":
            self._app.settings = replace(self._app.settings, import_settings=deepcopy(defaults.import_settings))
            preview_source_visibility(self._app, defaults.source_visibility)
        elif section == "shortcuts":
            self._shortcut_values = dict(defaults.keyboard_shortcuts)
            self._refresh_all_shortcut_entries()
            self._apply_shortcuts_preview()
        self.load_from_app()

    def _reset_settings(self) -> None:
        from .actions_ui import reset_settings

        reset_settings(self._app)
        self.load_from_app()

    def _reset_view_state(self) -> None:
        from .actions_ui import reset_view_state

        reset_view_state(self._app)
