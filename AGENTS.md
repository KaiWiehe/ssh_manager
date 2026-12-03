# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

## Commands

```bash
# App starten
python ssh_manager.py

# Tests ausführen
python -m pytest tests/

# Einzelnen Test ausführen
python -m pytest tests/test_logic.py::test_build_wt_command_single_session

# Syntax prüfen
python -m py_compile ssh_manager.py ssh_manager_app/*.py

# Syntax prüfen unter PowerShell (Wildcard wird sonst nicht expandiert)
$files = @('ssh_manager.py') + (Get-ChildItem -Path ssh_manager_app -Filter *.py | ForEach-Object { $_.FullName }); python -m py_compile @files

# Portable Windows-EXE bauen (auf Windows)
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1

# Patch-Version für eine abgeschlossene Änderung erhöhen
python scripts/bump_version.py

# App- und EXE-Version auf Konsistenz prüfen
python scripts/bump_version.py --check
```

App-Laufzeit: Python-Standardbibliothek plus `ttkbootstrap` und `Pillow`; feste Versionen stehen in `requirements.txt`.
Aus tkinter genutzte Module: `tk`, `ttk`, `messagebox`, `simpledialog`, `filedialog`.

## Architektur

Die App war ursprünglich fast komplett in `ssh_manager.py`, wurde inzwischen aber vorsichtig in Module aufgeteilt. `ssh_manager.py` bleibt eine dünne Bootstrap-Shell mit `SSHManagerApp`, Fenster-Icon und zentraler Verdrahtung.

### Datenfluss

```
Registry (WinSCP)      ──┐
~/.ssh/config          ──┼──► storage/core ──► actions_ui.build_visible_sessions(app) ──► SessionTree.populate()
FileZilla sitemanager  ──┤
app_sessions.json      ──┤
notes.json / settings  ──┘
```

`SSHManagerApp` lädt beim Start WinSCP, SSH Config, FileZilla und eigene App-Sessions, filtert sie anhand der Anzeige-Einstellungen und gibt die sichtbaren Sessions an `SessionTree` weiter. Der "SSH Config"-Ordner wird immer oben sortiert, FileZilla landet unter `FileZilla Config`.

### Schichten / Module

**`ssh_manager.py`**
- enthält primär `SSHManagerApp` plus `set_window_icon()`
- zentrale Verdrahtung zwischen UI, Tree, Dialogen, Storage und Terminal-/Registry-Logik
- muss weiter direkt per `python ssh_manager.py` startbar bleiben

**`ssh_manager_app/constants.py`**
- App-Konstanten, Dateipfade, Standardordnernamen

**`ssh_manager_app/models.py`**
- `Session`
- Settings-Dataclasses (`ToolbarSettings`, `WindowsTerminalSettings`, `SourceVisibilitySettings`, `ImportSettings`, `AppearanceSettings`, `AppSettings`)
- `color_tag()`
- `default_settings()` / `settings_to_dict()`

**`ssh_manager_app/storage.py`**
- Laden/Speichern von Settings, UI-State, Notes, App-Sessions
- Loader für FileZilla und SSH Config

**`ssh_manager_app/core.py`**
- `parse_session_key()`
- `build_wt_command()`
- `build_jump_wt_command()`
- `build_remote_command_wt_command()`
- `build_remote_script_wt_command()` für lokale/remote Skript-Runbooks per SSH
- `build_ssh_copy_id_command()`
- `build_ssh_remove_key_command()`
- `build_ssh_tunnel_command()`
- `check_host_reachable()`
- `_create_checkbox_images()`
- `TerminalLauncher`
- `RegistryReader`

**`ssh_manager_app/tree.py`**
- `SessionTree(ttk.Frame)` – Haupt-Treeview mit Checkboxen, Farben, Kontextmenüs und Notes-Tooltip/Info-Anbindung

**`ssh_manager_app/dialogs_base.py`**
- `UserDialog`
- `_build_quickselect_buttons()`
- `resolve_user_dialog_defaults()`

**`ssh_manager_app/dialogs_move_folder.py`**
- `MoveFolderDialog`

**`ssh_manager_app/dialogs_remote.py`**
- `JumpHostDialog`
- `RemoteCommandDialog` für Remote-Befehle und Skript-Runbooks
- `RemoteFavoriteEditDialog` für Runbook-Favoriten mit Name, Notiz und Pin-Status
- `RemoteCommandConfirmDialog`
- `SshCopyIdDialog`
- `SshRemoveKeyDialog`
- `SshTunnelDialog`

**`ssh_manager_app/dialogs_session_edit.py`**
- `SessionEditDialog`

**`ssh_manager_app/dialogs_settings_misc.py`**
- `SettingsView`
- `SshConfigInspectDialog`

**`ssh_manager_app/dialogs_toast.py`**
- `ToastNotification`

**`ssh_manager_app/dialogs.py`**
- nur Kompatibilitäts-Aggregator für bestehende Imports

**`ssh_manager_app/ui.py`**
- `configure_app_styles()` / Theme-Styling inkl. Dark Mode
- `refresh_checkbox_images()`
- `build_main_ui()`

