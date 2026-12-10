# Beiratio – Featureliste

Stand: Entwicklungsstand nach Release 26.11.15.1

Diese Übersicht beschreibt den implementierten Funktionsumfang. Sichtbarkeit und Bearbeitungsmöglichkeiten richten sich nach Rollenrechten und WEG-Zugriff. Externe Anbindungen benötigen die jeweilige Konfiguration; die Liste ist keine Zusicherung einer bereits eingerichteten Produktivinstallation.

## WEG-Verwaltung und Stammdaten

- Mehrere Wohnungseigentümergemeinschaften mit getrennten Fachdaten und wechselbarer aktiver WEG.
- Benutzerzugriff auf eine oder mehrere WEGs sowie administrativ festlegbare Reihenfolge der WEG-Auswahl.
- Optionale WEG-Kurzbezeichnung; Darstellung der Auswahl links oben administrativ auf Kurzname, Langname oder beide Namen einstellbar. WEG-Filter, etwa in der WEG-übergreifenden Besprechungsübersicht, zeigen den Langnamen und ergänzen einen gepflegten Kurzname.
- WEGs aktivieren und deaktivieren; inaktive WEGs sind nur Administratoren zugänglich. Löschen setzt Inaktivität, einen erfolgreichen WEG-ZIP-Export mit einmaligem, kurzlebigem Exportnachweis und die exakte Namensbestätigung voraus. Die letzte WEG ist geschützt.
- WEG-Stammdaten mit Name, Anschrift, Land und Verwaltungskontakten einschließlich Erreichbarkeit.
- Gesamt-Miteigentumsanteile (MEAT), Gesamt-Nutzfläche und Grundstücksfläche je WEG.
- Gemeinsame Konfiguration von Dokumentkategorien, Vorgangskategorien, Gewerken und Rollenrechten.

## Eigentümerstruktur, Eigentümer und Mieter

- Einheiten mit Name/ID, Fläche, MEAT, Lage, Vermietungskennzeichen, Kellerkennzeichnung und Bemerkungen anlegen und bearbeiten.
- MEAT als reine Zahl oder ungekürzter Bruch, beispielsweise `16,3/1000`; Berechnungen und Sortierung verwenden den Quotienten.
- Tabellenübersicht mit Einheit, MEAT, QM sowie Eigentümer- und Mieternamen; zusätzliche Stammdaten und Kontaktinformationen sind aufklappbar.
- Mehrere Eigentümer und Mieter je Einheit sowie Zuordnung eines Kontakts zu mehreren Einheiten.
- Alphabetische Kontaktauswahl mit Nachname, Vorname und Firma; vollständiger Name als Rückfall, wenn Vor- und Nachname fehlen.
- Mieterauswahl nur für vermietete Einheiten. Ohne Vermietung erscheint `-`, bei Vermietung ohne zugeordneten Mieter `unbekannt`; ausgeblendete Zuordnungen bleiben erhalten.
- Eigentümer und Mieter lokal anlegen, bearbeiten und nach Bestätigung löschen.
- Telefonnummern mit anklickbaren Symbolen, Zusammenfassung gleicher Nummern und bedingtem Namenszusatz in Klammern außerhalb des Links.
- Warnung vor dem Verlust ungespeicherter Zuordnungen; nach erfolgreichem Speichern klappt die Detailansicht zu.

## CSV-Import der Eigentümerstruktur

- Import in den Einstellungen mit Beispieldatei zum Herunterladen.
- Unterstützte Stammdaten: Name/ID, Fläche, MEAT, Kellerkennzeichnung, Bemerkungen, Lage und Vermietet; optional separater MEAT-Nenner.
- UTF-8, Semikolon oder Komma als Trennzeichen, Dezimalkommas und MEAT-Brüche.
- Neue Einheiten anlegen und bestehende anhand ihrer Name/ID aktualisieren; nicht enthaltene Einheiten und Kontaktzuordnungen bleiben erhalten.
- Vollständige Validierung vor Übernahme: Fehler führen zur Ablehnung der gesamten Datei.

## Adressbücher und Kontaktbearbeitung

