import { useMemo, useState } from "react";

type HelpImage = { src: string; alt: string; caption: string };
type Topic = { title: string; keywords?: string; paragraphs: string[]; images?: HelpImage[] };

const topics: Topic[] = [
  { title: "Anmeldung und Profil", keywords: "login passwort otp authenticator wiederherstellung",
    paragraphs: [
      "Melden Sie sich mit Ihrer E-Mail-Adresse und Ihrem Passwort an. Falls verlangt, bestätigen Sie die Anmeldung mit einem Authenticator-Code oder einem einmaligen Wiederherstellungscode.",
      "Über das Profilsymbol ändern Sie Ihren Namen, Ihre E-Mail-Adresse oder Ihr Passwort und verwalten den Authenticator. Nach einer Passwortänderung ist eine erneute Anmeldung erforderlich. Bewahren Sie Wiederherstellungscodes getrennt und sicher auf.",
      "„Passwort vergessen“ funktioniert nur bei eingerichtetem Mailversand. Ein Passwortlink ersetzt keinen zweiten Faktor; bei fehlender App und fehlenden Wiederherstellungscodes wenden Sie sich an die Administration.",
    ] },
  { title: "Navigation, WEG und Berechtigungen", keywords: "rollen leser eigentümer beirat administrator mobil",
    paragraphs: [
      "Wählen Sie links oben die aktuelle WEG und öffnen Sie den gewünschten Arbeitsbereich. Administratoren stellen unter „Admin-Einstellungen → WEGs verwalten“ ein, ob dort Kurzname, Langname oder beide angezeigt werden. WEG-Filter, zum Beispiel in der Besprechungsübersicht, zeigen den Langnamen und ergänzen einen gepflegten Kurzname. Auf kleinen Bildschirmen öffnen Sie die Navigation über die Menütaste. Über die Breadcrumb-Leiste gelangen Sie zur Übersicht zurück; die Schriftgröße ändern Sie oben.",
      "Sichtbare Bereiche und Aktionen hängen von Rolle und WEG-Zugang ab. Ansehen, Einfügen, Bearbeiten und Löschen können getrennt geregelt sein. Fehlt ein Bereich oder eine Aktion, prüfen Sie zuerst die WEG und fragen Sie Ihre Administration nach den Rechten.",
      "Administratoren können WEGs aktivieren oder deaktivieren. Inaktive WEGs sind nur für Administratoren sichtbar. Eine WEG kann nur inaktiv gelöscht werden; die letzte WEG ist geschützt. Zum Löschen zuerst den WEG-Export vollständig herunterladen und danach den WEG-Namen exakt eingeben. Der Nachweis gilt nur kurz und wird nach Änderungen ungültig. Signierte Änderungshistorie sowie Dateien und Kontakte auf externen OneDrive-, Kalender- und CardDAV-Servern werden nicht gelöscht.",
    ] },
  { title: "Übersicht und Dashboard", keywords: "startseite kacheln benachrichtigungen layout",
    paragraphs: [
      "Die Übersicht zeigt je nach Berechtigung Kennzahlen, Vorgänge, Kontakte, Projektfristen, Kalendertermine und Abholungen. Kacheln öffnen die zugehörigen Listen; die Glocke zeigt Hinweise zu überfälligen Vorgängen und anstehenden Prüfungen.",
      "Mit „Dashboard anpassen“ Kacheln ein- oder ausblenden, per Ziehgriff oder Pfeiltasten verschieben und Breite sowie Mindesthöhe wählen. Die Anordnung passt sich kleineren Bildschirmen an. „Anordnung speichern“ gilt für Ihr Konto und die aktuelle WEG; Abbrechen verwirft Änderungen. Kalenderauswahl und Anzeigezeitraum können dort ebenfalls angepasst werden.",
      "„Neue Vorgänge pro Woche“ zeigt die aktuell vorhandenen Vorgänge anhand ihres bearbeitbaren Erstellungsdatums für die letzten acht Kalenderwochen. Gelöschte Vorgänge fehlen; die aktuelle Woche ist unvollständig.",
    ] },
  { title: "Listen, Details und Verknüpfungen", keywords: "suche sortierung spaltenreihenfolge löschen zusammenhänge zuordnen zugeordnet filter chips",
    paragraphs: [
      "In Fachlisten können Sie suchen, sortieren und Details öffnen. Mit entsprechender Berechtigung bearbeiten oder löschen Sie Einträge; eine Löschung verlangt eine Bestätigung.",
      "Unter „Spaltenreihenfolge“ lassen sich die Spalten einschließlich Aktionen mit den Pfeilen verschieben oder zurücksetzen. Am Tabellenkopf können Sie sie auch am Griff ziehen. Die Einstellung wird je Liste in Ihrem Benutzerkonto für alle WEGs und Geräte gespeichert.",
      "Facheinträge lassen sich mit bestehenden Vorgängen verbinden oder beim Anlegen mit einem neuen Vorgang verknüpfen. In den Details öffnen oder entfernen Sie Verknüpfungen, ohne die beteiligten Einträge zu löschen. Statusänderungen gelten nicht automatisch für andere Einträge.",
      "Verknüpfte Einträge und Firmenkontakte öffnen sich als Detailfenster über dem bisherigen Arbeitsbereich. Mit „Zurück“ gelangen Sie zu den zuvor geöffneten Details, mit „Schließen“ zur Ausgangsansicht. Berechtigte können verknüpfte Einträge dort auch bearbeiten oder nach Bestätigung löschen, ohne den Arbeitsbereich zu verlassen. Bei Terminen lassen sich so die Zuordnungen bearbeiten; der Termin selbst wird im Kalender geändert.",
      "Im Bearbeitungsdialog finden Sie die „Bereichsübergreifenden Verknüpfungen“. Über das Suchfeld und den Bereichsfilter grenzen Sie die Liste ein; „Nur zugeordnete anzeigen“ blendet alles andere aus. Zugeordnete Einträge stehen oben als farbige Kennzeichnungen, über das „×“ heben Sie die Zuordnung wieder auf. Die Liste zeigt zunächst 50 Einträge; „Weitere anzeigen“ lädt die nächsten. Änderungen werden erst mit „Speichern“ übernommen; entfernte Zuordnungen löschen keine Einträge.",
    ],
    images: [
      { src: "/help/verknuepfungen-editor.png", alt: "Bereichsübergreifende Verknüpfungen mit Suchfeld, Bereichsfilter, farbigen Kennzeichnungen und Trefferliste", caption: "Verknüpfungen im Bearbeitungsdialog: zugeordnete Einträge oben, darunter die scrollbare Liste." },
      { src: "/help/verknuepfungen-filter.png", alt: "Verknüpfungsliste gefiltert nach Bereich Angebote und Suchbegriff Variante 1", caption: "Mit Bereichsfilter und Suche finden Sie auch in langen Listen schnell den richtigen Eintrag." },
      { src: "/help/verknuepfungen-mobil.png", alt: "Verknüpfungsauswahl in der Smartphone-Ansicht", caption: "Auf dem Smartphone steht dieselbe Auswahl untereinander zur Verfügung." },
    ] },
  { title: "Vorgänge", keywords: "aufgaben frist priorität verantwortlich status vorgangsfilter listenfilter statusgruppe",
    paragraphs: [
      "Unter „Vorgänge“ ein Anliegen mit Titel, Kategorie, Status, Priorität, Frist und Zuständigkeit anlegen oder bearbeiten. Vorgangsnummern sind optional. Firma, Ansprechpartner und Dokumente können zugeordnet werden.",
      "Über den Listenfilter wählen Sie „Alle Vorgänge“, „Offene Vorgänge“, „Überfällige Vorgänge“ oder einen zusätzlich eingerichteten Filter. Offen schließt die Status „Erledigt“ und „Abgeschlossen“ aus; überfällig sind offene Vorgänge mit einer Frist vor heute. Die Dashboard-Kacheln öffnen weiterhin die festen Filter.",
      "Administratoren und Beiräte können unter „Einstellungen“ beziehungsweise „Admin-Einstellungen → Vorgangsstatus“ mit „Filter hinzufügen“ einen Namen und mindestens einen Status wählen. Ein Filter zeigt Vorgänge mit einem der ausgewählten Status. Änderungen und das Entfernen eines Filters mit „Speichern“ übernehmen.",
      "Die Filterkonfiguration gilt für alle WEGs; die Vorgangsliste zeigt nur Einträge der aktuell gewählten WEG. Wird ein Status aus der Statusliste entfernt oder umbenannt, bleibt er in bestehenden Filtern erhalten und als nicht mehr vorhandener Status gekennzeichnet, bis er dort abgewählt wird. So bleiben ältere Vorgänge auffindbar.",
      "In den Details finden Sie verknüpfte Angebote, Prüfungen, Projekte und weitere Einträge; über die Historie sind frühere Zustände einsehbar.",
    ] },
  { title: "Dokumente und Versionen", keywords: "upload download pdf vorschau datei",
    paragraphs: [
      "Unter „Dokumente“ eine Datei hochladen oder bei eingerichteter OneDrive-Anbindung einen externen Verweis anlegen. Unterstützt werden PDF, DOCX, XLSX, JPG/JPEG und PNG. Die Administration legt die maximale Uploadgröße fest.",
      "PDF und Bilder können Sie in der Vorschau öffnen; alle unterstützten Dateien lassen sich herunterladen. Neue Dateiversionen werden am Dokument hochgeladen. Ältere Stände bleiben in der Historie; bestehende Verknüpfungen werden nicht automatisch auf die neue Version umgestellt.",
    ] },
  { title: "OneDrive und SharePoint", keywords: "microsoft family gerätecode oauth cloud dateipfad",
    paragraphs: [
      "Die Administration richtet unter „Admin-Einstellungen → OneDrive & Dokumentcache“ die Verbindung ein. Für persönliche Konten mit Gerätecode öffentliche Clientflows in der Microsoft-App-Registrierung erlauben und den angezeigten Code unter microsoft.com/devicelogin eingeben. Alternativ ist das Anmeldefenster mit passender Rücksprungadresse verfügbar.",
      "Bei persönlichen Konten wird ein Dateipfad relativ zum OneDrive-Hauptordner verwendet; bei geschäftlichen App-only-Konten ein geeigneter Freigabelink. Die Anbindung liest Dateien nur. OneDrive-Dateien sind externe Live-Dateien und nicht Teil des WEG-Exportarchivs; Originale separat sichern.",
    ] },
  { title: "Beschlüsse", keywords: "versammlung beschluss dokument",
    paragraphs: ["Unter „Beschlüsse“ Nummer, Titel, Versammlungsdatum, Status und Beschlusstext erfassen. Vorgänge und Dokumente können zugeordnet und in den Details wieder geöffnet werden."] },
  { title: "Angebote", keywords: "anbieter bindefrist preis firma",
    paragraphs: ["Unter „Angebote“ Leistung, Firma, Ansprechpartner, Preis sowie optional Angebotsdatum und Bindefrist erfassen. Ein neuer Vorgang ist zunächst vorausgewählt; Sie können stattdessen bestehende Vorgänge wählen oder ohne Vorgang speichern. Die Bindefrist darf nicht vor dem Angebotsdatum liegen."] },
  { title: "Prüfungen und Wartungen", keywords: "inspektion fälligkeit wartungsnotiz",
    paragraphs: ["Unter „Prüfungen & Wartungen“ Objekt, Art, Fälligkeit, Dienstleister, Status und Notizen pflegen. Bei Bedarf einen Vorgang aus der Prüfung anlegen; die aktuelle Prüfungsnotiz wird als Beschreibung übernommen. Die Übersicht und die Glocke zeigen anstehende Prüfungen entsprechend den Rechten."] },
  { title: "Gewährleistungen", keywords: "mängel frist firma",
    paragraphs: ["Unter „Gewährleistungen“ Fälle mit Objekt, Firma, Zeitraum, Status, Verantwortung, Notizen und Dokumenten erfassen. Fristen können bei eingerichteten E-Mail-Erinnerungen berücksichtigt werden."] },
  { title: "Handwerker und Firmen", keywords: "kontakt adressbuch ansprechpartner gewerke",
    paragraphs: [
      "Im Firmenverzeichnis Firmen, Gewerke, Kontaktdaten und mehrere Ansprechpartner pflegen. Firmen können mehreren WEGs zugeordnet werden; gemeinsame Kontaktdaten gelten für alle zugeordneten WEGs. Wichtige Kontakte erscheinen auf dem Dashboard.",
      "Das Handwerker-Adressbuch lässt sich im Arbeitsbereich öffnen. CardDAV wird in den Einstellungen konfiguriert; Synchronisationsfehler und Konflikte müssen dort beziehungsweise im Adressbuch beachtet werden.",
      "Nicht mehr aktive Firmen setzen Sie im Bearbeitungsdialog auf „Inaktiv“ oder in der Liste per Mehrfachauswahl („Inaktiv setzen“ bzw. „Reaktivieren“). Inaktive Firmen sind in der Liste ausgeblendet („Inaktive anzeigen“ blendet sie ein), erscheinen nicht mehr als wichtige Kontakte und werden in Auswahllisten nur angeboten, wenn sie bereits zugeordnet sind. Im CardDAV-Adressbuch tragen die Firmenangabe (nicht der Name der Ansprechpartner) den Zusatz „[inaktiv]“ und alle zugehörigen Kontakte die Kategorie „Inaktiv“.",
    ] },
  { title: "Eigentümer, Mieter und Einheiten", keywords: "meat wohnung kontakt csv",
    paragraphs: [
      "Unter „Eigentümer & Mieter“ Einheiten mit Fläche, Lage, MEAT und Vermietungskennzeichen verwalten. MEAT kann als Zahl oder Bruch eingegeben werden. Mehrere Eigentümer oder Mieter lassen sich einer Einheit zuordnen; Änderungen der Zuordnung speichern.",
      "Eigentümer und Mieter im jeweiligen Adressbuch anlegen und bearbeiten. Bei nicht vermieteten Einheiten ist die Mieterauswahl ausgeblendet. Unter „Einstellungen → Eigentümerstruktur (CSV)“ können berechtigte Benutzer eine geprüfte CSV-Datei importieren.",
    ] },
  { title: "Adressbücher und CardDAV", keywords: "kontakte vcard synchronisieren konflikt",
    paragraphs: [
      "Unter „Einstellungen → Kontakte“ die CardDAV-Adressbücher für Eigentümer, Mieter und Handwerker konfigurieren. Kontakte werden in den jeweiligen Arbeitsbereichen gepflegt und können auch lokal angelegt werden.",
      "Bei aktiver Verbindung werden Änderungen direkt übertragen. Bei Verbindungsfehlern bleiben lokale Änderungen erhalten; ausstehende Übertragungen und Konflikte im Adressbuch prüfen und gegebenenfalls synchronisieren. Löschungen müssen bestätigt werden. Inaktive Firmen werden im Firmenfeld mit „[inaktiv]“ und bei allen Kontakten mit der Kategorie „Inaktiv“ markiert, damit sie sich im Adressbuch filtern lassen; die Namen der Ansprechpartner bleiben unverändert.",
    ] },
  { title: "Projekte, Aufgaben und Meilensteine", keywords: "fortschritt fristen vorhaben",
    paragraphs: ["Unter „Projekte“ ein Vorhaben mit Zeitraum, Status, Verantwortung und Firma anlegen. Aufgaben und Meilensteine erhalten bei Bedarf Verantwortliche und Fristen. Erledigte Einträge beeinflussen den Fortschritt; offene Fristen erscheinen auf dem Dashboard. Projektberichte stehen unter „Berichte“ bereit."] },
  { title: "Versammlungsplanung und Ereignisnotizen", keywords: "tagesordnung jahresbericht protokoll",
    paragraphs: [
      "Unter „Versammlungsplanung“ Tagesordnungspunkte mit Termin, Beschreibung, Status und Ergebnis sammeln. Der Versammlungsbericht kann einen Termin oder noch nicht terminierte Punkte umfassen.",
      "Unter „Ereignisnotizen“ Ereignisse mit Datum, Titel und Text dokumentieren und gegebenenfalls Vorgänge oder Firmen verknüpfen. Der Berichtsumfang je Notiz bestimmt die Aufnahme in den Ereignisbericht.",
    ] },
  { title: "Besprechungsplaner", keywords: "besprechung weg filter kurzname langname kalendertermin statusfarbe",
    paragraphs: [
      "Besprechungspunkte werden einer WEG zugeordnet. In der ausklappbaren WEG-übergreifenden Übersicht können Sie nach WEG filtern; der Filter zeigt den Langnamen und ergänzt, sofern vorhanden, den Kurzname. Die WEG-Auswahl links oben wird unabhängig davon in den Admin-Einstellungen konfiguriert.",
      "Ein optionaler Kalendertermin wird angeboten, wenn sein Titel den in den WEG-Stammdaten hinterlegten Filtertext enthält oder er die dort hinterlegte Kalenderkategorie (zum Beispiel eine Outlook-Kategorie) trägt. Beide Angaben gelten je WEG. Verschiebt sich der verknüpfte Termin, wird die Änderung in der Übersicht nachvollzogen. Statusoptionen und Statusfarben verwalten Administratoren unter „Einstellungen → Besprechungsstatus“.",
    ] },
  { title: "Termine und Kalender", keywords: "caldav schreiben erinnerung serie wiederholung monat woche arbeitswoche tag jahr drag drop verschieben kategorie",
    paragraphs: [
      "Persönliche Kalender unter „Einstellungen → Kalender“, gemeinsame Kalender unter „Admin-Einstellungen → Kalender“ anbinden und Verbindung prüfen. Zum Anlegen eines Termins ist mindestens ein beschreibbarer Kalender nötig.",
      "Unter „Termine“ wechseln Sie zwischen „Liste“ und „Kalender“. Der Kalender bietet Monat, Woche, Arbeitswoche (Montag bis Freitag), Tag und Jahr mit Vor/Zurück, „Heute“, Datumssprung und Farben je Kalender, die sich über die Legende ein- und ausblenden lassen. Ein Klick auf einen Termin öffnet die Details; ein Klick in einen freien Bereich des Zeitrasters oder auf „+“ in einer Monatszelle legt einen neuen Termin mit vorbelegter Zeit an.",
      "Termine verschieben Sie per Ziehen auf einen anderen Tag oder eine andere Zeit; die Dauer ändern Sie am unteren Rand des Termins. Per Tastatur verschiebt Alt+Pfeil den fokussierten Termin. Auf dem Smartphone wischen Sie nach links oder rechts, um die Zeitspanne zu wechseln, und verschieben einen Termin über „Im Kalender verschieben“ in den Termindetails: danach tippen Sie auf den neuen Tag bzw. die neue Zeit. Bei Serien fragt Beiratio, ob nur dieser Termin oder die gesamte Serie betroffen ist.",
      "Beim Anlegen lässt sich eine Wiederholung festlegen: täglich, wöchentlich (mit Wochentagen), monatlich (am Kalendertag oder am n-ten bzw. letzten Wochentag) oder jährlich, mit Intervall und Serienende als Datum oder Anzahl. Bestehende Serien können Sie als Ganzes bearbeiten, einzelne Termine ändern, verschieben oder aus der Serie löschen. Die Kalenderkategorie der WEG lässt sich per Checkbox zuweisen.",
      "Mehrere Kalender können beschreibbar sein: Beim Anlegen wählen Sie den Zielkalender, und „In anderen Kalender verschieben“ in den Termindetails überträgt einen Termin samt Serie in einen anderen beschreibbaren Kalender. Pro Termin sind bis zu fünf Erinnerungen möglich (Voreinstellungen oder eigene Zeit). Teilnehmer tragen Sie als E-Mail-Adressen ein (eine je Zeile, optional „Name <adresse>“); sie werden nur im Kalendereintrag vermerkt, es werden keine Einladungen versendet. Der Dialog warnt bei Überschneidungen mit anderen Terminen, und „Duplizieren“ legt eine Kopie an.",
      "Jeder Kalender hat eine Farbe, die beim Auswählen eines gefundenen Kalenders vom Server übernommen wird und in den Kalender-Einstellungen geändert werden kann. Die Kalenderansicht bietet „Drucken / PDF“ (über die Druckfunktion des Browsers) und „ICS-Export“ für den angezeigten Zeitraum.",
      "Vorgangsverknüpfungen werden lokal je WEG gespeichert und ändern bestehende externe Termine nicht. Persönliche Kalender bleiben auf berechtigte Benutzer beschränkt.",
    ] },
  { title: "Abfallkalender", keywords: "müll ics abholung",
    paragraphs: ["Unter „Einstellungen → Abfallkalender“ hinterlegt die Administration die öffentliche HTTPS-ICS-Adresse. Dort lassen sich Anzeige, Termine je Abfallart und der Zeitraum für anstehende Abholungen konfigurieren. Abfallarten ohne Abholung in diesem Zeitraum können ein- oder ausgeblendet werden. Für einzelne Kalenderbezeichnungen lassen sich Symbole und Farben festlegen.",
      "In der Adresse steht {year} für das jeweilige Kalenderjahr. Standardmäßig wird 184 Tage vor Jahresbeginn zusätzlich das Folgejahr berücksichtigt; der Vorlauf ist einstellbar. Eine feste Jahresadresse ohne Platzhalter muss nach dem Jahreswechsel angepasst werden. Bisherige zusätzliche Folgejahr-Adressen bleiben erhalten, bis sie entfernt oder die Hauptadresse geändert wird. Ist der Folgejahr-Kalender noch nicht verfügbar, bleiben die aktuellen Termine sichtbar."] },
  { title: "Zählerstände", keywords: "zähler wechsel verbrauch ablesung bild",
    paragraphs: [
      "Die Administration konfiguriert Gebäude, Zählerarten, Einheiten und Einbauorte in den WEG-Stammdaten. Unter „Zählerstände“ legen Berechtigte Zähler und Messfühler an und erfassen Messwerte mit Datum und Uhrzeit, gegebenenfalls mit Fotos. Bei Temperaturfühlern kann die Zählernummer leer bleiben; mehrere Messwerte am selben Tag sind zu unterschiedlichen Uhrzeiten möglich.",
      "Beim Zählerwechsel „Zähler ersetzen“ verwenden und Endstand des alten sowie Startstand des neuen Zählers zum selben Datum und zur selben Uhrzeit erfassen. Ein bereits zu diesem Zeitpunkt vorhandener Stand wird nur nach Bestätigung übernommen. Normale Messwerte lassen sich mit Bearbeiten korrigieren; für Wechselstände steht beim ersetzten Zähler „Zählerwechsel korrigieren“ bereit. Bilder bleiben erhalten. Die Übersicht berücksichtigt Wechselzähler.",
      "Zählerüberwachung: Unter „Zählerstände“ lassen sich Regeln je Zähler oder je Zählerart anlegen – mit Zeitraum (Tage) und Schwellwerten für Warnung und Kritisch. Zwischen den Ablesungen wird der Verbrauch zeitanteilig auf Tage verteilt, sodass auch bei jährlichen Ablesungen Zeiträume und Tagesdurchschnitte sinnvoll ausgewertet werden. Prüfarten: Verbrauch im Zeitraum, Verbrauch pro Tag, Anstieg gegenüber dem Vorzeitraum oder Vorjahr (%), Ablesung überfällig (Tage) und Unterschreitung. Eine Regel für einen einzelnen Zähler ersetzt die Vorgabe der Zählerart derselben Prüfart. Überschreitungen erscheinen oben auf dem Dashboard; mit „per E-Mail melden“ werden sie täglich in die Erinnerungs-E-Mail aufgenommen.",
      "Die Anzeige kennzeichnet unvollständige Zeiträume und zeitanteilige Schätzungen; das Dashboard zeigt Datenlücken zusammengefasst an. Die Auswertung reicht bis zur aktuellen Uhrzeit. Nach der letzten Ablesung wird nicht in die Zukunft hochgerechnet; bei fehlenden Vergleichsdaten steht „Keine Daten“. Temperatur-Grenzwerte prüfen die letzte Messung in °C auf Über- oder Unterschreitung. Eine separate Überfälligkeitsregel zeigt veraltete Messungen an.",
      "Bei rückläufigen Zählerständen erscheint eine Bestätigung; Temperaturen sind davon ausgenommen. Bei der Zeitumstellung muss für doppelt vorkommende Uhrzeiten die erste oder zweite Zeitvariante gewählt werden; nicht existierende Uhrzeiten werden abgelehnt. Zuvor gespeicherte mehrdeutige Zeiten gelten als zweite Uhrzeit (Winterzeit). Der Messwertverlauf zeigt Messwerte oder Verbrauchsdifferenzen; bei Temperaturen wird das Alter der letzten Messung angezeigt.",
      "Bei einem Zählerüberlauf an der neuen Ablesung oder am Wechselendstand den Zählumfang eingeben, z. B. 100000 für 00000–99999. Die Berechnung berücksichtigt genau einen Überlauf. Temperaturfühler werden nach einer je Fühler einstellbaren Frist als veraltet gekennzeichnet (Vorgabe 24 Stunden). Die Verlaufsgrafik bietet Datumsfilter und Zoom.",
    ] },
  { title: "Berichte und Vorlagen", keywords: "pdf excel docx export word",
    paragraphs: [
      "Unter „Berichte“ Berichtstyp und gegebenenfalls Bereiche, Spalten, Filter und Sortierung wählen. Berichte als PDF oder Excel exportieren; Berichtskonfigurationen können je WEG gespeichert werden.",
      "Eigene DOCX-Vorlagen importieren und mit den angezeigten Template-Variablen befüllen. Berichte berücksichtigen die Leserechte. Die vorlagenbasierte Einheitenübersicht ist auch im Arbeitsbereich „Eigentümer & Mieter“ erreichbar.",
    ] },
  { title: "Historie und Wiederherstellung", keywords: "archiv audit version gelöscht signatur",
    paragraphs: [
      "Über „Historie“ frühere und gelöschte Stände anzeigen. Administratoren können verfügbare Zustände wiederherstellen; dabei entsteht ein neuer Historieneintrag. Die Historienarchiv-Prüfung zeigt den Zustand der Signaturkette und externer Prüfpunkte.",
      "Historie ist kein revisionssicher zertifiziertes Archiv und ersetzt keine Sicherung. Bei ungültigen Nachweisen die Administration kontaktieren und vorhandene Daten und Prüfpunkte nicht ungeprüft entfernen.",
    ] },
  { title: "Einstellungen und Administration", keywords: "benutzer rollen rechte gruppen logo kategorien",
    paragraphs: [
      "Unter „Einstellungen“ stehen persönliche und freigegebene WEG-Einstellungen wie Kalender, Kontakte, Navigation und Import bereit. Administratoren verwalten unter „Benutzer & Rollen“ Konten und WEG-Zugriff sowie unter „Admin-Einstellungen“ WEGs, Stammdaten, Rollenrechte, Kategorien und Logo.",
      "Benutzergruppen dienen der Organisation und dem Erinnerungsversand; sie gewähren keine zusätzlichen Rechte. Die Administration kann Passwortregeln, OTP-Pflicht und das Anmeldeprotokoll verwalten.",
    ] },
  { title: "E-Mail-Erinnerungen", keywords: "smtp graph benachrichtigung mail",
    paragraphs: ["Die Administration richtet unter „Admin-Einstellungen → E-Mail & Erinnerungen“ den Anbieter ein und legt Empfänger sowie Vorlauf je WEG fest. Erinnerungen betreffen offene Vorgänge, Wartungen, Gewährleistungen und Projektfristen. Der Versandstatus ist sichtbar; fehlgeschlagene Versuche werden nicht am selben Tag automatisch wiederholt."] },
  { title: "WEG-Datenaustausch und Sicherung", keywords: "backup import export zip",
    paragraphs: [
      "Administratoren können unter „Admin-Einstellungen → Datenexport & Import“ eine WEG als ZIP exportieren und als neue WEG importieren. Das Archiv enthält vertrauliche Daten und muss geschützt aufbewahrt und übertragen werden.",
      "Die Messzeit-Zeitzone wird im Export vermerkt; sie muss zur Zielinstallation passen. Bei älteren Archiven mit Messwerten ohne Zeitzonenangabe ist die ursprüngliche Zeitzone ausdrücklich zu bestätigen.",
      "Ein WEG-Export ersetzt kein vollständiges Backup: Benutzerkonten, Zugangsdaten und OneDrive-Originale sind nicht enthalten. Datenbank, Uploads, Schlüssel und Archivprüfpunkte müssen zusätzlich nach dem Betriebskonzept gesichert werden.",
    ] },
  { title: "Fehlerbehebung", keywords: "fehler 400 401 403 404 409 413 429 500 502 503 504 netzwerk",
    paragraphs: [
      "Bei fehlenden Daten zuerst WEG, Filter und Berechtigungen prüfen. Bei Anmeldeproblemen erneut anmelden und gegebenenfalls Administration oder Mailkonfiguration prüfen. Bei Synchronisation, Kalender oder OneDrive die Verbindung und Berechtigungen des externen Dienstes prüfen.",
      "HTTP 413 weist auf eine Größenbegrenzung hin; Uploadgrenze und Reverse Proxy prüfen lassen. HTTP 401/403 betrifft Anmeldung oder Berechtigung, 502/503/504 die Erreichbarkeit von Backend oder Proxy. NET-001 bezeichnet eine fehlende Serverantwort.",
      "Für eine Supportanfrage Fehlermeldung, Zeitpunkt, Beiratio-Version, betroffenen Bereich und Schritte zur Reproduktion nennen. Keine Passwörter, Codes, Tokens, vertraulichen Dokumente oder unnötigen personenbezogenen Daten versenden.",
    ] },
];