**`ssh_manager_app/themes.py`**
- Theme-Paletten für Light/Dark/Midnight

**`ssh_manager_app/version.py`**
- `APP_NAME` / `APP_VERSION` / `APP_DISPLAY_NAME` für App-Name, UI und Packaging

**Weitere Module / aktuelle Zuständigkeiten**
- `actions_ui.py`: Settings-Vorschau/Snapshots, Suche, Quellenaufbau, Favoriten/Recent, Rebuild.
- `actions_sessions.py`, `actions_notes.py`: eigene Sessions, Benutzer-Overrides und app-interne Notizen.
- `actions_remote.py`: SSH/Jumphost, Keys, Tunnel und Remote-Runbooks; Benutzerdefaults aus AppSettings.
- `actions_open.py`: WinSCP-Startfolge und SSH-Config-Anzeige; langsame Aufrufe im Hintergrund.
- `actions_dns.py`, `actions_restart.py`, `actions_certificates.py`, `actions_certificate_replace.py`: DNS, Neustartüberwachung und Zertifikatsaktionen.
- `actions_app.py`: Command Palette, App-Abschluss sowie Import/Export-Aktionen.
- `palette.py`, `shortcuts.py`, `help.py`: Suche/Aktionen, Tastenkürzel und Bedienhilfe.
- `dialogs_dns.py`, `dialogs_restart.py`, `dialogs_certificates.py`, `dialogs_certificate_replace.py`, `dialogs_export.py`: zugehörige Dialoge; `dialogs_user.py` bleibt Kompatibilitäts-Reexport.
- `dns_lookup.py`, `exports.py`: reine Auflösungs-/Exportlogik; keine Tk-Widgets.
- `ui_components.py`: gemeinsame Dialog-/Tooltip-/Layoutbausteine.
- `ssh_utils.py`: validierte SSH-Argumente, Ports, Farben, SCP-Ziele und Shell-Quoting.
- `secret_scripts.py`: benutzergebundene DPAPI-Skriptpayloads und Cleanup; entschlüsselte Inhalte bleiben im Prozessspeicher.
- `workers.py`: Worker-Ergebnisse per Queue; `after()` und UI-Callbacks ausschließlich im Tk-Hauptthread.
- `errors.py`: rotierendes `error.log` mit Fehlertyp/Codeposition, ohne Exception-Text, Befehle, Passwörter oder Locals.
- `editor.py`: gemeinsamer VS-Code-Start, inklusive Windows-`code.cmd`.

Aktuelle Richtung: UI/Dialog → Actions → Core/Storage/Hilfsmodule. Bestehende lokale Imports zwischen UI und Actions sind weiterhin vorhanden; diese Übersicht behauptet keinen abgeschlossenen Architekturumbau. `TerminalCommand` trägt strukturierte Tab-Argumente; nicht wieder in Shell-Strings zurückverwandeln. Host-Probes starten ohne Rückfrage mit einem gemeinsamen Pool aus bis zu 24 Workern und ignorieren alte Baumgenerationen. Neustart-Parallelität bleibt unverändert.

**Packaging**
- `requirements.txt` / `requirements-dev.txt` – feste Laufzeit-, Test- und Build-Abhängigkeiten
- `assets/ssh-manager.ico` – App-/EXE-Icon
- `assets/ssh-manager.png` – 256px Runtime-Icon für `iconphoto()`
- `assets/SSH-Logo.svg` – maßgebliche Icon-Quelle, aktuell ein simples schwarzes `>_`-Prompt-Logo
- `assets/SSH-Logo.png` – PNG-Fallback der Icon-Quelle
- `scripts/generate_icon.py` – generiert PNG/ICO-Frames; für das simple Prompt-Logo gibt es einen Pillow-Renderpfad ohne CairoSVG
- `ssh_manager.spec` – PyInstaller-Spec für portable Einzel-EXE
- `scripts/build_windows.ps1` – Windows-Build-Script
- `packaging/ssh_manager_version_info.txt` – Windows-Version-Metadaten

**Datenquellen:**
- `RegistryReader` – liest WinSCP-Sessions aus `HKCU\Software\Martin Prikryl\WinSCP 2\Sessions`
- `load_ssh_config_sessions()` – parst `~/.ssh/config` manuell (kein Parser-Import)
- `load_filezilla_config_sessions()` – liest FileZilla-Sites aus `%APPDATA%\FileZilla\sitemanager.xml`
- `app_sessions.json` – eigene Sessions (source=`app`) und SSH-Alias-Kopien (source=`ssh_alias`)
- `notes.json` – Session-Notizen für alle Quellen, nur app-intern gespeichert

### Session-Typen (`source`-Feld)

| source | Herkunft | SSH-Befehl |
|---|---|---|
| `winscp` | Registry | `ssh USER@HOST` |
| `app` | app_sessions.json | `ssh USER@HOST` |
| `ssh_config` | ~/.ssh/config (live) | `ssh ALIAS` |
| `ssh_alias` | app_sessions.json (Kopie) | `ssh ALIAS` |
| `filezilla_config` | FileZilla `sitemanager.xml` | `ssh USER@HOST` |