- CardDAV-Konfiguration mit getrennten Adressbüchern für Eigentümer, Mieter und Handwerker.
- Einstellungen dienen ausschließlich der Adressbuchkonfiguration; Adresslisten und Bearbeitung befinden sich in den Arbeitsbereichen.
- Lokale Kontaktpflege auch ohne Serververbindung und spätere Synchronisierung mit CardDAV.
- Bei konfiguriertem Adressbuch Kontakte direkt beim Anlegen und Speichern an CardDAV übertragen; Löschungen erst nach ausdrücklicher Bestätigung sofort übertragen.
- Verbindungsfehler und konkurrierende Serveränderungen sichtbar melden, lokale Änderungen erhalten und ausstehende Übertragungen beim Abgleich erneut prüfen.
- vCard-Bearbeitung in einem eigenen Dialog mit den Tabs Allgemein, Anschriften, Details & Notizen sowie vCard & Erweiterungen.
- Erhalt zusätzlicher und unbekannter vCard-Felder, Rohdatenbearbeitung sowie Anzeige und Bearbeitung von Synchronisierungskonflikten.
- Änderungen eines zugeordneten Eigentümer-/Mieterkontakts aktualisieren die verknüpften Einheiten.

## Handwerker und Firmen

- Firmenverzeichnis mit mehreren Gewerken, Tätigkeit, Firmenanschrift, Telefonnummer, E-Mail, Website und Notizen.
- Mehrere Ansprechpartner mit jeweils Name, Telefon und E-Mail anlegen, bearbeiten und entfernen.
- Einheitlicher Ansprechpartnerbestand in Tabelle, Detailansicht, Dashboard-Kontaktkarte und Editor; auch Kontakte ohne Telefonnummer werden angezeigt.
- Ältere Einzelkontaktdaten werden berücksichtigt; abweichende Altdaten bleiben als zusätzliche bearbeitbare Ansprechpartner erhalten.
- Firmen mehreren WEGs zuordnen und wichtige Kontakte auf dem Dashboard anzeigen.
- Firmen samt allen Ansprechpartnern inaktiv setzen (einzeln oder per Mehrfachauswahl); inaktive Firmen sind standardmäßig ausgeblendet, entfallen als wichtige Kontakte und in Auswahllisten, und werden im CardDAV-Adressbuch mit Präfix „[inaktiv]“ im Firmenfeld (`ORG`), Kategorie „Inaktiv“ und `X-BEIRATIO-INACTIVE` markiert; die Namen der Ansprechpartner bleiben unverändert.
- Verknüpfung von Firmen und Ansprechpartnern mit Vorgängen und weiteren Fachbereichen; verwendete Ansprechpartner sind vor Löschung geschützt.

## Vorgangsmanagement und Verknüpfungen

- Vorgänge mit optionaler systemweit eindeutiger Nummer, Erstellungsdatum, Kategorie, Status, Priorität, Frist und Beschreibung.
- Verantwortliche aus der Benutzerauswahl oder Verwaltung sowie ausführende Firma und Ansprechpartner zuordnen.
- Feste Listenfilter für alle, offene und überfällige Vorgänge; offen schließt „Erledigt“ und „Abgeschlossen“ aus, überfällig erfordert zusätzlich eine Frist vor heute.
- Frei benannte Vorgangsfilter mit einem oder mehreren Status unter **Einstellungen bzw. Admin-Einstellungen → Vorgangsstatus** durch Administratoren und Beiräte verwalten. Die Filter gelten WEG-übergreifend, die Treffer bleiben auf die aktuelle WEG beschränkt.
- Entfernte oder umbenannte Status bleiben in bestehenden Filtern gekennzeichnet und können gezielt abgewählt werden; bestehende Vorgänge behalten ihren Status.
- Mehrere Vorgänge mit Projekten, Gewährleistungen, Angeboten, Prüfungen/Wartungen, Beschlüssen, Ereignisnotizen, Tagesordnungspunkten, Terminen, Dokumenten und Firmen verknüpfen.
- Aus einem Facheintrag einen neuen Vorgang anlegen oder bestehende Vorgänge auswählen; Nummern sind dafür nicht erforderlich.
- Bei Anlage aus einer Prüfung/Wartung die aktuell eingereichte Prüfungsnotiz als Beschreibung des neuen Vorgangs übernehmen, auch nach Änderung oder Leerung der Notiz.
- Verknüpfte Einträge und Rückverweise in allen zugehörigen Detailansichten anzeigen, direkt öffnen oder bearbeiten und Zuordnungen entfernen, ohne die Einträge zu löschen.
- Bereichsübergreifende Zuordnungen in den Bearbeitungsdialogen gemeinsam mit den Fachdaten speichern; Rechteprüfung und vollständiges Zurückrollen bei Fehlern.
- Dokument- und Firmenverknüpfungen in Gegenrichtung anzeigen, einschließlich Firmenzuordnungen in Projektaufgaben; bestehende Terminzuordnungen separat von externen Kalenderdaten bearbeiten.
- Bereits verknüpfte Vorgänge bleiben bei neuen Zuordnungen unverändert; Statusänderungen erfolgen je Facheintrag unabhängig.