function normalize(value: string) {
  return value.toLocaleLowerCase("de").replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss");
}

export function SupportHelp() {
  const [query, setQuery] = useState("");
  const matches = useMemo(() => {
    const words = normalize(query).trim().split(/\s+/).filter(Boolean);
    return topics.filter(topic => {
      const text = normalize([topic.title, topic.keywords ?? "", ...topic.paragraphs].join(" "));
      return words.every(word => text.includes(word));
    });
  }, [query]);
  return <section className="support-help">
    <div className="page-heading"><div><h1>Support &amp; Hilfe</h1><p>Bedienung, Einrichtung und Fehlerbehebung für Beiratio</p></div></div>
    <div className="panel settings-panel">
      <p>Die Hinweise beschreiben den Funktionsumfang; verfügbare Aktionen hängen von Rolle, WEG und Einrichtung ab.</p>
      <label className="form-label">Hilfe durchsuchen<input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Thema oder Stichwort eingeben" /></label>
      <p role="status">{matches.length} {matches.length === 1 ? "Thema" : "Themen"} gefunden.</p>
      <div className="help-topics">
        {matches.map(topic => <details key={topic.title} open={query.trim() ? true : undefined}>
          <summary>{topic.title}</summary>
          {topic.paragraphs.map(paragraph => <p key={paragraph}>{paragraph}</p>)}
          {topic.images?.map(image => <figure className="help-figure" key={image.src}><img src={image.src} alt={image.alt} loading="lazy" /><figcaption>{image.caption}</figcaption></figure>)}
        </details>)}
        {!matches.length && <p>Keine passenden Themen. Versuchen Sie einen anderen Suchbegriff.</p>}
      </div>
      <div className="help-contact"><h2>Support kontaktieren</h2><p>Schreiben Sie an <a href="mailto:support@beiratio.de">support@beiratio.de</a>. Bitte keine Passwörter, Codes, Tokens oder vertraulichen Dateien senden.</p></div>
    </div>
  </section>;
}