`ssh_config`- und `ssh_alias`-Sessions ignorieren den User-Dialog (`is_ssh_config_session = True`). FileZilla-Sessions verhalten sich wie normale Host-basierte Sessions.

Nur `app`- und `ssh_alias`-Sessions sind editierbar (umbenennen, verschieben, löschen, Ordner umbenennen).  
Nur `winscp`-Sessions unterstützen "In WinSCP öffnen".

### Windows Terminal / Quoting-Regeln

Kritisch für alle `build_*_command()`-Funktionen:

- WT parst `;` als eigenen Subcommand-Separator, auch innerhalb von `bash -c "..."`. Daher komplexe Kommandos nicht leichtfertig als verschachtelte Shell-Strings bauen.
- `~` muss **unquoted** bleiben, in single oder double quotes findet keine Tilde-Expansion statt.
- `bash` aus dem System-PATH ist unter Windows mit WSL die WSL-Bash, nicht Git Bash. Immer `_find_git_bash()` verwenden.
- Für einfache Fälle können `bash -c`-Strings funktionieren, aber sobald WT, Git Bash, `ssh`, Here-Docs oder Remote-Shell kombiniert werden, lieber früh auf **temporäre lokale Skriptdateien** wechseln.
- `wt.exe` kann als zusammengesetzter String mit `shell=True` gestartet werden, aber für einzelne direkte Starts ist eine Argumentliste robuster, wenn kein WT-Subcommand-String benötigt wird.
- WinSCP wird mit `subprocess.Popen([winscp_path, session_name])` ohne `shell=True` gestartet (direkte Binary).  
  `session_name` = `"/".join(session.folder_path + [session.display_name])`, z.B. `"TOM/TOM Client/NBB-SVM267"`.
- Bei neuen Features mit Terminal-Startpfaden den kompletten Ausführungspfad Ende-zu-Ende mitdenken: Windows → wt.exe → Git Bash → ssh → Remote-Shell.

### Remote-Befehle und Skript-Runbooks

`RemoteCommandDialog` unterstützt drei Modi:

1. `command` – nur ein Remote-Befehl, keine weiteren Skript-Einstellungen.
2. `local_script` – lokale Datei auswählen, per `scp` nach `/tmp` übertragen, mit Interpreter/Argumenten ausführen und danach wieder löschen.
3. `remote_script` – vorhandenes Skript auf dem Zielhost per Remote-Pfad starten.

Für Skript-Modi gibt es optional `before_command`, `arguments` und `after_command`. Die UI zeigt immer nur die Einstellungen des aktiven Modus; irrelevante Bereiche sollen nicht sichtbar sein. Es gibt keinen Modus „Benutzer pro Host“ mehr: eine komplette Befehlskette nutzt genau einen Benutzer.

Favoriten liegen im UI-State (`remote_command_favorites`) und enthalten das komplette Spec-Dict plus Metadaten wie `name`, `note` und `pinned`. `RemoteFavoriteEditDialog` ist der zentrale Dialog zum Anlegen/Bearbeiten; keine mehreren `simpledialog`-Popups verwenden. Favoriten müssen löschbar und anpinnbar bleiben; angepinnte Einträge stehen oben. History liegt unter `remote_command_history` und ist leichtergewichtig, kann aber ebenfalls Notizen/Labels anzeigen.

`build_remote_script_wt_command()` schreibt lokale temporäre Bash-Dateien und startet diese in Windows Terminal/Git Bash. Der Terminal-Output soll oben die geplante Reihenfolge anzeigen und die tatsächlichen Outputs mit klaren Headern trennen:

- `Output vom Vor-Befehl`
- `Output vom Skript`
- `Output vom Nach-Befehl`

Bei lokalen Skripten zusätzlich den Upload-Schritt sichtbar machen. Änderungen in diesem Bereich müssen Windows → WT → Git Bash → scp/ssh → Remote-Shell Ende-zu-Ende mitdenken.

### SSH-Tunnel (`build_ssh_tunnel_command`)

- `ssh_server`: Server, zu dem SSH sich verbindet (Pflichtfeld)
- `remote_host`: Ziel hinter dem SSH-Server, `"localhost"` = direkter Tunnel (kein Jumphost)
- Befehl: `ssh -N -L localport:remote_host:remoteport user@ssh_server`
- Für Tunnel-Start plus Zusatzinfos im Terminal ist eine **temporäre lokale Bash-Datei** robuster als ein verschachtelter `bash -c`-String.

### Ordner umbenennen (`_rename_folder`)

- Nutzt `simpledialog.askstring` für die Eingabe des neuen Namens
- Ändert `folder_path[depth]` in allen `_app_sessions` deren Pfad-Präfix und alter Name übereinstimmen
- Wirkt rekursiv auf Unterordner (tiefere `folder_path`-Einträge bleiben erhalten)

### Hosts prüfen (`check_host_reachable`)

