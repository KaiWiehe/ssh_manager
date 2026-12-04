"""Shared native Eleos-style elements for the connection workspace and dialogs."""
from __future__ import annotations

import io
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk


def _bitmap(size, draw):
    scale = 4
    bitmap = Image.new("RGBA", (size * scale, size * scale))
    draw(ImageDraw.Draw(bitmap), scale)
    return bitmap.resize((size, size), Image.Resampling.LANCZOS)


def _render(app, size, draw):
    return ImageTk.PhotoImage(_bitmap(size, draw), master=app)


def workspace_checkboxes(app, border, accent):
    """Transparent corners stay clean on folders, hover and selection."""
    def make(checked):
        def draw(canvas, scale):
            canvas.rounded_rectangle((scale, scale, 15 * scale - 1, 15 * scale - 1),
                                     radius=3 * scale, outline=accent if checked else border,
                                     fill=accent if checked else None, width=scale)
            if checked:
                canvas.line([(x * scale, y * scale) for x, y in ((4.5, 8), (6.8, 10.3), (11.5, 5.5))],
                            fill="#ffffff", width=round(1.6 * scale), joint="curve")
        payload = io.BytesIO()
        _bitmap(16, draw).save(payload, format="PNG")
        return tk.PhotoImage(master=app, data=payload.getvalue(), format="PNG")
    return make(False), make(True)


def _tile(app, fill, outline=None, radius=7):
    def draw(canvas, s):
        if fill is None and outline is None:
            return  # Pillow otherwise supplies a default opaque outline.
        canvas.rounded_rectangle((0, 0, 23 * s - 1, 23 * s - 1),
                                 radius=radius * s, fill=fill, outline=outline, width=s)
    return _render(app, 23, draw)


def _icon(app, key, color):
    def draw(canvas, s):
        def points(coords):
            return tuple(round(value * s) for value in coords)
        def line(*coords):
            canvas.line(points(coords), fill=color, width=round(1.45 * s), joint="curve")
        def ellipse(*bounds):
            canvas.ellipse(points(bounds), outline=color, width=round(1.45 * s))
        def arc(bounds, start, end):
            canvas.arc(points(bounds), start=start, end=end, fill=color, width=round(1.45 * s))
        if key == "search":
            ellipse(2.5, 2.5, 10.5, 10.5)
            line(9.5, 9.5, 13.5, 13.5)
        elif key == "plus":
            line(3, 8, 13, 8)
            line(8, 3, 8, 13)
        elif key == "chevron":
            line(4.5, 6, 8, 9.5, 11.5, 6)
        elif key == "terminal":
            line(2.5, 4.5, 6, 8, 2.5, 11.5)
            line(8, 11.5, 13.5, 11.5)
        elif key == "restart":
            arc((2.5, 2.5, 13.5, 13.5), 12, 326)
            line(13.5, 2, 13.5, 6, 9.5, 6)
        elif key == "filter":
            line(2.5, 3.5, 13.5, 3.5, 9.5, 8, 9.5, 12, 6.5, 13, 6.5, 8, 2.5, 3.5)
        elif key == "check":
            line(3.2, 8, 6.4, 11.1, 13, 4.7)
        elif key == "close":
            line(4, 4, 12, 12)
            line(4, 12, 12, 4)
        elif key == "settings":
            for y, stop in ((4, 10), (8, 5), (12, 9)):
                line(2, y, stop - 2, y)
                line(stop + 2, y, 14, y)
                line(stop, y - 2, stop, y + 2)
    return _render(app, 16, draw)


def _keep(app, name, image, *, element=False):
    """Update an installed ttk element in place when the palette changes."""
    images = app.__dict__.setdefault("_workspace_images", {})
    previous = images.get(name)
    if previous is not None and element:
        app.tk.call(str(previous), "copy", str(image), "-compositingrule", "set")
        return previous
    images[name] = image
    return image


