"""Small app-owned Windows-style chrome for menus, tooltips and notices."""
from __future__ import annotations

import tkinter as tk
from tkinter import Menu as NativeMenu, ttk


def round_popup(window: tk.Toplevel, radius: int = 9) -> None:
    """Clip the HWND itself so hovered corners do not show a square backing."""
    if not window.winfo_exists() or window.tk.call("tk", "windowingsystem") != "win32":
        return
    import ctypes
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    user.GetAncestor.restype = wintypes.HWND
    user.SetWindowRgn.argtypes = (wintypes.HWND, wintypes.HANDLE, wintypes.BOOL)
    gdi.CreateRoundRectRgn.argtypes = (ctypes.c_int,) * 6
    gdi.CreateRoundRectRgn.restype = wintypes.HANDLE
    gdi.DeleteObject.argtypes = (wintypes.HANDLE,)
    hwnd = user.GetAncestor(window.winfo_id(), 2) or window.winfo_id()
    region = gdi.CreateRoundRectRgn(0, 0, window.winfo_width() + 1, window.winfo_height() + 1,
                                    radius * 2, radius * 2)
    if region and not user.SetWindowRgn(hwnd, region, True):
        gdi.DeleteObject(region)  # On success Windows owns the handle.


class MenuPopup:
    """Render the existing Tk menu model without the legacy Windows menu skin."""

    def __init__(self, menu, x, y, destroy_menu):
        self.menu = menu
        self.root = menu._root()
        owner = menu.master
        while isinstance(owner, NativeMenu):
            owner = owner.master
        self.owner = owner.winfo_toplevel()
        self.destroy_menu = destroy_menu
        self.previous_focus = self.owner.focus_get()
        self.panels = []
        self.pending = None
        self.bindings = []
        self.closed = False
        try:
            self._show(menu, x, y)
            if self.panels:
                self.panels[0][0].focus_set()
                self.root.after_idle(self._watch_outside)
            else:
                self.close()
        except tk.TclError:
            self.close(keep_menu=True, restore=False)
            raise

    def _watch_outside(self):
        if not self.closed:
            for seq in ("<ButtonPress-1>", "<ButtonPress-3>"):
                self.bindings.append((seq, self.root.bind_all(seq, self._outside, add="+")))

    def _show(self, menu, x, y, parent_row=None):
        postcommand = menu.cget("postcommand")
        if postcommand:
            menu.tk.call(postcommand)
        end = menu.index("end")
        if end is None:
            return
        window = tk.Toplevel(self.owner)
        window.withdraw()
        window.overrideredirect(True)
        window.transient(self.owner)
        style = ttk.Style(self.owner)
        surface = style.lookup("Workspace.TFrame", "background") or "#ffffff"
        border = style.lookup("WorkspaceRule.TFrame", "background") or "#cfd9e0"
        window.configure(background=border)
        maximum = max(120, window.winfo_screenheight() - 112)
        canvas = tk.Canvas(window, background=surface, highlightthickness=0, borderwidth=0)
        items = ttk.Frame(canvas, style="Workspace.TFrame", padding=(4, 4))
        canvas.create_window(0, 0, anchor="nw", window=items)
        rows = []
        depth = len(self.panels)
        panel = (window, menu, rows, canvas, parent_row)
        self.panels.append(panel)
        for index in range(end + 1):
            kind = menu.type(index)
            if kind == "separator":
                ttk.Separator(items).pack(fill="x", padx=8, pady=4)
                continue
            if kind == "tearoff":
                continue
            label = menu.entrycget(index, "label")
            state = menu.entrycget(index, "state")
            suffix = "    ›" if kind == "cascade" else ""
            accelerator = menu.entrycget(index, "accelerator")
            if accelerator and not suffix:
                suffix = "    " + accelerator
            prefix = ""
            if kind in {"checkbutton", "radiobutton"}:
                variable = menu.entrycget(index, "variable")
                selected = menu.entrycget(index, "onvalue" if kind == "checkbutton" else "value")
                try:
                    prefix = "✓  " if str(menu.getvar(variable)) == selected else "     "
                except tk.TclError:
                    pass
            danger = label.startswith(("Löschen", "Ordner löschen", "Zertifikate ersetzen", "Alle TCP-Ports prüfen"))
            row = ttk.Button(items, text=prefix + label + suffix,
                             style="MenuDanger.TButton" if danger else "MenuItem.TButton",
                             state="disabled" if state == "disabled" else "normal",
                             command=lambda i=index: self._activate(depth, i))
            row.pack(fill="x")
            rows.append((index, row))
            row.bind("<Enter>", lambda _e, i=index: self._hover(depth, i), add="+")
        for seq, fn in (
            ("<Escape>", lambda _e: self.close()),
            ("<Down>", lambda _e: self._move(depth, 1)),
            ("<Up>", lambda _e: self._move(depth, -1)),
            ("<Right>", lambda _e: self._right(depth)),
            ("<Left>", lambda _e: self._left(depth)),
            ("<Return>", lambda _e: self._right(depth, invoke=True)),
            ("<Tab>", lambda _e: self._move(depth, 1)),
            ("<Shift-Tab>", lambda _e: self._move(depth, -1)),
            ("<KeyPress>", lambda e: self._jump(depth, e.char)),
            ("<MouseWheel>", lambda e: canvas.yview_scroll(-int(e.delta / 120), "units")),
        ):
            window.bind(seq, fn)
        window.bind("<FocusOut>", lambda _e: self.root.after_idle(self._focus_left), add="+")
        items.update_idletasks()
        if self.closed:
            return
        width, content_height = items.winfo_reqwidth(), items.winfo_reqheight()
        height = min(maximum, content_height)
        canvas.configure(width=width, height=height, scrollregion=(0, 0, width, content_height),
                         yscrollincrement=24)
        if height < content_height:
            bar = ttk.Scrollbar(window, command=canvas.yview)
            bar.pack(side="right", fill="y", pady=4, padx=(0, 3))
            canvas.configure(yscrollcommand=bar.set)
        canvas.pack(fill="both", expand=True, padx=1, pady=1)
        window.update_idletasks()
        width, height = window.winfo_reqwidth(), window.winfo_reqheight()
        # Tk virtual desktops may have a monitor to the left of the primary screen.
        left, top = window.winfo_vrootx(), window.winfo_vrooty()
        right, bottom = left + window.winfo_vrootwidth(), top + window.winfo_vrootheight()
        if parent_row is not None and x + width > right:
            x = parent_row.winfo_rootx() - width
        x, y = max(left, min(x, right - width)), max(top, min(y, bottom - height))
        window.geometry(f"{width}x{height}{x:+d}{y:+d}")
        window.deiconify()
        # Applying the region after geometry has mapped is required by Windows.
        window.after_idle(lambda: round_popup(window) if window.winfo_exists() else None)

    def _focus_left(self):
        if not self.closed:
            try:
                focused = self.owner.focus_get()
                if focused is None or all(focused.winfo_toplevel() != panel[0] for panel in self.panels):
                    self.close(restore=False)
            except tk.TclError:
                self.close(restore=False)

    def _outside(self, event):
        if not isinstance(event.widget, tk.Misc) or all(event.widget.winfo_toplevel() != panel[0] for panel in self.panels):
            self.close(restore=False)

    def _cancel_pending(self):
        if self.pending is not None:
            self.root.after_cancel(self.pending)
            self.pending = None

    def _trim(self, depth):
        while len(self.panels) > depth + 1:
            self.panels.pop()[0].destroy()

    def _hover(self, depth, index):
        self._cancel_pending()
        if depth >= len(self.panels):
            return
        _, menu, _, _, _ = self.panels[depth]
        if menu.type(index) == "cascade" and menu.entrycget(index, "state") != "disabled":
            self.pending = self.root.after(220, lambda: self._activate(depth, index, via_mouse=True))
        else:
            self._trim(depth)

    def _activate(self, depth, index, *, via_mouse=False):
        self._cancel_pending()
        if self.closed or depth >= len(self.panels):
            return
        _, menu, rows, _, _ = self.panels[depth]
        if menu.entrycget(index, "state") == "disabled":
            return
        if menu.type(index) == "cascade":
            row = dict(rows)[index]
            if len(self.panels) <= depth + 1 or self.panels[depth + 1][4] != row:
                self._trim(depth)
                child = menu.nametowidget(menu.entrycget(index, "menu"))
                self._show(child, row.winfo_rootx() + row.winfo_width(), row.winfo_rooty(), row)
            if not via_mouse and len(self.panels) > depth + 1:
                self._move(depth + 1, 1)
        else:
            self.close(keep_menu=True)
            try:
                menu.invoke(index)
            finally:
                if self.destroy_menu:
                    self.menu.destroy()

    def _move(self, depth, direction):
        if depth >= len(self.panels):
            return "break"
        window, _, rows, canvas, _ = self.panels[depth]
        enabled = [row for _, row in rows if not row.instate(("disabled",))]
        if enabled:
            previous = window.focus_get()
            initial = -1 if direction > 0 else 0
            next_row = enabled[((enabled.index(previous) if previous in enabled else initial) + direction) % len(enabled)]
            next_row.focus_set()
            y, top, height = next_row.winfo_y(), canvas.canvasy(0), canvas.winfo_height()
            if y < top or y + next_row.winfo_height() > top + height:
                total = next_row.master.winfo_height()
                canvas.yview_moveto(max(0, y - (height - next_row.winfo_height()) // 2) / max(1, total))
        return "break"

    def _jump(self, depth, char):
        if not char or not char.isprintable() or char.isspace() or depth >= len(self.panels):
            return None
        window, menu, rows, _, _ = self.panels[depth]
        focused = window.focus_get()
        start = next((position + 1 for position, (_, row) in enumerate(rows) if row == focused), 0)
        for index, row in rows[start:] + rows[:start]:
            if not row.instate(("disabled",)) and menu.entrycget(index, "label").casefold().startswith(char.casefold()):
                row.focus_set()
                return "break"
        return None

    def _right(self, depth, invoke=False):
        window, menu, rows, _, _ = self.panels[depth]
        for index, row in rows:
            if row == window.focus_get() and (invoke or menu.type(index) == "cascade"):
                self._activate(depth, index)
                break
        return "break"

    def _left(self, depth):
        if depth:
            row = self.panels[depth][4]
            row.focus_set()
            self._trim(depth - 1)
        else:
            self.close()
        return "break"

    def close(self, *, restore=True, keep_menu=False):
        if self.closed:
            return "break"
        self.closed = True
        self._cancel_pending()
        for seq, func in self.bindings:
            self.root._unbind(("bind", "all", seq), func)
        if restore and self.previous_focus is not None and self.previous_focus.winfo_exists():
            self.previous_focus.focus_set()
        self._trim(-1)
        if self.destroy_menu and not keep_menu:
            self.menu.destroy()
        if getattr(self.root, "_active_menu_popup", None) is self:
            self.root._active_menu_popup = None
        return "break"


def post_menu(menu, x, y, *, destroy_menu=False):
    if not isinstance(menu, NativeMenu):
        return menu.tk_popup(x, y)
    root = menu._root()
    if not root.__dict__.get("_workspace_images"):
        return menu.tk_popup(x, y)
    previous = root.__dict__.get("_active_menu_popup")
    if previous is not None:
        previous.close(restore=False)
    try:
        popup = MenuPopup(menu, x, y, destroy_menu)
    except tk.TclError:
        # Preserve the action menu on platforms/window managers that cannot
        # present the app-owned popup; the underlying commands are the same.
        return menu.tk_popup(x, y)
    if not popup.closed:
        root._active_menu_popup = popup
    return popup