- TCP-Connect auf Port 22 (oder Session-Port), Timeout 3s
- Läuft in Daemon-Threads, UI-Update via `after(0, ...)`
- Status wird als ✓/✗/⏳-Präfix im Baum-Label angezeigt (`_set_item_status`)
- Status wird beim nächsten `populate()` zurückgesetzt

### Persistenz

`%APPDATA%\SSH-Manager\ui_state.json` speichert geöffnete Ordner, Session-Farben, Suche und Suchverlauf. Änderungen am Baumzustand werden möglichst sofort weggeschrieben, nicht erst beim Beenden.  
`%APPDATA%\SSH-Manager\app_sessions.json` speichert eigene Sessions und SSH-Alias-Kopien.  
`%APPDATA%\SSH-Manager\settings.json` speichert Benutzer-Einstellungen, Toolbar-Sichtbarkeit, Quellenfilter, Windows-Terminal-Optik und Spaltenreihenfolge.  
`%APPDATA%\SSH-Manager\notes.json` speichert Notizen für Sessions aller Quellen.

Wichtige Refactor-Regel: Die Persistenz-Funktionen liegen inzwischen in `ssh_manager_app/storage.py`. Neue Datei- oder JSON-Logik möglichst dort ergänzen, nicht wieder direkt in `ssh_manager.py` verteilen.

Wichtig für den Baumzustand: `SessionTree` hält den vom Benutzer gesetzten Ordnerzustand separat in `_open_folders`. `get_open_folders()` soll diesen stabilen Cache zurückgeben, nicht den gerade sichtbaren Treeview-Zustand während Suche/Rebuild. Programmgesteuerte Rebuilds (`populate`, `refresh`, Suche, Zuletzt verwendet/Favoriten) dürfen keine Treeview-Open/Close-Events persistieren; dafür gibt es `_suppress_open_state_events` und `populate(..., update_open_state=False)` für temporäre Suchansichten.

### Einstellungen / konfigurierbares Verhalten

Früher kamen viele Defaults direkt aus Konstanten. Inzwischen ist das meiste in `settings.json` konfigurierbar und wird in `AppSettings` geladen:

- Quick-Users und Default-User
- Sichtbarkeit der Toolbar-Buttons
- Sichtbarkeit der Quellen in der Hauptansicht (`WinSCP`, `SSH Config`, `FileZilla Config`, `Eigene App-Verbindungen`, `Favoriten`, `Zuletzt verwendet`)
- Import-Optionen für WinSCP-/FileZilla-Benutzer
- Sichtbarkeit der Spalten `Benutzer`, `Hostname`, `Port`, `Notizen`
- Reihenfolge der sichtbaren Spalten per Drag & Drop; `Name` ist die feste Tree-Spalte links
- Themes, Akzentfarbe, UI-/Tree-Schrift und Tree-Zeilenhöhe
- Windows-Terminal-Optik (Profilname, Farben, Titelmodus)

Weiterhin als Konstanten relevant:
- `QUICK_USERS` – Fallback-Defaults für Schnellauswahl
- `DEFAULT_USER` – Fallback-Default
- `PALETTE` – 8 Einträge `(Name, "#rrggbb")` für die Farbauswahl
- `_SSH_CONFIG_DEFAULT_FOLDER` – Anzeigename des SSH-Config-Ordners (`"SSH Config"`)
- `_FILEZILLA_CONFIG_DEFAULT_FOLDER` – Anzeigename des FileZilla-Ordners (`"FileZilla Config"`)

### SessionTree-Callbacks (Übersicht)

| Callback | Signatur | Beschreibung |
|---|---|---|
| `on_selection_changed` | `(count: int)` | Checkbox-Änderung |
| `on_quick_connect` | `(Session)` | Doppelklick / Verbindung öffnen |
| `on_edit_session` | `(Session)` | Bearbeiten-Dialog |
| `on_delete_session` | `(Session)` | Session löschen |
| `on_delete_folder` | `(list[Session], str)` | Ordner löschen |
| `on_rename_folder` | `(str)` | Ordner umbenennen (folder_key) |
| `on_add_session` | `()` | Neue Session ohne Ordner-Preset, u. a. Empty State |
| `on_add_session_in_folder` | `(str)` | Neue Session in Ordner |
| `on_duplicate_ssh_alias` | `(Session)` | SSH-Alias duplizieren |
| `on_duplicate_app_session` | `(Session)` | App-Session duplizieren |
| `on_move_session` | `(Session)` | Einzelne Session verschieben |
| `on_move_sessions` | `(list[Session])` | Mehrere Sessions verschieben |
| `on_inspect_ssh_config` | `(Session)` | `ssh -G` anzeigen |
| `on_open_ssh_config_in_vscode` | `()` | SSH-Config in VS Code |
| `on_deploy_ssh_key` | `(list[Session])` | ssh-copy-id |
| `on_remove_ssh_key` | `(list[Session])` | SSH-Key entfernen |
| `on_open_tunnel` | `(Session \| None)` | Tunnel-Dialog öffnen |
| `on_open_in_winscp` | `(list[Session])` | WinSCP öffnen |
| `on_run_remote_command` | `(list[Session])` | Remote-Befehl auf Hosts ausführen |
| `on_ui_state_changed` | `()` | UI-State sofort persistieren |
| `notes_getter` | `(session_key: str) -> str` | Notizen für Tooltip / Spalte |
| `on_edit_note` | `(Session)` | Notiz bearbeiten |
| `on_set_sessions_username` | `(list[Session])` | festen Benutzer für Auswahl setzen |
| `on_clear_sessions_username` | `(list[Session])` | festen Benutzer für Auswahl entfernen |
| `on_add_favorite` | `(Session, bool)` | einzelne Session zu Favoriten |
| `on_add_favorites` | `(list[Session], bool)` | mehrere Sessions zu Favoriten |
| `on_remove_favorite` | `(Session)` | Favorit entfernen |
| `favorite_keys_getter` | `() -> set[str]` | Favoritenstatus für Kontextmenü |

