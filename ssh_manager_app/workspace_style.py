"""Lightweight native styling for the connection workspace, not its dialogs."""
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

    for prefix, fills, foreground in (
        ("Quick", (None, palette.button_active, accent_soft, None), ink),
        ("WorkspacePrimary", (accent, accent, accent, button_disabled), "#ffffff"),
        ("SearchHistory", (search, palette.button_active, accent_soft, search), muted),
    ):
        normal, hover, pressed, disabled = fills
        background = _element(app, style, f"Workspace.{prefix}.face", _tile(app, normal), (
            ("disabled", _tile(app, disabled)),
            ("focus pressed", _tile(app, pressed, accent if prefix != "WorkspacePrimary" else ink)),
            ("focus active", _tile(app, hover, accent if prefix != "WorkspacePrimary" else ink)),
            ("focus", _tile(app, normal, accent if prefix != "WorkspacePrimary" else ink)),
            ("pressed", _tile(app, pressed)),
            ("active", _tile(app, hover)),
        ), border=8, sticky="nswe")
        name = f"{prefix}.TButton"
        style.layout(name, [(background, {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})
        ]})])
        padding = {"Quick": (9, 3), "WorkspacePrimary": (12, 3), "SearchHistory": (5, 1)}
        style.configure(name, padding=padding[prefix],
                        foreground=foreground, background=search if prefix == "SearchHistory" else surface)
        style.map(name, foreground=[("disabled", muted), ("!disabled", foreground)])

    menu_arrow = _element(app, style, "Workspace.menu.chevron", _icon(app, "chevron", muted), width=18)
    style.layout("Workspace.TMenubutton", [("Workspace.Quick.face", {"sticky": "nswe", "children": [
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

    for widget, (key, primary) in app.__dict__.get("_workspace_icons", {}).items():
        _apply_icon(app, widget, key, primary, palette)


def _apply_icon(app, widget, key, primary, palette):
    image = _keep(app, ("icon", key, primary), _icon(app, key, "#ffffff" if primary else palette.muted), element=True)
    widget.configure(image=image, compound="left")


def workspace_icon(app, widget, key, palette, *, primary=False):
    app.__dict__.setdefault("_workspace_icons", {})[widget] = (key, primary)
    _apply_icon(app, widget, key, primary, palette)
