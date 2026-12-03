# SSH Manager · UI-Prototyp 2

Eigenständige React-/TypeScript-Oberfläche mit Tauri. V2 nutzt die hellen Farben, das kompakte Raster und die schlichte Toolbar der Eleos-Workbench als Referenz. Die Hauptansicht ist ein verschachtelter Verbindungsbaum über die gesamte Arbeitsfläche, ohne Umgebungsnavigation oder permanenten Detailbereich.

- Ordner und Server ankreuzen, auf- und zuklappen sowie über die Suche filtern. Die Auswahl bleibt bei Änderungen der Suche und beim Wechsel der Ansicht erhalten. Im fokussierten Baum mit Pfeiltasten navigieren und per Leertaste auswählen.
- Massen-Neustart mit ausgewählten Einträgen öffnen, Vorlagenumgebung setzen, für alle übernehmen oder pro Server überschreiben. Pro Server mehrere Dienste mit Sollzustand aktiv/inaktiv festlegen. Der Testlauf-Haken ist ein Entwurfsfeld, kein Freigabeschalter.
- Die Vorprüfung ist eine Simulation mit Testdaten. Kein SSH, keine Zugangsdaten, keine Änderungen an der alten App. Eingaben gelten nur für die aktuelle Sitzung.

## Start

In diesem Ordner `npm.cmd ci` ausführen. Für die Browser-Vorschau `npm.cmd run dev` starten und http://127.0.0.1:1420 öffnen.

Windows-Desktop: `npm.cmd run tauri -- dev` (Rust, MSVC Build Tools und WebView2 erforderlich). Test-EXE ohne Installer: `npm.cmd run tauri -- build --no-bundle`.

## Prüfen

```powershell
npm.cmd run build
npm.cmd test
```

Die Browser-Tests verwenden Microsoft Edge. Sie prüfen Baum, Mehrfachauswahl, Dienste, Umgebungen und das virtualisierte Scrollen mit 30 und 300 Testservern während der Vorprüfung. Die Virtualisierung verwendet feste Zeilenhöhen; die Dienstbearbeitung läuft in einem separaten Dialog. Das ist kein Vorher-/Nachher-Benchmark der alten Tkinter-App.
