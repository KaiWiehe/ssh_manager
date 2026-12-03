# SSH Manager · UI-Prototyp

Isolierter React-/TypeScript-/Tauri-Prototyp mit fiktiven Servern. Keine SSH-Aufrufe, keine Änderungen an den Daten der bisherigen App. Die Tauri-Hülle hat keine Befehle für Shell, Netzwerk oder App-Daten registriert.

## Start

In diesem Ordner:

```powershell
npm.cmd ci
npm.cmd run dev
```

Preview: http://127.0.0.1:1420

Windows-Desktop: `npm.cmd run tauri -- dev` (Rust, MSVC Build Tools und WebView2 erforderlich). Eigenständiger lokaler Test-Build ohne Installer: `npm.cmd run tauri -- build --no-bundle`. Ein vorhandenes WebView2 wird vorausgesetzt.

## Prüfen

```powershell
npm.cmd run build
npm.cmd test
```

Die Browser-Tests nutzen den installierten Microsoft Edge. Unter **Massen-Neustart** mit 30 und 300 Testservern scrollen und dabei die Vorprüfung simulieren. Es werden nur die sichtbaren Zeilen plus ein kleiner Puffer gerendert. Statusänderungen kommen gebündelt und ändern nicht die Zeilenhöhe. Der Test prüft sichtbares Listenende, Anzahl der gerenderten Zeilen, Auswahl und Statusaktualisierung ohne Sprung an den Anfang.

Die alte Tkinter-Ansicht wird nicht verändert. Ihr Layout verwaltet je Server ein Canvas-Fenster und verarbeitet Layoutänderungen separat; ob das den konkreten Ruckler verursacht, müsste in der alten App mit einem Profiler gemessen werden. Die Demo ist kein belastbarer Vorher-/Nachher-Benchmark.