### Neuere Features / Dinge, die leicht kaputtgehen können

- `SettingsView` wirkt live auf Toolbar, Quellen, Spalten und Appearance. Bei Änderungen an `ToolbarSettings` immer prüfen, ob `SessionTree.update_toolbar_settings()` weiter korrekt verdrahtet ist.
- `displaycolumns` darf **nicht** `"tree"` enthalten. Die Baumspalte bleibt automatisch links, `displaycolumns` enthält nur echte Datenspalten. Ausgeblendete Spalten dürfen nicht in der sichtbaren Reihenfolge auftauchen.
- `SessionTree.populate()` wird auch durch virtuelle Ordner wie `↺ Zuletzt verwendet` ausgelöst. Beim Doppelklick/Quick-Connect darf das Hinzufügen zu Recent keine bestehenden Ordner einklappen oder als geschlossen speichern.
- Während aktiver Suche werden Trefferordner temporär aufgeklappt. Klicks oder Rebuilds in dieser Suchansicht dürfen `_open_folders` nicht überschreiben; beim Leeren der Suche muss der vorherige Benutzerzustand zurückkommen.
- Notizen dürfen **nie** in WinSCP, FileZilla oder `~/.ssh/config` zurückgeschrieben werden. Nur `notes.json` verwenden.
- FileZilla wird nur gelesen, nie geschrieben. Quelle ist `%APPDATA%\FileZilla\sitemanager.xml`.
- Suchverlauf wird live gespeichert. Änderungen an der Suche betreffen auch `ui_state.json`.
- Tooltip für Notizen hängt am `Treeview`-Hover und ist empfindlich. Bei Änderungen an Motion-/Leave-Events vorsichtig sein.
- Leerer Startscreen/Empty State sitzt als Overlay im `SessionTree` und ruft `on_add_session` auf. Er ist bewusst schlicht und zentriert (`EmptyStateContent.TFrame`, `EmptyStateIcon.TLabel`); keine breite Card wieder einführen.
- Session-Favoriten und Zuletzt verwendet sind virtuelle Ordner aus `actions_ui.build_visible_sessions(app)`. Sie dürfen die Original-Quellen nicht verändern.
- Command Palette (`palette.py`): `FocusOut`/`Unmap`-Handling ist empfindlich. Child-Widget-`Unmap`-Events (z.B. Placeholder wird beim Tippen versteckt) dürfen die Palette nicht schließen; nur Unmap des Palette-Toplevels selbst.
- App-Icon: Wenn das Logo geändert wird, immer `assets/SSH-Logo.svg`, `assets/SSH-Logo.png`, `assets/ssh-manager.png` und `assets/ssh-manager.ico` konsistent halten und `scripts/generate_icon.py` ausführen. Kleine 16/20/24px-Frames separat beurteilen, weil das Titelleisten-Icon sonst schnell unlesbar wird.
- Remote-Runner-Favoriten sind davon getrennt und leben als `remote_command_favorites` im UI-State.
- User-Overrides für importierte Quellen werden in `ui_state.json` unter `session_user_overrides` gespeichert, nicht in WinSCP/FileZilla/SSH Config.
- Portable EXE-Build bleibt additive Packaging-Schicht. Python-Start darf dadurch nicht kaputtgehen.

### Arbeitsweise / Abschluss

- Kais Vorgabe vom 27.10.2026: keine nicht abschaltbaren Parallelitätsgrenzen. Bisherige Werte dürfen Defaults bleiben; je Funktion/Lauf muss die Begrenzung änderbar und ausschaltbar sein. `parallelism.py` stellt `ParallelismControl` und `worker_count(total, limit)` bereit; `0` bedeutet alle Ziele dieses Laufs. Keine versteckten Worker-/Startsrate-Grenzen im gewählten Alle-Modus. OS-Ressourcenfehler müssen korrekt gemeldet werden. Seit Kais Änderung vom 03.12.2026 laufen einfache Host-, Diagnose- und DNS-Prüfungen ohne zusätzlichen Parallelitätsregler automatisch mit bis zu 24 Zielen gleichzeitig; die expliziten Regler und Alle-Modi für aufwendigere Läufe bleiben.

