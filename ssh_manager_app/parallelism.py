"""Per-run concurrency choice: zero means every selected target, never a hidden cap."""
import tkinter as tk
from tkinter import ttk


def worker_count(total, limit=8):
    if type(limit) is not int or limit < 0:
        raise ValueError("Parallelität: positive ganze Zahl oder 0 für alle.")
    return max(1, min(total, limit) if limit else total)


class ParallelismControl(ttk.Frame):
    def __init__(self, parent, default=8, unit="Server"):
        super().__init__(parent)
        self.limited = tk.BooleanVar(self, value=True)
        self.value = tk.StringVar(self, value=str(default))
        self.check = ttk.Checkbutton(self, text="Parallelität begrenzen", variable=self.limited, command=self.update_state)
        self.check.pack(side="left")
        self.entry = ttk.Spinbox(self, from_=1, to=1000000, textvariable=self.value, width=6)
        self.entry.pack(side="left", padx=6)
        info = ttk.Label(self, text=f"{unit} gleichzeitig · ohne Häkchen: alle parallel", wraplength=300, justify="left")
        info.pack(side="left", fill="x", expand=True)
        self.bind("<Configure>", lambda e: info.configure(wraplength=max(100, e.width - self.check.winfo_reqwidth() - self.entry.winfo_reqwidth() - 18)))

    def update_state(self):
        self.entry.configure(state="normal" if self.limited.get() else "disabled")

    def get(self):
        if not self.limited.get():
            return 0
        try:
            value = int(self.value.get())
            if value < 1:
                raise ValueError
            return value
        except ValueError:
            raise ValueError("Parallelität: eine positive ganze Zahl eingeben oder Begrenzung ausschalten.") from None

    def set_running(self, running):
        self.check.configure(state="disabled" if running else "normal")
        self.entry.configure(state="disabled" if running or not self.limited.get() else "normal")
