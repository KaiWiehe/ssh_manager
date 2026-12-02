"""Use the active Windows clipboard when Tk widgets paste."""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32")
    _kernel32 = ctypes.WinDLL("kernel32")
    _shell32 = ctypes.WinDLL("shell32")
    _shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    _shell32.DragQueryFileW.restype = wintypes.UINT
    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.GetClipboardOwner.argtypes = []
    _user32.GetClipboardOwner.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL
    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalSize.restype = ctypes.c_size_t
    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL

_CF_UNICODETEXT = 13
_CF_HDROP = 15
_DROP_FILE_COUNT = 0xFFFFFFFF


def _read_file_drop() -> str | None:
    """Format copied Explorer paths the same way Tk does."""
    handle = _user32.GetClipboardData(_CF_HDROP)
    if not handle:
        return None
    paths = []
    count = _shell32.DragQueryFileW(handle, _DROP_FILE_COUNT, None, 0)
    for index in range(count):
        size = _shell32.DragQueryFileW(handle, index, None, 0) + 1
        buffer = ctypes.create_unicode_buffer(size)
        if _shell32.DragQueryFileW(handle, index, buffer, size):
            paths.append(buffer.value.replace("\\", "/"))
    return "\n".join(paths) if paths else None


def read_windows_clipboard() -> tuple[str | None, bool]:
    """Return text or copied file paths and whether this process owns the clipboard."""
    if not _user32.OpenClipboard(None):
        return None, False
    try:
        owner = _user32.GetClipboardOwner()
        owner_pid = wintypes.DWORD()
        if owner:
            _user32.GetWindowThreadProcessId(owner, ctypes.byref(owner_pid))
        owned_here = owner_pid.value == os.getpid()

        handle = _user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return _read_file_drop(), owned_here
        pointer = _kernel32.GlobalLock(handle)
        if not pointer:
            return None, owned_here
        try:
            size = _kernel32.GlobalSize(handle)
            data = ctypes.string_at(pointer, size)
            text = data.decode("utf-16-le", errors="replace").partition("\0")[0]
            return text.replace("\r\n", "\n"), owned_here
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def _read_clipboard_for_tk() -> tuple[bool, str, bool]:
    text, owned_here = read_windows_clipboard()
    return text is not None, text or "", owned_here


def install_windows_paste(app) -> None:
    """Read Windows clipboard text while retaining Tk's widget paste behavior."""
    tk = app.tk
    if tk.call("tk", "windowingsystem") != "win32":
        return
    if tk.call("info", "commands", "::tk::SshManagerOriginalGetSelection"):
        return

    tk.createcommand("::ssh_manager_read_windows_clipboard", _read_clipboard_for_tk)
    tk.call("rename", "::tk::GetSelection", "::tk::SshManagerOriginalGetSelection")
    tk.call(
        "proc", "::tk::GetSelection", "widget {selection PRIMARY}", """
        if {$selection eq "CLIPBOARD"} {
            lassign [::ssh_manager_read_windows_clipboard] hasText text ownedHere
            if {$hasText} {
                return $text
            }
            # Tk can use its own data before Windows renders it. If Windows
            # has a different owner or is busy, Tk may still hold stale text.
            if {!$ownedHere} {
                return -code error -errorcode {TK SELECTION NONE} "Windows clipboard text unavailable"
            }
        }
        tailcall ::tk::SshManagerOriginalGetSelection $widget $selection
        """,
    )

    # Classic widgets delete the selection before reading. Fetch first so a
    # failed read leaves the existing text intact, as with ttk.Entry and Text.
    tk.call(
        "proc", "::ssh_manager_paste_classic", "widget", """
        catch {
            set clipboard [::tk::GetSelection $widget CLIPBOARD]
            catch {$widget delete sel.first sel.last}
            $widget insert insert $clipboard
            ::tk::EntrySeeInsert $widget
        }
        """,
    )
    for widget_class in ("Entry", "Spinbox"):
        app.bind_class(widget_class, "<<Paste>>", "::ssh_manager_paste_classic %W")