- Jede abgeschlossene Code-/UI-Änderung erhöht genau einmal die Patch-Version mit `python scripts/bump_version.py`. Reine Doku-/Notizänderungen benötigen keinen Versionssprung. Das Skript hält `ssh_manager_app/version.py` und `packaging/ssh_manager_version_info.txt` synchron.
- Nach abgeschlossenen Änderungen in diesem Repo automatisch gezielt stagen, sinnvoll committen und `main` nach `origin` pushen, sofern der User nicht ausdrücklich etwas anderes sagt.
- Vor dem Commit mindestens Syntax-Check und relevante Tests laufen lassen. Wenn `tests/test_icon_assets.py` wegen fehlendem `PIL` in der System-Python nicht importiert, das im Abschluss nennen oder mit einer Python-Umgebung prüfen, die Pillow enthält.
- Fallow nur ausführen, wenn ein `package.json` vorhanden ist; aktuell ist das Projekt Python-only.

### Refactor-Learnings (sehr wichtig)

- Keine großen Refactor-Sprünge in einem Zug. Lieber kleine Schnitte und danach sofort validieren.
- Nach jedem Split sofort mindestens `python -m py_compile ssh_manager.py ssh_manager_app/*.py` laufen lassen.
- Wenn UI betroffen ist, danach möglichst auf Windows kurz real testen.
- `from package import *` **nicht** für Namen mit führendem Unterstrich verwenden. Private Konstanten wie `_SSH_CONFIG_DEFAULT_FOLDER` müssen explizit importiert werden.
- Bei Modul-Splits immer prüfen:
  - fehlen Imports im neuen Modul?
  - fehlen danach Methoden in `SSHManagerApp`, auf die UI oder Tree noch zugreifen?
  - wurde wirklich ausführbarer Code extrahiert oder versehentlich nur eine innere Funktion definiert?
- UI-Splits können zu stillen Fehlern führen, bei denen nur eine leere App ohne Traceback erscheint. Dann insbesondere `build_main_ui()` / `grid()` / Callback-Verdrahtung prüfen.
- Nach Split von UI-/Dialog-/Core-Code lieber erst stabilisieren und Imports aufräumen, bevor gleich der nächste große Schnitt folgt.

### Empfohlene weitere Richtung

Wenn weiter refactort wird, zuerst die Testbasis ausbauen und erst danach weitere App-Action-Methoden aus `SSHManagerApp` auslagern. Nicht sofort wieder `__init__` oder den kompletten UI-Startpfad groß umbauen.


### Native Herdr App (ab 0.2.88)

- `herdr_app.py`: zusätzlicher Modus `herdr_app` für `herdr-app.exe` und `hc.exe`; `herdr` bleibt die eigenständige TUI-Integration.
- `terminal_ui.py`: App-IPC im Worker, Rückmeldung und bestätigter WT-Fallback auf Tk. Alle GUI-Terminalstarts einschließlich Dienstaktionen hierüber führen. Zielreservierungen bis Ende nichtmodaler Fallbackfragen halten, auch bei Moduswechsel beachten.
- Explizite lokale Space-IDs, strukturierte argv und benannte Tabs verwenden. `space.new` erzeugt bereits den ersten Tab. Mutierende Aufrufe nach Timeout nie automatisch wiederholen; ein angelegter Tab ist kein Remote-Erfolg. Sicher ungestartete Skripte bereinigen, bei unklarem Start betroffene Skripte erhalten. `sshm` bleibt im geerbten Terminal.

### CLI (ab 0.2.79)

- `sshm.py`, `cli.py`: separater Konsoleneinstieg ohne Tk-Fenster; `ssh_manager.py` bleibt GUI-Einstieg.
- `session_catalog.py`: gemeinsamer effektiver Benutzer und CLI-Katalog über alle Quellen, unabhängig von GUI-Sichtbarkeit; Aliase dem SSH-Client überlassen.
- `cli_search.py`, `cli_ui.py`: Fuzzy-Suche mit echtem Elternbaum, stabilen Datensatz-IDs und kontrollierter Darstellung von Terminal-Steuerzeichen. Favoriten/Recent filtern den Originalbaum. Details rechts, bei schmalen Fenstern darunter.
- F4 bzw. Enter ohne Benutzer öffnet im Picker das Benutzerfenster (freie Eingabe + Quick-Users). Der Benutzer gilt nur für diese Verbindung und wird nie gespeichert; Aliase erhalten ihn per `ssh -l` (Kai 30.10.2026).
- `cli_launch.py`: aktuelles Terminal und geerbte Handles/Agent-Umgebung erhalten, kein WT-/Herdr-Neustart. MSYS-SSH benötigt Bash mit konstantem `exec "$@"` und separaten Argumenten für korrekte Strg+C-Weitergabe. Konsolenmodi und Signalhandler restaurieren.
- `storage.record_recent_sessions()` und `state_lock.py`: kurze prozessübergreifende Transaktionen; aktuelle Disk-Reihenfolge bei GUI-Delete/Undo erhalten. Auch späteres Speichern eines alten GUI-Snapshots darf neue CLI-Starts nicht verdrängen. Kein Dateilock während SSH.
- `ssh_manager.spec` baut GUI und `sshm.exe`; beide Artefakte prüfen. `scripts/install_cli.ps1` bietet persönliche Installation/PATH mit Environment-Broadcast, keine Profiländerung.
- Einrichtung vom Git-/ZIP-Download über EXE-Build bis GUI-/CLI-Installation und Update in README und interner Hilfe (`help.py`) konsistent beschreiben. Die Hilfe enthält die Themen Installation/EXE-Build, CLI und Update/Einrichtungsprobleme; Git-Pull oder Build allein aktualisieren keine separat installierten EXEs.
- `scripts/verify_cli_terminal.py` mit optionalen `requirements-terminal-test.txt` prüft paketierte CLI gegen Loopback-SSH in ConPTY. Testergebnisse müssen ausgelassene Prüfungen kennzeichnen; ConPTY ist keine vollständige WT-/Herdr-Bedienabnahme.

