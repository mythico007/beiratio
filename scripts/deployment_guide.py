"""Generate the deployment manual as a formatted Word document."""

from __future__ import annotations

import io
from datetime import date


def create_guide(version: str) -> bytes:
    try:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.shared import Cm, Pt, RGBColor
    except ImportError as error:
        raise ImportError("Word-Bibliothek fehlt. Zuerst: python -m pip install -r scripts/requirements.txt") from error

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.top_margin, section.bottom_margin = Cm(1.8), Cm(1.8)
    section.left_margin, section.right_margin = Cm(2), Cm(2)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(10)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.08
    for name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
        doc.styles[name].font.name = "Calibri"
        doc.styles[name].font.color.rgb = RGBColor.from_string("14877F")
    doc.styles["Heading 1"].font.size = Pt(19)
    doc.styles["Heading 2"].font.size = Pt(13)
    header = section.header.paragraphs[0]
    header.text = f"beiratio  |  Deployment für Linux / Docker Compose oder Podman  |  {version}"
    header.style = doc.styles["Caption"]
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run("Beiratio · Seite ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    doc.core_properties.title = "Beiratio – Deploymentanleitung"
    doc.core_properties.subject = "Quellcodepaket für Linux mit Docker Compose oder Podman"
    doc.core_properties.author = "Beiratio"
    doc.core_properties.version = version

    def p(text: str):
        doc.add_paragraph(text)

    def heading(text: str, level: int = 2):
        doc.add_heading(text, level)

    def page(title: str):
        doc.add_page_break()
        heading(title, 1)

    def code(text: str):
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.space_before = Pt(3)
        paragraph.paragraph_format.space_after = Pt(8)
        for index, line in enumerate(text.strip("\n").splitlines()):
            run = paragraph.add_run(("\n" if index else "") + line)
            run.font.name, run.font.size = "Consolas", Pt(8)
        shading = OxmlElement("w:shd")
        shading.set(qn("w:fill"), "F1F5F5")
        paragraph._p.get_or_add_pPr().append(shading)

    def table(headers: tuple[str, ...], rows: list[tuple[str, ...]]):
        result = doc.add_table(rows=1, cols=len(headers))
        result.style = "Light Shading Accent 1"
        for cell, text in zip(result.rows[0].cells, headers):
            cell.text = text
        for row in rows:
            for cell, text in zip(result.add_row().cells, row):
                cell.text = text
        for row in result.rows:
            cant_split = OxmlElement("w:cantSplit")
            row._tr.get_or_add_trPr().append(cant_split)
        doc.add_paragraph()

    doc.add_paragraph("BEIRATIO", "Subtitle")
    doc.add_heading("Deploymentanleitung", 0)
    p("Linux-Server · Docker Compose oder Podman · Quellcodepaket")
    version_label = "Entwicklungsstand (nicht als Release paketiert)" if version == "Entwicklungsstand" else f"Release: {version}"
    p(f"{version_label}    |    Stand: {date.today().strftime('%d.%m.%Y')}")
    heading("Zweck")
    p("Diese Anleitung beschreibt Paketbau, Erstinstallation, HTTPS-Anbindung, Betrieb, Updates sowie Sicherung und Wiederherstellung. Die Container-Images werden auf dem Zielserver gebaut; Internetzugang ist erforderlich. Docker Compose und Podman mit Compose-Provider werden unterstützt.")
    table(("Im Paket enthalten", "Nicht enthalten"), [
        ("FastAPI-Backend und React-Frontend", "Lokale SQLite-Datenbank und Uploads"),
        ("Dockerfiles, Compose und nginx-Konfiguration", "Passwörter, produktive .env und Zertifikate"),
        ("Konfigurationsvorlage und Word-Anleitung", "Container-Images und installierte Abhängigkeiten"),
        ("Dateimanifest und SHA-256-Prüfsummen", "Automatische Übernahme vorhandener Anwendungsdaten"),
    ])
    heading("Wichtige Betriebsregeln")
    p("Produktiv nur hinter HTTPS betreiben. Vor jedem Update PostgreSQL, sämtliche Uploads/Dateiversionen, .env einschließlich beider Schlüssel und externe Archivprüfpunkte zusammen sichern. Niemals „compose down -v“ ausführen: Dabei werden die produktiven Volumes gelöscht.")
    p("Eine bestehende lokale SQLite-Installation wird NICHT automatisch nach PostgreSQL migriert. Ein leeres Zielsystem wird mit Administratorkonto, einer WEG und Beispieldatensätzen initialisiert.")
    heading("Inhalt")
    for title in (
        "1  Voraussetzungen und Paket erzeugen", "2  Paket auf dem Server vorbereiten",
        "3  Konfiguration und Geheimnisse", "4  Erststart und Funktionskontrolle",
        "5  HTTPS und Netzwerk", "6  Sicherung vor Updates", "7  Update und Rückkehr",
        "8  Wiederherstellung", "9  Betrieb, Fehlerbehebung und Freigabe",
    ):
        p(title)

    page("1  Voraussetzungen und Paket erzeugen")
    heading("Erstellungsrechner")
    p("Windows oder Linux mit Python ab 3.10. Eine Container-Engine und Node.js werden für das Quellcodepaket nicht benötigt. Die Word-Erzeugung verwendet python-docx; die einzige Skriptabhängigkeit steht in scripts/requirements.txt.")
    p("Im Projektordner unter Windows PowerShell ausführen:")
    code(r"""python -m pip install -r scripts\requirements.txt
python scripts\build_deploy_package.py --version """ + version)
    p("Optionaler Ausgabeordner: --output C:\\Deploy\\Beiratio. Ohne Angabe wird release im Projekt verwendet. Ohne --version wird eine UTC-Zeitkennung erzeugt. Bestehende Releases werden nicht überschrieben.")
    table(("Ergebnis", "Verwendung"), [
        (f"release/beiratio-deploy-{version}.zip", "Quellcodepaket für den Zielserver"),
        (f"release/beiratio-deploy-{version}.zip.sha256", "Transport-Prüfsumme des ZIPs"),
        ("doc/Beiratio_Deploymentanleitung.docx", "Diese Anleitung; auch im ZIP enthalten"),
        ("SHA256SUMS und release-manifest.json im ZIP", "Dateiprüfung und Releaseinventar"),
    ])
    p("Der Generator verpackt nur ausdrücklich freigegebene Dateien. .env, Datenbanken, Uploads, node_modules, dist, Cache, Tests und ältere Word-Unterlagen werden nicht aufgenommen. Unbekannte Dateitypen in den Anwendungsquellen und symbolische Links führen zu einem Fehler statt zu unbemerkten Auslassungen.")
    heading("Linux-Zielserver")
    p("Empfehlung: dedizierte Linux-VM, beispielsweise unter Proxmox; 2 CPU-Kerne, 4 GB RAM und 30 GB Speicher zuzüglich Dokumenten und Backups als Startwert für eine kleine Installation, nicht als garantierte Kapazitätsgrenze. PDF-Erstellung und parallele Nutzung können mehr Ressourcen benötigen. Entweder Docker Engine mit Compose-v2-Plugin oder Podman mit einem Compose-Provider (z. B. podman-compose) installieren. Podman Compose ist ein Wrapper und benötigt einen installierten externen Provider.")
    p("Installationsreferenzen: https://docs.docker.com/engine/install/, https://docs.docker.com/compose/install/linux/ und https://podman.io/docs/installation. Den Compose-Provider passend zur Linux-Distribution installieren. Zusätzlich werden Python 3, unzip, curl und ein administrativer SSH-Zugang benötigt.")
    code("""docker version
docker compose version
# oder:
podman version
podman compose version
python3 --version
unzip -v | head -n 1""")
    p("Die unten verwendeten Befehle müssen mit derselben Engine und demselben Benutzer wie bei der Erstinstallation laufen. Bei Proxy- oder Firewallbetrieb ausgehenden Zugriff auf Docker Hub, npm und PyPI freigeben; für den Abfallkalender zusätzlich den jeweiligen HTTPS-Anbieter.")
    heading("Hosting-Anbieter und Webspace")
    p("Klassischer Webspace mit PHP, MySQL und FTP reicht für die vollständige Beiratio-Anwendung nicht aus. Geeignet sind Linux-VPS, Cloud-Server oder Managed-Container-Hosting. Nur die statische Infoseite doc/Beiratio.html kann auf gewöhnlichem Webspace liegen.")
    table(("Voraussetzung", "Anforderung an den Anbieter"), [
        ("Containerbetrieb (empfohlen)", "Docker Compose v2 oder Podman mit Compose-Provider; Laufzeitabhängigkeiten sind in den mitgelieferten Images enthalten."),
        ("Alternativ ohne Container", "Python 3.12 mit FastAPI/Uvicorn als dauerhaftem Dienst; Node.js 22 und Playwright/Chromium samt Linux-Systembibliotheken und Schriftarten für PDF-Berichte."),
        ("Datenbank", "PostgreSQL; Compose verwendet PostgreSQL 17. Datenbank und API nicht direkt öffentlich veröffentlichen."),
        ("Persistenter Speicher", "PostgreSQL-Daten, Uploads/Dateiversionen und separate, zusätzlich unabhängig geschützte Historienprüfpunkte."),
        ("Webzugang", "Domain/Subdomain, gültiges TLS-Zertifikat und HTTPS-Reverse-Proxy; Oberfläche und API unter derselben Adresse."),
        ("Proxy-Limits", "Bis 251 MiB Anfragegröße für große Uploads/Importe und bis 300 Sekunden für WEG-Datentransfer."),
        ("Ausgehende Verbindungen", "HTTPS zu Microsoft und angebundenen Diensten/Downloadzielen, ggf. SMTP mit TLS; beim Build Container-Registries, npm, PyPI und Chromium-Downloads."),
        ("Administration und Sicherung", "SSH oder gleichwertiger Deployment-Zugriff, Neustarts, Logs, sichere Umgebungsvariablen sowie konsistente Backups und geprüfte Wiederherstellung."),
    ])
    p("Anfrage an den Anbieter: Ich möchte eine containerisierte Anwendung mit React/nginx, Python/FastAPI, PostgreSQL und serverseitigem Playwright/Chromium betreiben. Benötigt werden persistente Volumes, HTTPS-Reverse-Proxy, ausgehender Internetzugriff und Backups. Unterstützt Ihr Tarif Docker Compose oder eine gleichwertige Managed-Container-Umgebung einschließlich der genannten Limits?")

    page("2  Paket auf dem Server vorbereiten")
    heading("Übertragen und prüfen")
    p("ZIP und zugehörige .sha256-Datei per SFTP/SCP gemeinsam nach /tmp auf den Zielserver kopieren. Die Beispiele verwenden diese Releasekennung:")
    code(f"""VERSION='{version}'
cd /tmp
sha256sum -c "beiratio-deploy-$VERSION.zip.sha256"
sudo mkdir -p /opt/beiratio/releases /opt/beiratio/shared
sudo unzip -q "beiratio-deploy-$VERSION.zip" \\
  -d /opt/beiratio/releases
cd "/opt/beiratio/releases/beiratio-deploy-$VERSION"
sha256sum -c SHA256SUMS""")
    p("Alle Prüfungen müssen OK melden. SHA-256 erkennt Übertragungsfehler, ist aber keine digitale Signatur; das Paket nur aus einem vertrauenswürdigen Übertragungsweg beziehen. Einen vorhandenen Releaseordner nicht mit unzip überschreiben.")
    p("In jeder neuen Bash-Sitzung im aktuellen Releaseordner die Engine wählen. Bei Podman muss podman-compose installiert sein und `podman compose version` erfolgreich sein:")
    code("""ENGINE=podman # alternativ: docker
"$ENGINE" compose version""")
    heading("Verzeichnis- und Datenkonzept")
    table(("Ort / Dienst", "Inhalt"), [
        ("/opt/beiratio/releases/beiratio-deploy-VERSION", "Unveränderter Stand eines Releases"),
        ("/opt/beiratio/shared/.env", "Persistente Konfiguration und Geheimnisse"),
        ("/opt/beiratio/backups/ZEITPUNKT", "PostgreSQL-Dump, Uploadarchiv, .env und Releasekennung"),
        ("Compose-Projektname beiratio", "Stabiler Namensraum; nicht bei Updates ändern"),
        ("beiratio_postgres_data", "Persistente PostgreSQL-Daten (benanntes Volume)"),
        ("beiratio_uploads_data", "Persistente Dokumentdateien (benanntes Volume)"),
        ("web → api → db", "nginx-Frontend, FastAPI und PostgreSQL im Compose-Netz"),
    ])
    p("Nur web veröffentlicht standardmäßig Port 8080 auf 127.0.0.1. API und Datenbank sind nicht direkt am Host veröffentlicht. Die Dateien im ZIP sind Quellcode; der Build erfolgt erst mit dem Compose-Provider der gewählten Engine.")
    p("Die API läuft ohne Root-Rechte. Der Image-Build bereitet den Uploadordner für diesen Benutzer vor. Verwenden Sie für eine Erstinstallation neue benannte Volumes; fremde oder bereits vorhandene Volumes müssen passende Eigentümer und Zugriffsrechte haben.")

    page("3  Konfiguration und Geheimnisse")
    heading("Vorlage einmalig übernehmen")
    p("Im entpackten Releaseordner ausführen. Wenn die gemeinsame .env schon vorhanden ist, überspringen Sie das Kopieren und verwenden diese weiter.")
    code("""if sudo test -e /opt/beiratio/shared/.env; then
  echo 'Vorhandene Konfiguration bleibt erhalten.'
else
  sudo cp .env.example /opt/beiratio/shared/.env
fi
sudo chmod 600 /opt/beiratio/shared/.env
sudo nano /opt/beiratio/shared/.env""")
    p("Vier verschiedene Zufallswerte erzeugen und sicher im Passwortmanager ablegen. Je einen für Datenbankpasswort, SECRET_KEY, AUDIT_SIGNING_KEY und initiales Administratorpasswort verwenden:")
    code("""python3 -c "import secrets; print(secrets.token_hex(32))"
python3 -c "import secrets; print(secrets.token_hex(32))"
python3 -c "import secrets; print(secrets.token_hex(32))"
python3 -c "import secrets; print(secrets.token_hex(24))" """)
    table(("Variable", "Einstellung"), [
        ("COMPOSE_PROJECT_NAME", "beiratio; nach Erstinstallation nicht ändern"),
        ("APP_ENV", "production"),
        ("POSTGRES_DB / POSTGRES_USER", "beiratio / beiratio; bestehende Installation unverändert lassen"),
        ("POSTGRES_PASSWORD", "Eigener Zufallswert in Hex; keine Platzhalter verwenden"),
        ("SECRET_KEY", "Eigener Zufallswert mit mindestens 32 Zufallsbytes; dauerhaft sichern"),
        ("BOOTSTRAP_ADMIN_EMAIL", "Echte Administrator-E-Mail statt admin@example.com"),
        ("BOOTSTRAP_ADMIN_PASSWORD", "Eigener Zufallswert; mindestens 12 Zeichen"),
        ("WEB_BIND / WEB_PORT", "127.0.0.1 / 8080 bei Reverse Proxy auf demselben Host"),
        ("CORS_ORIGINS", "Öffentliche URL, z. B. https://beiratio.example.de, ohne abschließenden Slash"),
        ("PUBLIC_URL", "Dieselbe öffentliche HTTPS-Adresse für Passwort-Einmallinks"),
        ("AUDIT_SIGNING_KEY", "Unabhängiger Zufallswert, mindestens 32 Zeichen; nicht nachträglich wechseln"),
        ("AUDIT_CHECKPOINT_HOST_DIR", "Vorab angelegtes Hostverzeichnis, z. B. /opt/beiratio/audit-checkpoints"),
        ("MAIL_PROVIDER / MAIL_FROM", "smtp oder graph; echte Absenderadresse bzw. M365-Postfach"),
        ("SMTP_HOST / PORT / TLS / USER / PASSWORD", "TLS-Provider; SMTP_TLS=starttls (Port 587) oder ssl (meist 465)"),
        ("GRAPH_TENANT_ID / CLIENT_ID / CLIENT_SECRET", "Tenant-UUID und Entra-App-Zugang für Microsoft Graph; alternativ zu SMTP"),
    ])
    p("Hex-Werte vermeiden Sonderzeichenprobleme bei .env und der PostgreSQL-Verbindungs-URL. .env niemals ins Quellcodepaket aufnehmen, per E-Mail versenden oder in Logs ausgeben.")
    heading("Getrennte Archivnachweise vorbereiten")
    p("Compose bindet AUDIT_CHECKPOINT_HOST_DIR separat nach /data/audit-checkpoints. Der Ordner muss bereits existieren und für den Containerbenutzer UID/GID 1000 schreibbar sein. Für den Vorlagenpfad:")
    code("""sudo install -d -m 700 -o 1000 -g 1000 /opt/beiratio/audit-checkpoints""")
    p("Das allein ist noch kein unabhängiger Manipulationsschutz. Nachweise zusätzlich auf administrativ getrenntem, versioniertem Speicher schützen/replizieren. Die Anwendung nutzt HMAC-SHA256 und exklusive Prüfpunktdateien, aber keinen WORM-Speicher und keine rechtlich zertifizierte Revisionssicherheit. Wer Datenbank, Schlüssel und alle Nachweise kontrolliert, kann Beweise verändern. Ohne unabhängigen Schutz keinen vollständigen Manipulationsschutz behaupten.")
    p("SECRET_KEY verschlüsselt außerdem TOTP-Geheimnisse. Beide Schlüssel dauerhaft sichern und nicht bei Updates neu erzeugen. Für direkten API-Betrieb ohne Compose lautet die Verzeichnisvariable AUDIT_CHECKPOINT_DIR.")
    heading("Mailprovider und sichere Passwortlinks")
    p("SMTP verlangt authentifiziertes TLS. Microsoft Graph benötigt eine Entra-App mit Mail.Send-Anwendungsberechtigung, Administratorzustimmung und einem zulässigen Absenderpostfach; Postfachzugriff möglichst einschränken. Geheimnisse ausschließlich in .env setzen. Ausgehendes HTTPS zu login.microsoftonline.com/graph.microsoft.com bzw. den SMTP-TLS-Port erlauben. PUBLIC_URL auf die reale öffentliche HTTPS-Adresse setzen. Ohne Provider bleiben Erinnerungen und Passwort-zurücksetzen-Mails unbenutzbar; Versandtest erst nach Einrichtung durchführen.")
    heading("Konfiguration an den Release binden")
    code("""sudo ln -s /opt/beiratio/shared/.env .env
"$ENGINE" compose config >/dev/null""")
    p("Bei einer Fehlermeldung nicht starten. Die Konfigurationsausgabe wird verworfen, damit Compose keine Geheimnisse im Terminal ausgibt. Das Bootstrap-Passwort wirkt nur beim erstmaligen Anlegen der Datenbank, nicht als Zurücksetzen eines bestehenden Benutzerpassworts.")

    page("4  Erststart und Funktionskontrolle")
    heading("Externe Datenvolumes bei Neuinstallation anlegen")
    p("docker-compose.yml verwendet PostgreSQL- und Upload-Volumes als extern. Vorhandene Volumes werden ohne Compose-Eigentümerwarnung eingebunden und nicht von Compose angelegt oder entfernt. Nur bei einer Neuinstallation die folgenden Befehle ausführen; PROJECT muss dem COMPOSE_PROJECT_NAME in .env entsprechen. Bei einem Update fehlende Volumes nicht neu anlegen, sondern Engine, Projektnamen und bisherigen Datenbestand prüfen.")
    code('''PROJECT=beiratio
"$ENGINE" volume create "${PROJECT}_postgres_data"
"$ENGINE" volume create "${PROJECT}_uploads_data"''')
    heading("Images bauen und Dienste starten")
    code('''"$ENGINE" compose build --pull
"$ENGINE" compose up -d
for attempt in $(seq 1 48); do
  if curl --fail --silent http://127.0.0.1:8080/api/health >/dev/null; then break; fi
  sleep 5
done
curl --fail http://127.0.0.1:8080/api/health
"$ENGINE" compose ps''')
    p("Der erste Build kann mehrere Minuten dauern. Die Healthcheck-Schleife wartet bis zu vier Minuten auf die API; web startet nach erfolgreicher API-Bereitschaft. Bei Problemen die nachfolgend genannten Logs prüfen. Auf dem Server nicht den Vite-Entwicklungsserver oder uvicorn --reload starten.")
    heading("Zugriff vor der HTTPS-Freigabe")
    p("Für einen geschützten Ersttest einen SSH-Tunnel vom Arbeitsplatz zum Linux-Server öffnen. Hostname und SSH-Benutzer ersetzen:")
    code("ssh -L 8080:127.0.0.1:8080 benutzer@server")
    p("Im Browser http://127.0.0.1:8080 aufrufen. Anmelden mit BOOTSTRAP_ADMIN_EMAIL und dem selbst gesetzten BOOTSTRAP_ADMIN_PASSWORD. Anschließend den verpflichtenden TOTP-Authenticator einrichten: QR-Code mit einer Authenticator-App scannen oder den Schlüssel manuell übernehmen und sechsstelligen Code bestätigen. Der QR-Code wird lokal im Browser erzeugt, ohne Geheimnisse an einen externen QR-Dienst zu übertragen; ein App-Link bleibt zusätzlich verfügbar. Zehn einmalige Wiederherstellungscodes werden nur einmal gezeigt; getrennt und sicher speichern. Ohne App und Codes gibt es keinen Selbstbedienungszugang und keinen administrativen MFA-Reset. Die lokale Demo-Anmeldung ist keine Produktionsanmeldung.")
    heading("Nach dem ersten Login")
    p("Initiale Beispiel-WEG und Beispieldaten prüfen. Unter Admin-Einstellungen die echten WEG-Stammdaten und Verwaltungskontakte pflegen, gegebenenfalls weitere WEGs anlegen, Benutzer und WEG-Zugriff zuweisen sowie Rollenrechte prüfen. Löschrechte sind standardmäßig nur für Administratoren aktiviert.")
    p("Bei Bedarf unter Einstellungen → Abfallkalender die öffentliche HTTPS-ICS-Adresse setzen; {year} steht für das jeweilige Kalenderjahr. Nur Administratoren dürfen die Adresse ändern. Der Anbieter benötigt keine Benutzer- oder WEG-Daten; interne Adressen sind nicht zugelassen. Dort können Administratoren und Beiräte je WEG Überschrift, Begleittext, ein bis zehn Termine pro Abfallart (Standard: zwei), Darstellung als Text, Symbol & Text oder nur Symbol und die Anzeige des Abholorts einstellen. Die Bezeichnung im ICS bestimmt die Abfallart.")
    heading("OneDrive-Dokumente einbinden")
    p("Versammlungsbericht: Unter Berichte → Versammlungsplanung – Besprechung mit der Verwaltung den gewünschten Versammlungstermin auswählen. PDF ausdrucken oder Excel herunterladen. Der Bericht enthält alle Planungspunkte dieses Termins unabhängig vom Status mit vollständiger Beschreibung, Versammlungsdatum, Status, Ergebnis / Notizen und Erstellungsdatum. Ohne Termin zugeordnete Vorschläge sind separat als Punkte ohne Versammlungsdatum auswählbar. WEG-Trennung und Leserechte bleiben wirksam; die Auswahl kann als Berichtsvorlage gespeichert werden.")
    p("Microsoft 365 Family / persönliche Konten: Jedes Family-Mitglied besitzt ein eigenes OneDrive. Ein Administrator verbindet ein zentrales Konto für berechtigte Beiratio-Benutzer. Eine eigene Entra-App registrieren, deren unterstützte Kontotypen persönliche Microsoft-Konten einschließen. Delegierte Graph-Berechtigung Files.Read einrichten; Beiratio fordert Files.Read und offline_access an. Für die Gerätecode-Anmeldung unter Authentication → Advanced settings → Allow public client flows auf Yes stellen; eine Rücksprungadresse ist dafür nicht nötig. Für das alternative Anmeldefenster unter Authentication → Add a platform → Single-page application (SPA) zusätzlich die vollständige HTTPS-Adresse https://<dein-host>/onedrive-auth-callback.html registrieren, lokal http://localhost:<port>/onedrive-auth-callback.html. Weder Client-Secret noch Schreibberechtigungen sind erforderlich.")
    p("Unter Admin-Einstellungen → OneDrive & Dokumentcache den Kontotyp Microsoft 365 Family / persönliches Konto wählen, Client-ID eintragen, aktivieren und speichern. Bei Zugriff über die Netzwerkadresse Mit Gerätecode verbinden wählen, den angezeigten Code auf https://microsoft.com/devicelogin eingeben und die selbst gestartete Anmeldung mit dem gewünschten Konto bestätigen, gegebenenfalls mit Microsoft Authenticator. Beiratio bis zur Erfolgsmeldung geöffnet lassen. Alternativ Mit Microsoft verbinden für das Popup mit passender Rücksprungadresse verwenden; dazu Pop-ups erlauben. Passwort und Authenticator-Code nur bei Microsoft eingeben. Unter Dokumente den OneDrive-Dateipfad relativ zum Hauptordner eintragen, z. B. WEG/Protokoll.pdf; persönliche Konten verwenden keine Freigabelinks. Die Gerätecode-Anmeldung ersetzt nicht HTTPS für den sicheren Zugriff auf Beiratio.")
    p("Persönliche Zugriffs- und Refresh-Tokens werden verschlüsselt gespeichert und automatisch erneuert. Bei widerrufener Zustimmung erneut verbinden. Anmeldung entfernen, Deaktivierung oder Wechsel der Client-ID bzw. des Kontotyps entfernen die lokale Anmeldung, nicht die Microsoft-Einwilligung. Dokumentverweise und bestehende Cachekopien bleiben erhalten; bei Bedarf den gesamten Dateicache leeren und die Einwilligung im Microsoft-Konto entziehen. Beim Kontowechsel können bisherige Quellen unerreichbar werden. SECRET_KEY dauerhaft sichern. Beide Zugangsarten benötigen ausgehendes HTTPS; für Dateiinhalte zusätzlich die von Microsoft gelieferten Downloadziele erlauben.")
    p("Die Anbindung nutzt Microsoft Graph mit App-only-Zugriff. Vor der Konfiguration eine App-Registrierung im Microsoft Entra Admin Center im gewünschten Mandanten anlegen. Tenant-ID und Anwendungs-ID (Client-ID) notieren. Unter API permissions Microsoft Graph → Application permissions → Files.Read.All hinzufügen und den Administratorzustimmungs-Button für den Mandanten betätigen. Unter Certificates & secrets ein Client-Secret erzeugen und dessen Wert sicher kopieren; er wird von Microsoft später nicht erneut angezeigt. Ablaufdatum und Erneuerung des Secrets verwalten. Keine Schreibberechtigungen wie Files.ReadWrite.All vergeben. Files.Read.All ist eine weitreichende mandantenweite Berechtigung und muss vorab mit der Microsoft-Administration und den Organisationsvorgaben abgestimmt werden.")
    p("Im Beiratio-Browser als Administrator Admin-Einstellungen → OneDrive & Dokumentcache öffnen, Tenant-ID, Client-ID und Client-Secret einsetzen, OneDrive-Anbindung aktivieren und speichern. Das Secret wird serverseitig verschlüsselt gespeichert und nie in der Oberfläche wieder ausgegeben. Wird ein bestehendes Secret nicht geändert, das Secret-Feld beim Speichern leer lassen. SECRET_KEY daher dauerhaft erhalten. Der API-Server benötigt ausgehendes HTTPS auf Port 443 zu login.microsoftonline.com und graph.microsoft.com; eingehende Microsoft-Verbindungen sind nicht erforderlich. Diese UI-Einstellungen sind unabhängig vom GRAPH_CLIENT_SECRET in .env, der optional für E-Mail-Versand verwendet wird.")
    p("Anschließend unter Dokumente ein neues Dokument anlegen und einen HTTPS-Freigabelink aus OneDrive oder SharePoint in OneDrive-Freigabelink eintragen. Kategorie und optionale Angaben ergänzen und speichern. Eine lokale Datei kann alternativ wie bisher hochgeladen werden; lokaler Upload und Freigabelink sind nicht gleichzeitig möglich. Der Link muss auf eine unterstützte Datei (PDF, DOCX, XLSX, JPG/JPEG, PNG) zeigen und der Entra-App zugänglich sein. Die maximale Größe für neue Dateien und Verweise ist unter Admin-Einstellungen → Dokument-Upload global von 1 bis 250 MiB einstellbar (Standard 50 MiB). Vorhandene Dateistände bleiben bei Absenkung nutzbar. Die OneDrive-Dokumente erscheinen mit Cloudsymbol. Die Einstellung implementiert ausschließlich Graph-Lesezugriffe; beim Löschen des Bestandsdatensatzes wird die Originaldatei nicht auf OneDrive gelöscht.")
    p("Dateien werden zunächst nicht heruntergeladen. Erst Vorschau oder Download lädt den Inhalt und speichert ihn im Upload-Volume als Cache. Standardmäßig werden Cachedateien nach 30 Tagen entfernt; unter OneDrive & Dokumentcache kann ein Zeitraum von 1 bis 3650 Tagen eingestellt werden. Eine automatische Bereinigung läuft stündlich, beim nächsten Anzeigen/Download wird eine abgelaufene Datei neu von OneDrive geladen. In der Cacheverwaltung sind Anzahl, Größe und abgelaufene Einträge sichtbar; der Administrator kann abgelaufene Dateien oder den gesamten Cache manuell leeren. Löschen im Bestand entfernt eine vorhandene Cachekopie, nicht die OneDrive-Quelle. Das WEG-Exportarchiv enthält nur die OneDrive-Verknüpfungsdaten, nicht die Quelldatei; OneDrive-Originale separat sichern und aufbewahren. Bei Importen müssen die Verknüpfungen im Ziel weiterhin erreichbar sein.")
    p("Ereignisberichte formatieren Datumswerte als TT.MM.JJJJ. Beim lokalen Dokumentupload überschreibt jede neue Dateiauswahl den Wert im Feld Dateiname mit dem ausgewählten Dateinamen.")
    p("Login und Hauptnavigation zeigen die Version von Beiratio an. In der Hauptnavigation bleibt WEG-BOARD als Untertitel erhalten; darunter steht die Version in einer eigenen Zeile. Im Deploymentpaket entspricht sie der beim Paketbau angegebenen Releaseversion; im lokalen Entwicklungsbetrieb der Version in frontend/package.json.")
    p("Apple-Geräte verwenden die mitgelieferte Grafik frontend/public/apple-touch-icon.png beim Hinzufügen der Anwendung zum Home-Bildschirm. Der HTML-Kopf verknüpft sie als apple-touch-icon unter /apple-touch-icon.png. Andere Browser verwenden weiterhin das SVG-Favicon. Beide Dateien sind in neuen Deploymentpaketen enthalten; ein fehlendes Apple-Symbol verhindert den Paketbau. Falls ein bereits angelegtes Home-Bildschirm-Symbol veraltet bleibt, die Verknüpfung auf dem Gerät entfernen und neu hinzufügen.")
    heading("Persönliches Dashboard und Verantwortlichkeiten")
    p("Unter Dashboard anpassen lassen sich Kennzahlen und Inhaltsbereiche ein-/ausblenden und innerhalb ihrer Gruppe per Ziehgriff oder Pfeilschaltflächen umordnen. Anordnung speichern speichert serverseitig persönlich je Benutzer und WEG, auch für Leser. Abbrechen verwirft den Entwurf; Standard wiederherstellen muss anschließend gespeichert werden. Die Darstellung bleibt nach Neuanmeldung und auf anderen Geräten erhalten, Rollenrechte ändern sich dadurch nicht. Persönliche Layouts werden mit der Datenbank gesichert, aber nicht im WEG-Austauscharchiv übertragen.")
    p("Bei Verantwortlich kann neben aktiven Benutzern auch Verwaltung gewählt werden, einschließlich Vorgängen, Projekten, Aufgaben, Meilensteinen und Gewährleistungen. Die E-Mail der Verwaltung aus den aktuellen WEG-Stammdaten wird gegebenenfalls angezeigt. Gespeichert wird der Name Verwaltung; daraus entstehen weder ein Benutzerkonto noch Zugriff oder automatische E-Mail-Empfängerzuordnungen.")
    p("Angebote haben ein optionales Angebotsdatum und eine Bindefrist (gültig bis einschließlich Datum), sichtbar in Formular und Übersicht. Eine Bindefrist vor dem Angebotsdatum wird abgewiesen. Beide Felder stehen auch in Historie, WEG-Austausch und PDF-/Excel-Berichten zur Verfügung. Bestehende Angebote erhalten beim Start leere Datumsfelder; ältere Historienstände bleiben wiederherstellbar. Prüfungen und Wartungen bieten zusätzlich Offen; bestehende Statuswerte und der Standard Geplant bleiben erhalten.")
    heading("Neue Fach- und Administrationsfunktionen")
    p("Zählerstände: Unter Admin-Einstellungen → WEG-Stammdaten Gebäude und zugehörige Einheiten, Zählerarten mit Ableseeinheiten und Einbauorte konfigurieren. Im Arbeitsbereich Zählerstände legen Berechtigte Zähler an und erfassen datierte Ablesungen mit optionalen Fotos. Zähler ersetzen erfasst alten Endstand und neuen Startstand zum selben Wechseltermin. Die Übersicht summiert Ablesedifferenzen über Wechselzähler; der Beginn des gewählten Zeitraums ist ausgeschlossen und das Ende eingeschlossen.")
    p("Support & Hilfe: Alle angemeldeten Benutzer öffnen den Bereich über die Seitenleiste. Die durchsuchbare Hilfe beschreibt die Bedienung und Fehlerbehebung für die Fachbereiche und Administration. Supportkontakt: support@beiratio.de. Bei Anfragen Version, Zeitpunkt und Fehlermeldung nennen; keine Passwörter, Authenticator-Codes, Tokens oder vertraulichen Dokumente senden.")
    p("Projekte können neben der durchführenden Firma einen projektspezifischen Ansprechpartner der Firma mit Telefonnummer speichern (beide Felder optional, 120/60 Zeichen). Die Felder werden bei bestehenden Datenbanken beim Start automatisch ergänzt (leer), erscheinen in Historie, WEG-Austausch und PDF-/Excel-Berichten und ersetzen nicht die Kontaktdaten im Firmenstamm. Nach dem Update ist keine manuelle Migration nötig; ein Rückwechsel auf älteren Code ignoriert die zusätzlichen Spalten, verliert aber diese Angaben.")
    p("Gewährleistungen führen Fristen, Status, Dienstleister und Dokumente je WEG. Der Berichtsgenerator erstellt frei zusammengestellte PDF-/Excel-Berichte mit Bereichen, Spalten und Filtern und speichert WEG-Vorlagen (maximal 5.000 Zeilen / 1.000.000 Textzeichen). Linux-PDF-Schrift DejaVu Sans ist im Image installiert; außerhalb Docker ggf. REPORT_FONT_PATH konfigurieren.")
    p("Unter Berichte stehen Projekt-Statusbericht, Projekt-Abschlussbericht und ein kombinierter Projekt-Status- und Abschlussbericht als PDF und Excel bereit. Ein einzelnes Projekt oder alle Projekte der aktuellen WEG sind auswählbar. Statusberichte berücksichtigen nicht abgeschlossene Projekte, Abschlussberichte nur den Status Abgeschlossen. Aufgaben und Meilensteine werden mit erledigten, offenen und überfälligen Anzahlen ausgewiesen. Der Abschlussbericht dokumentiert den aktuellen Stand, keine formelle Abnahme. Projektart und Projektauswahl lassen sich als Vorlage speichern; weitere Filter werden gemeinsam angewendet.")
    p("Admin-Einstellungen enthalten Benutzergruppen (Organisation/Mailverteiler, keine Zusatzrechte), Passwortregeln (12–128 Zeichen, Zeichenklassen), erfolgreiche/fehlgeschlagene Anmeldungen und E-Mail/Erinnerungen. Die tägliche Prüfung ab 06:00 UTC erfasst offene Vorgänge, Wartungen, Gewährleistungen und Projekttermine mit Vorlauf und überfälligen Fristen. Empfängerrechte werden erneut geprüft. Ein Versuch je Benutzer/WEG/Tag; fehlgeschlagene oder unklare Versuche werden an diesem Tag nicht automatisch wiederholt.")
    p("Profil: eigene Namen/E-Mail mit Passwortbestätigung pflegen, Passwort ändern und für Nichtadministratoren optional TOTP einrichten. Passwort-vergessen-Links gelten 30 Minuten und einmalig; sie beenden bisherige Sitzungen, umgehen aber keinen zweiten Faktor.")
    p("Historie: frühere und gelöschte Fachdatensätze anzeigen; lokal hochgeladene Dokumentdateien versionieren, abrufen und als Administrator wiederherstellen. Wiederherstellen erzeugt einen neuen Historieneintrag. Lokale Dokumentbytes bleiben nach Löschen des aktiven Eintrags archiviert; OneDrive-Dateiinhalte werden nicht als Dokumentversion gespeichert. Beim Löschen eines OneDrive-Datensatzes wird seine Cachekopie entfernt, die Quelle bleibt bestehen. Archivwachstum und datenschutzgerechte Aufbewahrung betrieblich festlegen; lokale Dokumentarchive besitzen keine automatische Bereinigung. Vor Einführung der Historie existiert nur ein erfasster Ausgangsstand. Unter Historienarchiv Kette und externe Prüfpunkte kontrollieren; Fehler sind ausdrücklich sichtbar.")
    heading("WEG-Daten exportieren und importieren")
    p("Unter Admin-Einstellungen → Datenexport & Import kann der Administrator die aktuelle WEG einschließlich Stammdaten, Abfallkalender-Einstellungen, lokalen Dokumentdateien samt alten und gelöschten Versionen, OneDrive-Verknüpfungsmetadaten, Vorgängen, Beschlüssen, Angeboten, Prüfungen/Wartungen, Gewährleistungen, Projekten samt Aufgaben und zugeordneten Firmen als ZIP exportieren. OneDrive-Dateien selbst sind nicht enthalten; der Zielbestand benötigt funktionierende Graph-Einstellungen und Zugriffsrechte. Formatversion 2 lässt sich nach Bestätigung unter einem frei gewählten Namen als neue WEG importieren; Version 1 ohne Historie bleibt lesbar. Bestehende Daten bleiben unverändert; Firmen werden nur der neuen WEG zugeordnete Kopien, interne Dokument- und Firmenverknüpfungen bleiben erhalten. Importierte Originalsignaturen bleiben ausdrücklich unverifizierte Herkunftsangaben, das Paket erhält einen lokalen Digestanker.")
    p("Nicht übertragen werden Benutzer, Passwörter, Gruppen, Benutzerzuordnungen, persönliche Dashboardlayouts, Berichtsvorlagen, Versandprotokolle, bisherige Fachdatenhistorie außer Dokumentversionen und globale Kategorien, Gewerke oder Rollenrechte. Erinnerungen sind danach deaktiviert und ohne Empfänger. Benutzerzugriff separat zuordnen; frühere Verantwortliche und Hochlader bleiben als Namen erhalten. Globale Auswahllisten bleiben unverändert. Fehlerhafte Archive werden abgewiesen; bei einem fehlgeschlagenen Import werden Daten und neue Dateien zurückgerollt.")
    p("Grenzen: 250 MiB ZIP und entpackter Inhalt, 240 MiB Dokumentdateien beim Export, 10 MiB Metadaten, 10.000 Datensätze und bis 250 MiB je archivierter Datei. Eine Absenkung der Dokument-Uploadgrenze beschränkt nicht vorhandene Dateistände oder deren Transfer. Die Archiv-Gesamtgrenzen bleiben unverändert; einzelne Dokumente über 240 MiB können nicht im WEG-Archiv exportiert werden. Ein vorgeschalteter Reverse Proxy muss bis mindestens 251 MiB Anfragegröße und entsprechend lange Laufzeiten erlauben. Der mitgelieferte nginx setzt dies für Transfer- und Dokument-Uploadendpunkte um. ZIPs sind nicht verschlüsselt und enthalten vertrauliche Daten: geschützt speichern und übertragen. Dieser WEG-Austausch ersetzt keine vollständige Sicherung von PostgreSQL, Uploads und .env.")
    table(("Prüfung", "Erwartetes Ergebnis"), [
        ("Anmeldung / Abmeldung / Profil", "Produktives Konto funktioniert; Passwortänderung verlangt Neuanmeldung"),
        ("Dokument hochladen und herunterladen", "Datei bleibt nach Containerneustart verfügbar"),
        ("OneDrive-Dokument öffnen / Cache leeren", "Erstaufruf lädt die Datei; Leeren löscht nur die Cachekopie, nicht das OneDrive-Original"),
        ("Zweite WEG / eingeschränkter Benutzer", "Nur zugewiesene WEGs und freigegebene Fachbereiche sichtbar"),
        ("Projekt / Aufgabe / Meilenstein", "Speichern, Erledigen und Dashboardfristen funktionieren; Firmenansprechpartner mit Telefon wird gespeichert und angezeigt"),
        ("Abfallkalender / Handy / Tablet", "Termine oder explizite Fehlermeldung; Ansichten bedienbar"),
        ("Apple-Home-Bildschirm-Symbol", "/apple-touch-icon.png ist als PNG erreichbar; neue Home-Bildschirm-Verknüpfung verwendet die Grafik"),
        ("Dashboard anpassen / Benutzerwechsel / WEG-Wechsel", "Reihenfolge und Sichtbarkeit bleiben persönlich je Benutzer und WEG gespeichert"),
        ("Angebotsdatum / Bindefrist / Wartungsstatus", "Datum und Frist sichtbar; ungültige Frist abgewiesen; Offen auswählbar"),
        ("Verantwortlich / Verwaltung", "Verwaltung in allen Verantwortlich-Auswahlen verfügbar, ohne zusätzliche Zugriffsrechte"),
    ])
    p("Vor realen Daten: HTTPS einrichten und Sicherung inklusive Wiederherstellung testen. Das Quellcodepaket ist kein Backup und enthält keine bestehenden WEG-Daten.")

    page("5  HTTPS und Netzwerk")
    heading("Empfohlene Anordnung")
    p("Ein Reverse Proxy auf demselben Linux-Host übernimmt HTTPS und leitet an 127.0.0.1:8080 weiter. DNS-Namen und TLS-Zertifikat zuerst einrichten. Öffentlich nur die benötigten Ports 443 und gegebenenfalls 80 für Zertifikatsausstellung freigeben; SSH auf administrative Netze beschränken.")
    p("Beispiel für einen bereits installierten Host-nginx. Domain und Zertifikatpfade ersetzen. Die Zertifikate werden durch dieses Paket NICHT erzeugt:")
    code("""server {
    listen 80;
    server_name beiratio.example.de;
    return 301 https://$host$request_uri;
}
server {
    listen 443 ssl;
    server_name beiratio.example.de;
    ssl_certificate /pfad/fullchain.pem;
    ssl_certificate_key /pfad/privkey.pem;
    client_max_body_size 51m;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    location ~ ^/api/documents(?:/[0-9]+/versions)?$ {
        client_max_body_size 251m;
        proxy_pass http://127.0.0.1:8080;
        proxy_read_timeout 60s;
    }
    location ~ ^/api/settings/data-(import|export)$ {
        client_max_body_size 251m;
        proxy_read_timeout 300s;
        proxy_pass http://127.0.0.1:8080;
    }
    location = /api/events/export {
        proxy_read_timeout 150s;
        proxy_pass http://127.0.0.1:8080;
    }
    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_read_timeout 60s;
    }
}""")
    p("Konfiguration mit sudo nginx -t prüfen und nginx anschließend neu laden. CORS_ORIGINS in .env auf die öffentliche HTTPS-URL setzen und die API nach Änderungen mit der gewählten Engine neu erstellen lassen.")
    heading("Wenn der Reverse Proxy auf einem anderen Rechner läuft")
    p("127.0.0.1 ist nur auf dem Container-Host erreichbar. WEB_BIND gezielt auf dessen private Interface-Adresse setzen. Zugriff auf Port 8080 am Host ausschließlich vom Reverse Proxy erlauben. Alternativ eine explizit konfigurierte gemeinsame Container-Netzwerkverbindung verwenden; diese ist nicht Teil der Standardkonfiguration.")
    p("WEB_BIND=0.0.0.0 nur bewusst einsetzen: Der Port wird auf allen Interfaces veröffentlicht. Container-Portfreigaben können einfache Host-Firewallregeln umgehen; Netzwerkzugriff gesondert prüfen. API und PostgreSQL nicht zusätzlich öffentlich veröffentlichen.")
    heading("Externe Kalender und Updates")
    p("Die API benötigt ausgehenden HTTPS-Zugriff auf den Kalenderanbieter. TLS-Prüfungen nicht deaktivieren. Ein fehlender Kalender darf keine Freigabe für interne IP-Adressen oder eingebettete Zugangsdaten begründen.")

    page("6  Sicherung vor Updates")
    heading("Konsistente Sicherung im Wartungsfenster")
    p("Alle folgenden Befehle im aktuell laufenden Releaseordner in derselben Bash-Sitzung ausführen. Genügend Speicher bereitstellen. Durch Stoppen von web und api werden parallele Schreibzugriffe auf Datenbank und Uploads verhindert; db bleibt gestartet.")
    code("""set -e
umask 077
BACKUP="/opt/beiratio/backups/$(date -u +%Y%m%dT%H%M%SZ)"
sudo mkdir -p "$BACKUP"
sudo chown "$(id -u):$(id -g)" "$BACKUP"
"$ENGINE" compose stop web api
"$ENGINE" compose exec -T db sh -c \\
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \\
  > "$BACKUP/database.dump"
"$ENGINE" compose run --rm --no-deps --user 0 --entrypoint tar api \\
  -czf - -C /data/uploads . > "$BACKUP/uploads.tar.gz"
"$ENGINE" compose run --rm --no-deps --user 0 --entrypoint tar api \\
  -czf - -C /data/audit-checkpoints . > "$BACKUP/audit-checkpoints.tar.gz"
sudo cp /opt/beiratio/shared/.env "$BACKUP/environment.env"
sudo chown "$(id -u):$(id -g)" "$BACKUP/environment.env"
chmod 600 "$BACKUP/environment.env"
basename "$PWD" > "$BACKUP/release.txt"
cp release-manifest.json "$BACKUP/"
"$ENGINE" compose exec -T db pg_restore -l \\
  < "$BACKUP/database.dump" > "$BACKUP/database-contents.txt"
tar -tzf "$BACKUP/uploads.tar.gz" >/dev/null
tar -tzf "$BACKUP/audit-checkpoints.tar.gz" >/dev/null
(cd "$BACKUP"; sha256sum database.dump uploads.tar.gz audit-checkpoints.tar.gz \\
  environment.env release.txt release-manifest.json > SHA256SUMS)""")
    p("web und api bleiben nach der Sicherung gestoppt. Bei einem Update direkt mit Abschnitt 7, Schritt 5 im neuen Releaseordner fortfahren. Nur bei einer regulären Sicherung ohne anschließendes Update die vorhandenen Container wieder starten; start verwendet ihre bisherigen Images und erstellt keine Container neu:")
    code('''"$ENGINE" compose start web api''')
    p("Bei einem Fehler stoppt die Befehlsfolge. Logs prüfen und Dienste bewusst wieder starten; nicht mit unvollständigem Backup fortfahren. Passwortgeschützte oder verschlüsselte Kopien außerhalb des Servers aufbewahren. Prüfsummen ersetzen keinen Wiederherstellungstest.")
    heading("Vorherige Images aufbewahren")
    p("Für einen schnellen Rückweg vor einem Update die bisherigen api- und web-Images zusätzlich sichern. GZIP-Archiv außerhalb des Releaseordners ablegen:")
    code("""set -o pipefail
"$ENGINE" image save $("$ENGINE" inspect --format '{{.Config.Image}}' \\
  $("$ENGINE" compose ps -aq api web) | sort -u) \\
  | gzip > "$BACKUP/previous-images.tar.gz" """)
    p("Den Imagebefehl VOR dem Build des neuen Releases ausführen und einen vorhandenen Sicherungsordner wählen. Er archiviert die Image-Tags der bisherigen Container, damit sie später mit dem image-load-Befehl der gewählten Engine korrekt zugeordnet werden. Ohne bestehende Container gibt es keine vorherigen Images zu sichern.")
    p("Für regelmäßige Backups einen abgestimmten, überwachten Zeitplan und Aufbewahrungsregeln einrichten. Das Paket richtet keinen automatischen Backupdienst ein.")

    page("7  Update und Rückkehr")
    heading("Update aus einem neuen Paket")
    p("1. Neues ZIP samt Prüfsumme übertragen und in einen neuen Releaseordner entpacken; wie in Abschnitt 2 prüfen. Den alten Ordner und vorhandene Volumes behalten.")
    p("2. Im neuen Releaseordner .env auf /opt/beiratio/shared/.env verlinken. COMPOSE_PROJECT_NAME, PostgreSQL-Zugangsdaten und SECRET_KEY unverändert übernehmen. Neue Variablen anhand .env.example gezielt ergänzen, nicht die bestehende .env überschreiben.")
    p("3. Vor dem neuen Build die bisherigen Images im alten Releaseordner gemäß Abschnitt 6 in einen geschützten Sicherungsordner archivieren (BACKUP entsprechend setzen). Dann im neuen Releaseordner den neuen Stand vorab bauen. Dabei läuft der alte Dienst zunächst weiter:")
    code('''"$ENGINE" compose config >/dev/null
"$ENGINE" compose build --pull''')
    p("4. Wartungsfenster beginnen und im alten Releaseordner die vollständige Daten-/Dateisicherung aus Abschnitt 6 durchführen. web und api danach gestoppt lassen; weder start noch up im alten Releaseordner ausführen. Die Images müssen bereits vor dem neuen Build archiviert sein, da Compose dieselben Image-Tags wiederverwendet. Ein nachträgliches Imagearchiv enthält sonst den neuen statt des alten Stands. Die tar-Hilfscontainer verwenden ausschließlich den überschriebenen Einstiegspunkt tar und starten keine Anwendung oder Migration.")
    p("5. Im neuen Releaseordner starten:")
    code('''"$ENGINE" compose up -d
for attempt in $(seq 1 48); do
  if curl --fail --silent http://127.0.0.1:8080/api/health >/dev/null; then break; fi
  sleep 5
done
curl --fail http://127.0.0.1:8080/api/health
"$ENGINE" compose ps''')
    p("Die API ergänzt beim Start fehlende Tabellen/Felder und migriert bisherige Daten. Erst nach erfolgreicher Prüfung der bisherigen WEGs, Datensätze, Dateien und Rollen freigeben. Nach einem API-Neustart ist eine erneute Anmeldung einzuplanen.")
    heading("Kein ungesicherter Datenbank-Rollback")
    p("Ein Wechsel auf den alten Quellcode ist nach einer Schemaänderung nicht automatisch sicher. Bei fehlgeschlagenem Update alle Schreibzugriffe stoppen und den gesicherten, zusammengehörigen Zustand aus Datenbank, Uploads, .env und vorherigem Anwendungspaket wiederherstellen (Abschnitt 8). Seit dem Backup erfolgte Änderungen gehen dabei verloren.")
    p("Wenn vorherige Images gesichert wurden: Archiv mit dem image-load-Befehl der gewählten Engine laden. Danach ausschließlich aus dem alten Releaseordner ohne Neubau starten. Ohne gesicherte Images muss der vorherige Quellcode erneut gebaut werden; externe Paketversionen können sich zwischenzeitlich geändert haben.")
    heading("Hinweis zur Reproduzierbarkeit")
    p("Das Frontend verwendet package-lock.json und npm ci. Python-Abhängigkeiten und Basisimages sind nicht vollständig auf unveränderliche Artefakte festgeschrieben. Das Quellcodepaket ist daher kein reproduzierbares Offline-Image. Für streng kontrollierte Produktion Images nach Freigabe archivieren und Abhängigkeiten separat versionieren.")

    page("8  Wiederherstellung")
    p("Nur durch Administratoren in einem Wartungsfenster durchführen. Die folgenden Befehle verändern den Ziel-Datenbestand. Backupverzeichnis und vorherigen Releaseordner exakt auswählen; keine produktiven Volumes löschen.")
    heading("Prüfen und wiederhergestellte Dateien vorbereiten")
    code("""set -e
umask 077
BACKUP=/opt/beiratio/backups/ZEITPUNKT
(cd "$BACKUP"; sha256sum -c SHA256SUMS)
cat "$BACKUP/release.txt"
# In genau diesen vorherigen Releaseordner wechseln.
"$ENGINE" compose stop web api
sudo cp "$BACKUP/environment.env" /opt/beiratio/shared/.env
sudo chmod 600 /opt/beiratio/shared/.env
"$ENGINE" compose up -d db""")
    p("Dies setzt dieselbe PostgreSQL-Hauptversion sowie dieselben Datenbanknamen und Zugangsdaten wie im Backup voraus. Das Ändern von POSTGRES_PASSWORD in .env setzt das Passwort einer bestehenden Datenbank NICHT zurück. Bei einem neu aufgebauten Server die Volumes zuerst anhand dieser .env initialisieren.")
    heading("Datenbank zurückspielen")
    code(""""$ENGINE" compose exec -T db sh -c \\
  'pg_restore --clean --if-exists --no-owner --exit-on-error \\
  -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \\
  < "$BACKUP/database.dump" """)
    p("Der Dump ersetzt die enthaltenen Tabellen. Ein neueres Schema kann zusätzliche Objekte enthalten; für einen vollständig unveränderten Rückstand ist eine leere Wiederherstellungs-Datenbank bzw. ein gesondertes Wiederherstellungssystem vorzuziehen. Nicht ohne fachkundige Prüfung gegen einen abweichenden produktiven Datenbestand zurückspielen.")
    heading("Uploads zunächst separat entpacken")
    code("""RESTORE_UPLOADS="$BACKUP/restore-uploads"
test ! -e "$RESTORE_UPLOADS"
mkdir "$RESTORE_UPLOADS"
tar -xzf "$BACKUP/uploads.tar.gz" -C "$RESTORE_UPLOADS"
"$ENGINE" compose run --rm --no-deps --user 0 \\
  -v "$RESTORE_UPLOADS:/restore:ro" --entrypoint sh api -c \\
  'cp -a /restore/. /data/uploads/ && \\
   chown -R appuser:appuser /data/uploads'""")
    p("Die Kopie überschreibt gesicherte Dateinamen, löscht aber keine später hinzugekommenen Dateien. Für einen exakten Rückstand das bestehende Upload-Volume separat aufbewahren und ein sauberes Wiederherstellungs-Volume verwenden; nicht pauschal löschen. Backups ausschließlich aus vertrauenswürdiger Quelle entpacken.")
    heading("Archivprüfpunkte konsistent wiederherstellen")
    p("audit-checkpoints.tar.gz aus demselben Backup separat entpacken, einen neuen geschützten Hostordner bereitstellen (Eigentümer UID/GID 1000) und AUDIT_CHECKPOINT_HOST_DIR auf diesen Stand richten. Die ursprünglichen, eventuell neueren externen Nachweise nicht löschen oder überschreiben: Sie können nach Datenbank-Rollback absichtlich einen Widerspruch melden. Prüfung und Freigabe auf einem getrennten Wiederherstellungssystem vornehmen. Beide gesicherten Schlüssel unverändert verwenden.")
    heading("Vorherigen Anwendungsstand starten")
    code("""# Vorherige Images laden oder alten Quellcode bewusst bauen.
"$ENGINE" compose up -d --no-build
for attempt in $(seq 1 48); do
  if curl --fail --silent http://127.0.0.1:8080/api/health >/dev/null; then break; fi
  sleep 5
done
curl --fail http://127.0.0.1:8080/api/health""")
    p("Anmeldung, WEG-Isolation, Dokumentdownloads und Projektdaten prüfen. Ein vollständiger Wiederherstellungstest auf einer getrennten Instanz ist vor dem produktiven Einsatz erforderlich.")

    page("9  Betrieb, Fehlerbehebung und Freigabe")
    heading("Nützliche Befehle im aktiven Releaseordner")
    code('''"$ENGINE" compose ps
"$ENGINE" compose logs --tail=100 api
"$ENGINE" compose logs --tail=100 web
"$ENGINE" compose logs --tail=100 db
"$ENGINE" compose stop
"$ENGINE" compose up -d''')
    table(("Symptom", "Prüfung / Maßnahme"), [
        ("Container startet nicht / unhealthy", "Compose-Status und Logs prüfen; .env, PostgreSQL-Erreichbarkeit und freien Speicher kontrollieren."),
        ("502 vom Webserver", "API-Healthcheck und api-Logs prüfen; Datenbankmigration muss abgeschlossen sein."),
        ("Upload: Permission denied", "uploads_data und Eigentümer appuser prüfen; keine pauschalen chmod-777-Freigaben."),
        ("Upload: HTTP 413", "Unter Admin-Einstellungen → Dokument-Upload die globale Grenze von 1 bis 250 MiB prüfen (Standard 50 MiB). Alle nginx-Proxys benötigen client_max_body_size 251m für Dokument-Uploadendpunkte. nginx -t prüfen, Proxy neu laden und Container nach dem Softwareupdate neu bauen; spätere Änderungen der Admin-Grenze benötigen keinen Neustart."),
        ("Fehlerdiagnose", "API-Fehler nennen HTTP-Status, Methode und Endpunkt. NET-001: Verbindung prüfen; NET-002: Anfrage abgebrochen; RESPONSE-001: ungültiges JSON, API-Routing/Proxy prüfen; CLIENT-001: Browserkonsole prüfen. Details und HTTP-Codes stehen in README.md unter Fehlerdiagnose. Fehlertext und Zeitpunkt für die Prüfung der Serverprotokolle aufbewahren."),
        ("Anmeldung nach Update ungültig", "Erneut anmelden. SECRET_KEY bei bestehenden Installationen nicht versehentlich austauschen."),
        ("Neue Bootstrap-Daten ohne Wirkung", "Bootstrap gilt nur für eine leere Benutzertabelle; bestehende Konten über Profil/Administration pflegen."),
        ("Abfallkalender nicht erreichbar", "Öffentliche HTTPS-ICS-URL und ausgehenden Zugriff prüfen; Fehler werden im Dashboard angezeigt."),
        ("Nach Update leere WEG / neue Datenbank", "COMPOSE_PROJECT_NAME und richtige Volumes kontrollieren; keine weiteren Testdaten anlegen."),
        ("Port 8080 von außen nicht erreichbar", "Standardmäßig beabsichtigt: nur Loopback. HTTPS-Proxy oder SSH-Tunnel verwenden."),
    ])
    heading("Freigabecheckliste")
    for text in (
        "Paket- und Dateiprüfsummen geprüft; korrekter Release dokumentiert.",
        "Eigene Geheimnisse und Administratoradresse gesetzt; .env geschützt.",
        "HTTPS und Firewall geprüft; Datenbank und API nicht öffentlich freigegeben.",
        "Stammdaten, Rollenrechte und WEG-Zuordnungen geprüft.",
        "Upload/Download und Persistenz nach Neustart geprüft.",
        "Kalender, Projekte und responsive Ansichten auf den Zielgeräten geprüft.",
        "Vollständiges Backup extern abgelegt; Wiederherstellung auf separater Instanz getestet.",
    ):
        p("☐ " + text)
    heading("Bekannte Grenzen")
    p("Paketprüfung ersetzt keinen echten Linux-Docker-Build. Containerstart, Volume-Berechtigungen, Netzwerk und Wiederherstellung müssen auf dem Zielsystem geprüft werden. Keine produktive Freigabe allein aufgrund erfolgreicher ZIP-Erzeugung.")
    p("Der Generator übernimmt keine SQLite-Daten, Zertifikate, E-Mail-Dienste oder automatischen Backups. Datenschutz, Aufbewahrung, Monitoring und Betriebskonzept sind vor produktiver Nutzung gesondert festzulegen.")

    output = io.BytesIO()
    doc.save(output)
    return output.getvalue()
