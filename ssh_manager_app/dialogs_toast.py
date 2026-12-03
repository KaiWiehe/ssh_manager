from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .themes import appearance_accent, palette_for_theme
from .ui_chrome import round_popup
from .window_policy import AppWindow


class ToastNotification(AppWindow):
    """A brief non-activating status card, never a confirmation."""

    activate_on_open = False

    def __init__(self, parent: tk.Tk, message: str, duration_ms: int = 2700):
        super().__init__(parent)
        self.withdraw()
        self.overrideredirect(True)
        appearance = getattr(getattr(parent, "settings", None), "appearance", None)
        palette = palette_for_theme(getattr(appearance, "theme", "default"))
        accent = appearance_accent(appearance)
        self.configure(background=palette.border)

        card = ttk.Frame(self, padding=(12, 9), style="Workspace.TFrame")
        card.pack(fill="both", expand=True, padx=1, pady=1)
        icon = tk.Canvas(card, width=28, height=28, background=palette.surface,
                         highlightthickness=0, borderwidth=0)
        icon.grid(row=0, column=0, rowspan=2, padx=(0, 9))
        icon.create_oval(1, 1, 27, 27, fill=palette.selected, outline="")
        success = "gespeichert" in message.casefold()
        if success:
            icon.create_line(8, 14, 12, 18, 20, 10, width=2, fill=accent, capstyle="round", joinstyle="round")
        else:
            icon.create_oval(13, 7, 15, 9, fill=palette.text, outline="")
            icon.create_line(14, 12, 14, 21, width=2, fill=palette.text, capstyle="round")
        ttk.Label(card, text=message, style="DialogPanel.TLabel", wraplength=380).grid(row=0, column=1, sticky="w")
        if success:
            ttk.Label(card, text="Änderungen sind übernommen.", style="DialogPanelMuted.TLabel").grid(row=1, column=1, sticky="w")
        close = ttk.Button(card, text="×", command=self.destroy, style="Footer.TButton", takefocus=False)
        close.grid(row=0, column=2, rowspan=2, padx=(10, 0), sticky="ne")
        bar = tk.Canvas(card, height=2, background=palette.surface, highlightthickness=0, borderwidth=0)
        bar.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        bar.create_line(0, 1, 2000, 1, fill=accent, width=2)

        self.update_idletasks()
        width, height = self.winfo_reqwidth(), self.winfo_reqheight()
        x = max(0, min(parent.winfo_rootx() + parent.winfo_width() - width - 16, self.winfo_screenwidth() - width))
        y = max(0, min(parent.winfo_rooty() + 16, self.winfo_screenheight() - height))
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.deiconify()
        self.after_idle(lambda: round_popup(self, 10))
        self.after(duration_ms, self.destroy)
