# Mitwirken

Vielen Dank für dein Interesse an Beiratio. Fehlerberichte, Vorschläge und
Pull Requests sind willkommen.

## Fehler und Vorschläge

Nutze die GitHub-Vorlagen für Fehlerberichte und Funktionswünsche. Teile keine
echten Namen, Zugangsdaten, Schlüssel, Adressen, WEG-Unterlagen oder sonstige
personenbezogene beziehungsweise vertrauliche Daten. Beispiele und
Screenshots müssen vollständig anonymisiert sein.

Sicherheitslücken bitte nicht als öffentliches Issue melden. Folge stattdessen
der [Security Policy](SECURITY.md).

## Pull Requests

1. Erstelle für deine Änderung einen eigenen Branch.
2. Beschreibe im Pull Request das Problem, die Lösung und gegebenenfalls
   sichtbare Verhaltensänderungen.
3. Ergänze oder aktualisiere gezielte Tests, wenn sich Verhalten ändert.
4. Führe die passenden Prüfungen aus:
   - Backend: `pip install -r backend\requirements-dev.txt`, danach in
     `backend`: `ruff check app tests` und `pytest`
   - Frontend: in `frontend`: `npm ci`, `npm run lint`, `npm test` und
     `npm run build`
5. Stelle sicher, dass keine Geheimnisse, lokalen Datenbanken, Uploads oder
   echten Nutzerdaten enthalten sind.

GitHub Actions führt die Prüfungen bei Pushes und Pull Requests aus. Änderungen
an der API müssen weiterhin Rollen- und WEG-Zugriff serverseitig durchsetzen.
Bitte füge keine Abhängigkeiten hinzu, wenn die Änderung ohne sie auskommt.

Mit dem Einreichen eines Beitrags erklärst du, dass du berechtigt bist, ihn
unter der [Apache-2.0-Lizenz](LICENSE) bereitzustellen.
