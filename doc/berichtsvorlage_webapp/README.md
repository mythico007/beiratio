# Berichtsvorlage für eine Webapplikation

Die Vorlage bildet die Grundstruktur des Word-Berichts ab: Objektkennung und Berichtsjahr, Titel, Metadaten, Titelbild sowie beliebig viele Monatsabschnitte mit Einträgen, Listen und Bildern.

## Dateien
- `bericht-template.hbs`: semantische Handlebars-Vorlage
- `bericht.css`: Bildschirm- und A4-Drucklayout
- `bericht-daten.beispiel.json`: Datenvertrag und Beispieldaten
- `render-report.mjs`: PDF-Erzeugung mit Playwright/Chromium
- `package.json`: Node-Abhängigkeiten

## Verwendung
1. Node.js ab Version 22 installieren.
2. Im Ordner `npm ci` und `npx playwright install chromium` ausführen.
3. Berichtsdaten in einer JSON-Datei bereitstellen.
4. `node render-report.mjs bericht-daten.beispiel.json bericht.pdf` ausführen.

## Einbindung in eine bestehende Webapplikation
Die Daten können statt aus JSON direkt aus einer Datenbank oder API kommen. Der Ereignisnotizen-Export der Anwendung verwendet diese Dateien direkt und übergibt WEG, Ersteller, Zeitraum und Monatsabschnitte über Standardeingabe an `node render-report.mjs - -`; das PDF kommt über Standardausgabe zurück. Beispieldaten werden nicht übernommen.

Der Server rendert Handlebars zu HTML; Playwright druckt dasselbe HTML mit `printBackground: true` als A4-PDF. CSS wird eingebettet, temporäre HTML-Dateien sind nicht erforderlich. Zur Vermeidung externer Abrufe sind nur Bilder als Data-URL zugelassen. Die Anwendung liefert derzeit kein Titelbild und verwendet den vorgesehenen Platzhalter. JavaScript im Bericht ist deaktiviert, sämtliche Textwerte werden HTML-escaped. Der Renderer schließt den Browser auch bei Fehlern. Docker und Deployment-Paket enthalten Vorlage und Laufzeitabhängigkeiten.

## Wichtige PDF-Regeln
- Lange Einträge dürfen umbrechen; `keepTogether: true` hält kurze Einträge zusammen.
- Monatsüberschriften bleiben beim folgenden Inhalt.
- Absätze verwenden `orphans` und `widows`, um einzelne Zeilen am Seitenrand zu vermeiden.
- Das Titelblatt beginnt den eigentlichen Bericht auf einer neuen Seite.
- PDF-Fußzeilen werden durch Playwright mit tatsächlichen Seitenzahlen erzeugt; die HTML-Fußzeile wird dabei ausgeblendet.