## Dokumentenmanagement

- Lokale Dokumente in den Formaten PDF, DOCX, XLSX, JPG/JPEG und PNG mit Kategorie, Version, Datum und Notiz hochladen; globale maximale Größe in den Admin-Einstellungen von 1 bis 250 MiB konfigurierbar (Standard 50 MiB).
- Änderungen der Uploadgrenze gelten ohne Neustart für neue Dateien, Versionen und OneDrive-Verweise; vorhandene größere Dateien bleiben nutzbar.
- Download sowie Vorschau für PDF und Bilddateien.
- Mehrere Dokumente mit Facheinträgen verknüpfen; Auswahl mit Suche, Kategorienfilter und Seitenaufteilung.
- Standardmäßig neueste Dateistände anzeigen; ältere Versionen pro Dokument als vollständige, beim Sortieren zusammenhängende Tabellenzeilen aufklappen oder global einblenden. Versionsnummern in beschrifteten Versionsfeldern ohne überflüssigen Präfix anzeigen.
- Nachvollziehbare API-Fehler mit konkretem Grund bzw. dokumentiertem Fehlercode, HTTP-Status und betroffenem Endpunkt, auch bei Proxy- und Netzwerkfehlern.
- Neue Dateiversionen hochladen, ohne vorhandene Verknüpfungen auf ältere Stände umzubiegen; Hinweis auf veraltete Verknüpfungen und ausdrücklicher Versionswechsel.
- OneDrive-/SharePoint-Verweise über Microsoft Graph einschließlich persönlicher Microsoft-Konten und geschäftlicher Konten.
- Gerätecode-Anmeldung für persönliche Microsoft-Konten ohne Rücksprungadresse, zusätzlich zum bisherigen Anmeldefenster; öffentliche Clientflows müssen in der App-Registrierung aktiviert sein.
- Lokaler Dateicache für OneDrive-Abrufe mit einstellbarer Aufbewahrungsdauer und administrativer Bereinigung.

## Beschlüsse, Angebote, Prüfungen und Gewährleistungen

- Beschlüsse mit Nummer, Titel, Versammlungsdatum, Status, Text sowie Vorgangs- und Dokumentverknüpfungen verwalten.
- Angebote mit Leistung, Firma, Ansprechpartner, Angebotsdatum, Bindefrist, Betrag und Bearbeitungsstatus erfassen.
- Bei Angeboten einen neuen offenen Vorgang vorauswählen; alternativ bestehende Vorgänge verknüpfen oder ohne Vorgang speichern.
- Prüfungen und Wartungen mit Objekt, Prüfungsart, Fälligkeit, Dienstleister, Ansprechpartner, Status und Notizen verwalten.
- Gewährleistungsfälle mit Objekt, Firma, Zeitraum, Status, Verantwortlichem, Notizen und Dokumentverknüpfungen erfassen.

## Projekte

- Projekte mit Beschreibung, Status, Zeitraum, Verantwortlichen und durchführender Firma verwalten.
- Aufgaben und Meilensteine mit Fristen, Verantwortlichen, Firmen-/Ansprechpartnerzuordnungen und Erledigungskennzeichen.
- Fortschrittsanzeige und Hervorhebung überfälliger offener Aufgaben.
- Projektfristen auf dem Dashboard sowie Projekt-Status-, Abschluss- und kombinierte Berichte.

## Zählerstände und Gebäude

- Gebäude mit Einheiten und frei konfigurierbaren Zusatzwerten zur Ablesung sowie Zählerarten, Ableseeinheiten und Einbauorte in den WEG-Stammdaten.
- Zähler je WEG mit Nummer, Art, Gebäude, Einbauort und Einheit sowie datierte Ablesungen mit optionalen Fotos.
- Zählerwechsel mit altem Endstand und neuem Startstand; Übersicht der Ablesedifferenzen über zusammengehörige Wechselzähler.
- Zählerüberwachung: Regeln je Zähler oder als Vorgabe je Zählerart mit konfigurierbarem Zeitraum und zwei Schwellwerten (Warnung/Kritisch); Prüfarten Verbrauch im Zeitraum, Verbrauch pro Tag, Anstieg gegenüber Vorzeitraum, Ablesung überfällig und Unterschreitung. Überschreitungen erscheinen als Hinweis auf dem Dashboard und optional in der täglichen Erinnerungs-E-Mail.

## Versammlungsplanung und Ereignisnotizen