### Handling-Module (ab 0.2.60)

- Hintergrund-SSH für (Massen-)Neustarts, Boot-ID-/SSH-Rückkehr und Dienstprüfungen muss unter Windows ohne Konsolenfenster laufen (`CREATE_NO_WINDOW` am gemeinsamen `_run_ssh`-Prozessstart). Keine kurz aufblinkenden oder den Fokus übernehmenden `ssh.exe`-/cmd-Fenster; bewusst geöffnete interaktive Terminals bleiben separat (Kai 24.11.2026).
- `selection.py`, `dialogs_selection.py`: Einzelzielregel und vollständige Häkchen-Auswahl einschließlich verborgener Treffer.
- `details.py`, `session_filters.py`: Verbindungsdetails und gespeicherte strukturierte Ansichten.
- `runbook_library.py`, `runbook_parameters.py`: getrennte Verwaltung und typisierte Laufzeit-Eingaben. Geheimwerte nie in Favoriten/History ablegen.
- `actions_backup.py`: App-Backup/Restore mit Vorschau; Recovery liegt in storage. Externe Quellen/Keys sind nicht enthalten.
- `services.py`, `diagnosis.py`: fokussierte systemd-Werkzeuge und getrennte DNS/TCP/SSH-Diagnose, standardmäßig acht Diagnoseworker, je Lauf änderbar oder abschaltbar.
- `operation_results.py`: belegte Statusrückmeldung lokaler Terminalskripte. `track_results` nur während des Builds; `result_lines` erfasst den letzten eigenständigen lokalen Status, nicht remote Here-Doc-Inhalte. Terminalstart niemals als Remote-Erfolg bewerten. Retry nur bekannte Fehler mit neuer Vorschau.
- `source_status.py`: protokollierte Quellenloader und gezielter Refresh; fehlend/leer/Fehler unterscheiden.
- `local_undo.py`: bis zu 20 lokale Delta-Schritte dieser App-Sitzung. Remote-Ausführungen nicht dekorieren. Batchänderungen bilden einen Schritt; Undo schreibt Sessions/Notizen/UI-State über das bestehende Recovery-Journal.
- `action_availability.py`, `ui_components.install_context_help`: sichtbare Voraussetzungen und Hilfe direkt am Dialog. Bei Grid-Dialogen `layout="grid"` verwenden; Hilfe und Ursprungsfenster bleiben unabhängig bedienbar, keine Grabs wiederherstellen.
- `restart_templates.py`, `actions_restart_templates.py`, `dialogs_restart_templates.py`: lokale Neustart-Vorlagen mit direkt editierbarer Tabelle, expliziten Benutzern und Service-Sollzuständen. Der zentrale Scheduler sperrt weitere Starts bei Pause/Fehlern; laufende Prüfungen bleiben aktiv. `Session.ssh_user_override` gilt nur für ausdrücklich gesetzte Vorlagenbenutzer bei Aliasen. Vorlagen liegen versioniert unter `toolbar_search_texts.restart_templates` im UI-State und sind Teil von Backup/Restore. Referenzen müssen eindeutig sein; Browser und Start dürfen keine beliebigen Treffer auswählen.
- `result_table.py`: vollständige Tabellenschnappschüsse, Textdetails und Hover für Neustartergebnisse. Treeview-Zellen zeigen einzeilige Vorschauen; vollständige mehrzeilige Werte separat für Details/Kopieren erhalten.
- `service_status.py`: einmalige lesende Massendienststatus-Prüfung aus derselben Neustart-Vorlagenbibliothek, seit Kais Vorgabe vom 29.10.2026 in beiden Vorlagenansichten immer alle Dienstabfragen parallel ohne sichtbaren Begrenzungsregler, und keine sudo-Passwörter/Reboot-Pfade. Je Dienst Soll/Ist, Abweichungen, fehlende Units, SSH-Fehler und keine Dienste unterscheiden; Ergebnisse bleiben nichtmodal. `all_parallel` startet Neustartziele ohne Parallelitätsgrenze und Fehlerpause; begrenzte Parallelität/Seriell bleiben separat. Vorlagenaktionen lesen den aktuellen gemeinsamen Zustand, erhalten andere Vorlagen und blockieren veraltete Änderungen derselben Vorlage bis zum erneuten Öffnen.
- `port_checks.py`, `dialogs_port_check.py`: TCP-Prüfungen von angehakten Linux-Quellservern zu frei eingegebenen/aus Verbindungen gewählten Zielen; standardmäßig acht Quellen parallel, je Lauf änderbar oder abschaltbar. Ergebnisse nach Ziel gruppieren, SSH-/Werkzeugfehler und Abbruch nie als negative TCP-Nachweise zählen. Zielvorlagen unter `toolbar_search_texts.port_check_templates` lesen/schreiben und im Backup validieren. Vorlagenaktionen müssen den aktuellen gemeinsamen Zustand lesen, da mehrere nichtmodale Fenster möglich sind. Zielserver-Auswahl darf Quellhäkchen und TCP-Port nicht verändern; SSH-Aliase lokal auswerten, DNS-Prüfung auf den Quellen. Bei Live-Rebuilds Auswahl, Fokus, Scrollposition und aufgeklappte Zielgruppen erhalten.
- Neustart-Fortschritt/Ergebnisse und die Vorlagenverwaltung sind eigenständige, nichtmodale Arbeitsfenster: kein `grab_set`, kein `transient` zum Hauptfenster, keine Warteschleife beim Ergebnisstart. Das Hauptfenster muss während laufender und abgeschlossener Ergebnisse bedienbar bleiben. Seit Kais Vorgabe vom 29.10.2026 bleiben auch Eingabe-/Speicher-/Startbestätigungen nichtmodal; keine Grabs wiederherstellen.
- Portprüf-Dialog (Kais Korrektur 22.10.2026): vor dem Start und nach Ziel-/Benutzeränderungen alle geplanten Kombinationen als ungeprüfte Vorschau zeigen, ohne SSH auszulösen. Konfigurierte Quick-Access-Benutzer anbieten, feste Benutzer/Aliase respektieren. Mausrad im Zielbereich einschließlich seiner Zeilenkinder lokal binden. Entfernen-Buttons immer direkt bei Erstellung mit Danger-Stil und Papierkorb-Icon dekorieren, auch dynamisch hinzugefügte Zeilen; Icon-Ableitungsstil anschließend nicht durch den Basisstil ersetzen.

