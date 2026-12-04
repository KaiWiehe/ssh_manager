"""Small app-owned Windows-style chrome for menus, tooltips and notices."""
from __future__ import annotations

import tkinter as tk
from tkinter import Menu as NativeMenu, ttk


_MENU_RADIUS = 9
_MENU_GUTTER = 5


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


def _paint_popup(window):
    """Flush the complete HWND subtree while the menu window is still invisible."""
    import ctypes
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    user.GetAncestor.restype = wintypes.HWND
    user.RedrawWindow.argtypes = (wintypes.HWND, wintypes.LPCVOID, wintypes.HANDLE, wintypes.UINT)
    user.RedrawWindow.restype = wintypes.BOOL
    hwnd = user.GetAncestor(window.winfo_id(), 2) or window.winfo_id()
    redraw_flags = 0x0001 | 0x0080 | 0x0100  # Invalidate, all children, update now.
    user.RedrawWindow(hwnd, None, None, redraw_flags)


def _popup_background(master, width, height, surface, border):
    """Draw the fill inside the same rounded outer edge as the HWND region."""
    from PIL import Image, ImageDraw, ImageTk
    scale = 3
    image = Image.new("RGB", (width * scale, height * scale), border)
    ImageDraw.Draw(image).rounded_rectangle(
        (scale, scale, (width - 1) * scale - 1, (height - 1) * scale - 1),
        radius=(_MENU_RADIUS - 1) * scale,
        fill=surface,
    )
    return ImageTk.PhotoImage(image.resize((width, height), Image.Resampling.LANCZOS), master=master)


def _popup_origin(x, y, width, height, screen, parent=None):
    """Use outer panel coordinates so side-by-side popup outlines never overlap."""
    left, top, right, bottom = screen
    if parent is not None:
        parent_left, parent_right = parent
        if parent_right + width <= right or parent_left - width < left:
            x = parent_right
        else:
            x = parent_left - width
    return max(left, min(x, right - width)), max(top, min(y, bottom - height))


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
        win32 = window.tk.call("tk", "windowingsystem") == "win32"
        if win32:
            # Pulse neither the square backing nor partially mapped rows:
            # first draw/layout the entire popup invisibly, then show it once.
            window.attributes("-alpha", 0.0)
        maximum = max(120, window.winfo_screenheight() - 112) - 2 * _MENU_GUTTER
        shell = tk.Canvas(window, background=border, highlightthickness=0, borderwidth=0)
        viewport = ttk.Frame(shell, style="Workspace.TFrame")
        canvas = tk.Canvas(viewport, background=surface, highlightthickness=0, borderwidth=0)
        items = ttk.Frame(canvas, style="Workspace.TFrame", padding=(4, 2))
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
            bar = ttk.Scrollbar(viewport, command=canvas.yview)
            bar.pack(side="right", fill="y", padx=(0, 2))
            canvas.configure(yscrollcommand=bar.set)
        canvas.pack(fill="both", expand=True)
        viewport.update_idletasks()
        wide = viewport.winfo_reqwidth()
        height = viewport.winfo_reqheight()
        width, height = wide + 2 * _MENU_GUTTER, height + 2 * _MENU_GUTTER
        shell.configure(width=width, height=height)
        shell._background = _popup_background(shell, width, height, surface, border)
        shell.create_image(0, 0, anchor="nw", image=shell._background)
        shell.create_window(_MENU_GUTTER, _MENU_GUTTER, anchor="nw",
                            width=wide, height=height - 2 * _MENU_GUTTER, window=viewport)
        shell.pack(fill="both", expand=True)

        left, top = window.winfo_vrootx(), window.winfo_vrooty()
        screen = (left, top, left + window.winfo_vrootwidth(), top + window.winfo_vrootheight())
        parent_bounds = None
        if parent_row is not None:
            parent_x, _, parent_width, _ = self.panels[depth - 1][0]._menu_bounds
            parent_bounds = (parent_x, parent_x + parent_width)
            y = parent_row.winfo_rooty() - _MENU_GUTTER - 2  # Align the first submenu row.
        x, y = _popup_origin(x, y, width, height, screen, parent_bounds)
        window._menu_bounds = (x, y, width, height)
        window.geometry(f"{width}x{height}{x:+d}{y:+d}")
        window.deiconify()
        if win32:
            window.update_idletasks()
            if self.closed or not window.winfo_exists():
                return
            round_popup(window, _MENU_RADIUS)
            window.update_idletasks()
            if not self.closed and window.winfo_exists():
                _paint_popup(window)
                window.attributes("-alpha", 1.0)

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