- Tagesordnungspunkte mit Versammlungsdatum, Beschreibung, Status, Ergebnis und datierten Notizen sammeln.
- Bericht für die Besprechung mit der Verwaltung einschließlich noch nicht terminierter Punkte.
- Ereignisnotizen mit Datum, Titel, ausführlichem Text, Firma, Ansprechpartner und Vorgangszuordnung.
- Ereignisnotiz aus einem Vorgang anlegen.
- Auswahl des Berichtsumfangs je Ereignisnotiz und PDF-Ereignisbericht für einen Datumsbereich.

## Kalender und Erinnerungen

- Persönliche und administrative CalDAV-Anbindungen mit Kalendersuche, Verbindungsprüfung und wählbaren beschreibbaren Kalendern.
- Termine bei jedem Abruf synchronisieren und dauerhaft zwischenspeichern; bei CalDAV-Ausfällen bereits gespeicherte Termine anzeigen.
- Termine mit Schreibzugriff anlegen, bearbeiten und löschen; sofortige Übertragung oder dauerhafte Warteschlange mit automatischen Wiederholungen und sichtbarem Synchronisationsstatus. Lokale Vorgangsverknüpfungen je WEG.
- Serientermine anlegen (täglich, wöchentlich mit Wochentagen, monatlich am Kalendertag oder n-ten/letzten Wochentag, jährlich; Intervall; Ende per Datum oder Anzahl) mit Zeitzonen-Unterstützung (`TZID`), Serienregel ändern, einzelne Termine einer Serie ändern, verschieben oder löschen (`RECURRENCE-ID`, `EXDATE`) sowie ganze Serie verschieben.
- Kalenderansicht mit Monat, Woche, Arbeitswoche, Tag und Jahr; Navigation, Datumssprung, Kalenderwochen, Kalenderfarben mit Ein-/Ausblenden, überlappende Termine, Termin per Klick anlegen, Verschieben per Drag & Drop, Alt+Pfeiltasten oder (mobil) Verschiebemodus per Antippen, Wischnavigation und seitlich scrollbares Zeitraster, und Dauer ändern durch Ziehen.
- Kalenderkategorien (`CATEGORIES`) beim Anlegen und Bearbeiten zuweisen.
- Mehrere beschreibbare Kalender mit Zielkalender-Auswahl beim Anlegen, Termine in einen anderen Kalender verschieben und Termine duplizieren.
- Mehrere Erinnerungen je Termin (Voreinstellungen oder eigene Zeit), Teilnehmer (`ATTENDEE`, ohne Einladungsversand) und Überschneidungswarnung im Termin-Dialog.
- Kalenderfarben vom Server (`calendar-color`) übernehmen und anpassen; Druckansicht/PDF und ICS-Export des angezeigten Zeitraums.
- Dashboard-Terminanzeige mit einstellbarem Zeitraum, maximaler Terminanzahl und Kalenderauswahl.
- Öffentliche ICS-Abfallkalender mit Serienterminen, Ausnahmen, Ortsanzeige und wählbarer Text-/Symboldarstellung.
- Automatische E-Mail-Erinnerungen für offene Vorgänge, Wartungen, Gewährleistungsfristen und Projektfristen.
- Versand über SMTP oder Microsoft Graph mit Empfängern, Benutzergruppen, Vorlauf und Versandprotokoll.

## Besprechungsplaner

- Besprechungspunkte je WEG mit Titel, Text, Status, Priorität, Verantwortlichkeit, Besprechungsdatum, Ergebnis und Wiedervorlage verwalten.
- WEG-übergreifende Übersicht für zugängliche WEGs mit Filter; Filterbeschriftungen zeigen Lang- und gegebenenfalls Kurzbezeichnung. Die Anzeige der WEG-Auswahl links oben bleibt separat konfigurierbar.
- Optionale Verknüpfung mit Kalenderterminen, deren Titel den in den WEG-Stammdaten konfigurierten Filter enthält oder die die dort konfigurierte Kalenderkategorie tragen; Terminverschiebungen werden in der Besprechungsübersicht nachvollzogen.
- Globale Statusoptionen und Statusfarben administrativ konfigurieren.

## Berichte und Vorlagen

- Berichtsgenerator mit frei wählbaren Fachbereichen und Spalten sowie Such-, Status-, Datums- und Sortierfiltern.
- PDF- und Excel-/XLSX-Export sowie gespeicherte Berichtskonfigurationen je WEG.
- Vorgangsberichte, Ereignisberichte, Versammlungsberichte, Projektberichte und Einheitenübersichten.
- Eigene DOCX-Vorlagen importieren und mit freigegebenen Berichtsdaten befüllen.
- Verfügbare Template-Variablen je Bericht anzeigen, einschließlich WEG-Stammdaten und ausgewählter Fachbereichsspalten.
- Vorlagenbasierte Einheitenübersicht direkt im Arbeitsbereich erzeugen; die DOCX-Datei kann in Word oder LibreOffice geöffnet und gedruckt werden.
- Berichte berücksichtigen Leserechte, Mehrfachkontaktzuordnungen und MEAT-Brüche.