- Vorlagenansichten Massen-Neustart/Massendienststatus (Kai 29.10.2026): Dienste ausschließlich über den Servicebrowser auswählen, keine freien Dienstnamen/Plus-Eingabe. Dienstnamen öffnen per Klick den Browser; Sollzustand und Entfernen bleiben je Dienst. Server nur oben hinzufügen oder pro Zeile entfernen, kein Ersetzen/Umsortieren. Dezente Trenner, gepolsterte Tabs und lokale, einmalige Mausrad-Bindings; Scrollposition bei Tabellenänderungen erhalten. Die unbegrenzte Dienststatusprüfung ist unabhängig von den weiterhin wählbaren Neustart-Ablaufmodi.


### Nichtmodale Fenster und kopierbare Texte (Kai 29.10.2026)

- Neue Fenster dürfen beim Öffnen einmal aktiv werden. Das Hauptfenster bleibt jederzeit bedienbar, auch während „Server neu starten“, Benutzereingaben, Bestätigungen und Hilfe. Keine `grab_set`, `transient`, erzwungenen `topmost`- oder wiederholten Fokusaufrufe für App-Fenster. `window_policy.AppWindow` und die lokalen messagebox/simpledialog-Adapter verwenden; Lokale Dateiauswahl weiterhin über `file_picker`: Standarddialoge von Windows verwenden (betriebssystemseitig modal für das aufrufende Fenster); Remote-Dateiauswahl bleibt app-eigen.
- Bestätigungen bleiben erforderlich. `wait_window` dient nur der Rückgabereihenfolge und darf kein Grab setzen. Folgeaktionen müssen Schließen des Owners und Änderungen während der Eingabe berücksichtigen. Wiederholte Eingabe-/Startaktionen für dieselbe Ressource eng absichern, keine globale Hauptfenstersperre einführen. Lokales Undo muss Tk-Event-Reentry von synchron verschachtelten Batchänderungen unterscheiden.
- Angezeigte Texte appweit mit Maus markieren und Strg+C kopieren lassen, ohne Datenänderungen oder Auslösen einer Aktion beim Ziehen. `text_selection` erhält normale Klicks und native Text-/Eingabefelder. Bei eigenen Dragfunktionen (Spaltenreihenfolge) bleibt normales Ziehen erhalten; Strg+Ziehen markiert deren Beschriftung. Die Auswahl ist schreibgeschützt, Esc/Klick außerhalb beendet sie.

- Kais Korrektur vom 27.11.2026 für den SSH Manager: Sichtbaren Text, besonders Haupttitel und Tabellenzellen, direkt an seiner Position markieren und mit Strg+C kopieren. Beim Ziehen darf der Text weder umbrechen noch in einem sichtbaren Rahmen erscheinen. Normale Schaltflächen brauchen keine Textauswahl. Diese Korrektur betrifft die Textmarkierung im bestehenden UI.