def _element(app, style, name, normal, states=(), **options):
    variants = [_keep(app, (name, i), image, element=True)
                for i, image in enumerate((normal, *(image for _, image in states)))]
    if name not in style.element_names():
        style.element_create(name, "image", variants[0],
                             *((state, variants[i]) for i, (state, _) in enumerate(states, 1)),
                             **options)
    return name


def quick_button(parent, **options):
    """Flat toolbar button with a hand cursor only while actionable."""
    button = ttk.Button(parent, style="Quick.TButton", **options)

    def update_cursor(_event):
        button.configure(cursor="hand2" if button.instate(("!disabled",)) else "")

    button.bind("<Enter>", update_cursor, add="+")
    return button


def _mix_color(base, overlay, alpha):
    return "#" + "".join(
        f"{round(int(base[i:i + 2], 16) * (1 - alpha) + int(overlay[i:i + 2], 16) * alpha):02x}"
        for i in (1, 3, 5)
    )


def install_workspace_styles(app, palette, accent, *, dark, accent_soft):
    """Keep built-in ttk controls and bindings, replace only their drawing."""
    style = ttk.Style(app)
    surface = palette.surface
    search = accent_soft if dark else "#f0f6f2"
    button_disabled = palette.surface_alt
    ink = palette.text
    muted = palette.muted
    for name in ("Workspace.TFrame", "TreeSurface.TFrame", "StatusBar.TFrame"):
        style.configure(name, background=surface)
    style.configure("StatusBar.TLabel", background=surface, foreground=muted)
    style.configure("HeaderVersion.TLabel", background=search, foreground=muted)
    style.configure("WorkspaceRule.TFrame", background=palette.border)

    danger = "#fca5a5" if dark else "#b42318"
    danger_soft = "#402528" if dark else "#fff2f0"
    danger_hot = "#552e32" if dark else "#fde5e1"
    input_line = palette.border
    primary_hover = _mix_color(accent, "#000000", 0.08)
    primary_pressed = _mix_color(accent, "#000000", 0.16)
    quiet_hover_ink = _mix_color(ink, accent, 0.35)

    for name, normal, hover, pressed, disabled, foreground, padding, window_bg, focus in (
        ("TButton", palette.button_active, accent_soft, palette.selected, palette.surface_alt, ink, (10, 4), palette.bg, accent),
        ("Quick.TButton", None, None, None, None, ink, (9, 3), surface, accent),
        ("Footer.TButton", None, None, None, None, ink, (4, 2), surface, accent),
        ("MenuItem.TButton", None, palette.button_active, palette.selected, None, ink, (7, 3), surface, accent),
        ("MenuDanger.TButton", None, danger_soft, danger_hot, None, danger, (7, 3), surface, danger),
        ("WorkspacePrimary.TButton", accent, accent, accent, button_disabled, "#ffffff", (12, 3), surface, ink),
        ("SearchHistory.TButton", search, palette.button_active, accent_soft, search, muted, (5, 1), search, accent),
        ("Accent.TButton", accent, primary_hover, primary_pressed, button_disabled, "#ffffff", (12, 4), palette.bg, ink),
        ("DangerStrong.TButton", "#a52622", "#90221f", "#73201d", palette.surface_alt, "#ffffff", (10, 4), palette.bg, danger),
        ("Danger.TButton", danger_soft, danger_hot, danger_hot, palette.surface_alt, danger, (10, 4), palette.bg, danger),
        ("SettingsNav.TButton", palette.nav, palette.button_active, palette.selected, palette.nav, ink, (12, 6), palette.nav, accent),
        ("SettingsNavActive.TButton", palette.selected, accent_soft, palette.selected, None, ink, (12, 6), palette.nav, accent),
    ):
        workspace_control = name in {"Quick.TButton", "WorkspacePrimary.TButton", "SearchHistory.TButton"}
        radius = 0 if name == "SettingsNav.TButton" else 7
        # The image is the only colored face, with identical corners in every state.
        def face(fill, outline=None):
            return _tile(app, fill, outline, radius=radius)

        states = (
            ("disabled", face(disabled)),
            ("focus pressed", face(pressed, focus)),
            ("focus active", face(hover, focus)),
            ("focus", face(normal, focus)),
            ("pressed", face(pressed)),
            ("active", face(hover)),
        )
        background = _element(app, style, "AppButton." + name, face(normal), states,
                              border=8, padding=8 if workspace_control else (4, 2), sticky="nswe")
        style.layout(name, [(background, {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})
        ]})])
        style.configure(name, padding=padding, foreground=foreground, background=window_bg)
        hover_ink = "#aedfc5" if dark else "#176444"
        active_text = ([("active", quiet_hover_ink)] if name == "Quick.TButton" else
                       [("active", hover_ink)] if name == "Footer.TButton" else [])
        # Keep the foundation theme from painting a rectangular active/pressed
        # background through the transparent image corners.
        style.map(name, background=[("disabled", window_bg), ("!disabled", window_bg)],
                  foreground=[("disabled", muted), *active_text, ("!disabled", foreground)])
        if name in {"MenuItem.TButton", "MenuDanger.TButton"}:
            style.configure(name, anchor="w")

    menu_arrow = _element(app, style, "Workspace.menu.chevron", _icon(app, "chevron", muted), width=18)
    style.layout("Workspace.TMenubutton", [("AppButton.Quick.TButton", {"sticky": "nswe", "children": [
        ("Menubutton.padding", {"sticky": "nswe", "children": [
            (menu_arrow, {"side": "right", "sticky": ""}),
            ("Menubutton.label", {"sticky": "w"}),
        ]})
    ]})])
    style.configure("Workspace.TMenubutton", padding=(9, 3), foreground=ink)

    field = _element(app, style, "Workspace.search.face", _tile(app, search), border=8, sticky="nswe")
    focus_field = _element(app, style, "Workspace.search.focus", _tile(app, search, accent), border=8, sticky="nswe")
    for label, face in (("SearchBar.TFrame", field), ("FocusedSearchBar.TFrame", focus_field)):
        style.layout(label, [(face, {"sticky": "nswe"})])
    style.layout("SearchEntry.TEntry", [("Entry.background", {"sticky": "nswe", "children": [
        ("Entry.padding", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})
    ]})])
    style.configure("SearchEntry.TEntry", fieldbackground=search, background=search,
                    foreground=ink, insertcolor=ink, padding=(2, 2))
    style.configure("SearchIcon.TLabel", background=search, foreground=muted)

    style.layout("Workspace.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.layout("Workspace.Treeview.Heading", [("Treeheading.cell", {"sticky": "nswe"}),
        ("Treeheading.padding", {"sticky": "nswe", "children": [
            ("Treeheading.image", {"side": "right", "sticky": ""}),
            ("Treeheading.text", {"sticky": "we"}),
        ]})])
    style.configure("Workspace.Treeview", background=surface, fieldbackground=surface, borderwidth=0)
    style.configure("Workspace.Treeview.Heading", background=surface, foreground=muted, padding=(2, 7))
    style.configure("WorkspaceFolder.TLabel", background=search, foreground=ink)
    thumb = _element(app, style, "Workspace.Scrollbar.thumb", _tile(app, palette.border, radius=5),
                     (("active", _tile(app, muted, radius=5)),), border=5, width=8, height=28)
    style.layout("Workspace.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
        (thumb, {"sticky": "nswe", "unit": 1}),
    ]})])
    style.configure("Workspace.Vertical.TScrollbar", troughcolor=surface, bordercolor=surface)

    # Reuse the workspace table and scrollbar layouts in every secondary view.
    style.layout("Treeview", style.layout("Workspace.Treeview"))
    style.layout("Treeview.Heading", style.layout("Workspace.Treeview.Heading"))
    style.configure("Treeview.Heading", background=search, foreground=ink, padding=(7, 6))
    style.layout("Vertical.TScrollbar", style.layout("Workspace.Vertical.TScrollbar"))
    horizontal_thumb = _element(app, style, "App.Horizontal.Scrollbar.thumb",
                                _tile(app, palette.border, radius=5),
                                (("active", _tile(app, muted, radius=5)),), border=5, width=28, height=8)
    style.layout("Horizontal.TScrollbar", [("Horizontal.Scrollbar.trough", {"sticky": "we", "children": [
        (horizontal_thumb, {"sticky": "nswe", "unit": 1}),
    ]})])
    for axis in ("Vertical", "Horizontal"):
        style.configure(f"{axis}.TScrollbar", troughcolor=surface, bordercolor=surface)

    style.layout("TMenubutton", style.layout("Workspace.TMenubutton"))
    style.configure("TMenubutton", padding=(10, 4), background=palette.bg, foreground=ink)

    field_layouts = {
        "TEntry": [("Entry.padding", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})],
        "TCombobox": [("Combobox.padding", {"sticky": "nswe", "children": [
            ("Combobox.downarrow", {"side": "right", "sticky": ""}),
            ("Combobox.textarea", {"sticky": "nswe"}),
        ]})],
        "TSpinbox": [
            ("null", {"side": "right", "sticky": "ns", "children": [
                ("Spinbox.uparrow", {"side": "top", "sticky": "e"}),
                ("Spinbox.downarrow", {"side": "bottom", "sticky": "e"}),
            ]}),
            ("Spinbox.padding", {"sticky": "nswe", "children": [("Spinbox.textarea", {"sticky": "nswe"})]}),
        ],
    }
    for name in (*field_layouts, "Invalid.TEntry", "Invalid.TCombobox"):
        invalid = name.startswith("Invalid.")
        face = _element(app, style, "AppField." + name,
                        _tile(app, search, danger if invalid else input_line), (
                            ("disabled", _tile(app, palette.surface_alt)),
                            ("focus", _tile(app, search, danger if invalid else accent)),
                        ), border=8, padding=(3, 2), sticky="nswe")
        style.layout(name, [(face, {"sticky": "nswe", "children": field_layouts[name.removeprefix("Invalid.")]})])
        style.configure(name, padding=(7, 3), fieldbackground=search, foreground=ink, insertcolor=ink,
                        selectbackground=accent, selectforeground="#ffffff")
        style.map(name, fieldbackground=[("disabled", palette.surface_alt), ("!disabled", search)],
                  foreground=[("disabled", muted), ("!disabled", ink)])

    for axis in ("Horizontal", "Vertical"):
        rule = _element(app, style, "App." + axis + ".separator",
                        _tile(app, palette.border, radius=0), width=1, height=1, sticky="nswe")
        style.layout(axis + ".TSeparator", [(rule, {"sticky": "nswe"})])

    # Unboxed sections; use a small top divider in danger areas instead.
    flat_panel = _element(app, style, "App.Panel", _tile(app, surface), border=8, sticky="nswe")
    panel_layout = [(flat_panel, {"sticky": "nswe"})]
    for name in ("TLabelframe", "DialogPanel.TLabelframe", "SettingsGroup.TLabelframe"):
        style.layout(name, panel_layout)
        style.configure(name, borderwidth=0, labelmargins=(10, 0, 0, 3))
    for name in ("SettingsCard.TFrame", "SettingsGroup.TFrame"):
        style.configure(name, borderwidth=0, relief="flat")

    client = _element(app, style, "App.Notebook.client", _tile(app, surface, radius=0), sticky="nswe")
    tab = _element(app, style, "App.Notebook.tab", _tile(app, None), (
        ("disabled", _tile(app, None)), ("selected focus", _tile(app, palette.selected, accent)),
        ("selected", _tile(app, palette.selected)), ("focus", _tile(app, None, accent)),
        ("active", _tile(app, palette.button_active)),
    ), border=8, padding=0, sticky="nswe")
    style.layout("TNotebook", [(client, {"sticky": "nswe"})])
    style.layout("TNotebook.Tab", [(tab, {"sticky": "nswe", "children": [
        ("Notebook.padding", {"sticky": "nswe", "children": [("Notebook.label", {"sticky": "nswe"})]})
    ]})])
    for name in ("TNotebook", "Restart.TNotebook"):
        style.configure(name, background=palette.bg, borderwidth=0, tabmargins=(0, 0, 0, 6))
    for name, padding in (("TNotebook.Tab", (12, 5)), ("Restart.TNotebook.Tab", (20, 10))):
        style.configure(name, foreground=ink, padding=padding)
        style.map(name, foreground=[("disabled", muted), ("!disabled", ink)],
                  padding=[("selected", padding), ("!selected", padding)])

    # The indicator artwork changes, but Tk retains toggle and keyboard behavior.
    for kind in ("Checkbutton", "Radiobutton"):
        radio = kind == "Radiobutton"
        def indicator(on, color, *, mixed=False, focus=False):
            def draw(canvas, scale):
                bounds = (scale, scale, 15 * scale - 1, 15 * scale - 1)
                fill = color if on and not radio else surface
                if radio:
                    canvas.ellipse(bounds, fill=fill, outline=color, width=scale)
                    if on:
                        canvas.ellipse((4 * scale, 4 * scale, 12 * scale - 1, 12 * scale - 1), fill=color)
                else:
                    canvas.rounded_rectangle(bounds, radius=3 * scale, fill=fill, outline=color, width=scale)
                    if mixed:
                        canvas.line((4 * scale, 8 * scale, 11 * scale, 8 * scale), fill="#ffffff", width=2 * scale)
                    elif on:
                        canvas.line([(x * scale, y * scale) for x, y in ((4.5, 8), (6.8, 10.3), (11.5, 5.5))],
                                    fill="#ffffff", width=round(1.6 * scale), joint="curve")
                if focus:
                    canvas.rectangle((0, 0, 16 * scale - 1, 16 * scale - 1), outline=accent, width=scale // 2)
            return _render(app, 16, draw)
        mark = _element(app, style, f"App.{kind}.indicator", indicator(False, muted), (
            ("disabled selected", indicator(True, muted)),
            ("disabled alternate", indicator(True, muted, mixed=True)),
            ("disabled", indicator(False, palette.border)),
            ("focus selected", indicator(True, accent, focus=True)),
            ("focus alternate", indicator(True, accent, mixed=True, focus=True)),
            ("focus", indicator(False, accent, focus=True)),
            ("alternate", indicator(True, accent, mixed=True)),
            ("selected", indicator(True, accent)),
        ), width=21, sticky="w")
        style.layout(f"T{kind}", [(f"{kind}.padding", {"sticky": "nswe", "children": [
            (mark, {"side": "left", "sticky": "w"}), (f"{kind}.label", {"side": "left", "sticky": "w"}),
        ]})])
        style.map(f"T{kind}", foreground=[("disabled", muted), ("!disabled", ink)])

    for widget, (key, primary, compound) in app.__dict__.get("_workspace_icons", {}).items():
        _apply_icon(app, widget, key, primary, palette, compound)


def _apply_icon(app, widget, key, primary, palette, compound):
    image = _keep(app, ("icon", key, primary), _icon(app, key, "#ffffff" if primary else palette.muted), element=True)
    widget.configure(image=image, compound=compound)


def workspace_icon(app, widget, key, palette, *, primary=False, compound="left"):
    app.__dict__.setdefault("_workspace_icons", {})[widget] = (key, primary, compound)
    _apply_icon(app, widget, key, primary, palette, compound)