## Oberfläche und persönliche Einstellungen

- Dashboard mit Kennzahlen, wichtigen Kontakten, Vorgängen, Projektfristen und Kalendern.
- Persönliche Anordnung, Sichtbarkeit und Aufklappzustände der Dashboard-Bereiche je Benutzer und WEG speichern.
- Suchbare und sortierbare Tabellen, Detaildialoge sowie Bearbeitungs- und Löschaktionen entsprechend den Rechten.
- Responsive Darstellung mit mobiler Navigation, beschrifteten Tabellenkarten und angepassten Formularen.
- Vier Schriftgrößen, Breadcrumb-Navigation, Benachrichtigungsglocke und Profilmenü.
- Für alle angemeldeten Benutzer erreichbarer, durchsuchbarer Bereich **Support & Hilfe** mit Bedienungshinweisen, Fehlerbehebung und Supportkontakt.

## Benutzer, Rechte und Kontoschutz

- Rollen Administrator, Beirat, Eigentümer und Leser mit bereichsweisen Rechten für Ansehen, Einfügen, Bearbeiten und Löschen.
- Benutzerverwaltung, WEG-Zugriff, Aktivierung/Deaktivierung und organisatorische Benutzergruppen.
- Eigene Profildaten und Passwort ändern; Passwortzurücksetzung per E-Mail-Einmallink bei eingerichtetem Mailversand.
- Konfigurierbare Passwortregeln und Anmeldeprotokoll.
- TOTP-Authenticator mit lokal erzeugtem QR-Code und einmaligen Wiederherstellungscodes; für Administratoren im Produktivbetrieb verpflichtend.
- Globale OTP-Pflicht für einzelne Benutzer, Benutzergruppen oder alle Konten; sofortige Prüfung laufender Sitzungen und Gruppenmitgliedschaften.
- Optionaler OTP-Verzicht aus ausdrücklich konfigurierten lokalen IPv4-/IPv6-Netzen mit sicherer Proxy-Prüfung; standardmäßig deaktiviert, niemals für Administratoren.
- WEG- und Rollenprüfung in der API, auch für Downloads, Berichte und verknüpfte Daten.

## Historie und Datenaustausch

- Frühere und gelöschte Fachdatenzustände sowie Dokumentversionen anzeigen.
- Administrative Wiederherstellung als neuer Historieneintrag, ohne die bisherige Historie zu überschreiben.
- HMAC-signierte Historienkette und zusätzliche externe Archivprüfpunkte mit sichtbarer Integritätsprüfung.
- WEG-Daten als ZIP exportieren und als neue WEG importieren, einschließlich Einheiten, Kontaktzuordnungen, Fachdaten und lokaler Dokumentversionen.
- Prüfung von Format, Verknüpfungen und Prüfsummen sowie Neuvergabe und Umsetzung von IDs beim Import.
- Beim Löschen einer inaktiven WEG werden WEG-bezogene Anwendungsdaten und lokale Dateien entfernt. Die letzte WEG bleibt geschützt; geteilte Firmen bleiben erhalten, solange sie anderen WEGs zugeordnet sind. Signierte Änderungshistorie wird zur Integritätserhaltung nicht gelöscht. Externe OneDrive-Dateien, Kalendertermine und CardDAV-Kontakte werden nicht auf den jeweiligen Servern gelöscht.

## Voraussetzungen und Abgrenzungen

- HTTPS, externe Konten und Dienste, Mailversand, Schlüsselverwaltung sowie Backups müssen für die jeweilige Installation eingerichtet werden.
- OneDrive-Verweise sind externe Live-Dateien, keine unveränderlichen lokalen Dokumentversionen; der WEG-Export enthält nicht die OneDrive-Originaldateien.
- Der WEG-Export ersetzt keine vollständige Systemsicherung und überträgt keine Benutzerkonten, Zugangsdaten oder persönlichen Dashboard-Layouts.
- Berechtigungen gelten je WEG und Fachbereich, nicht individuell je Dokument oder Eintrag; Benutzergruppen erteilen keine zusätzlichen Rechte.
- Die signierte Historie ist kein WORM-Archiv und keine rechtliche Revisionssicherheitszertifizierung.

Einrichtung, Bedienungsdetails, technische Grenzen und Betriebshinweise stehen in der [README](../README.md).
