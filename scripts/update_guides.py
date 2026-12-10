"""Regenerate the current deployment and Proxmox Word guides."""

from io import BytesIO
from pathlib import Path

from docx import Document
from docx.enum.text import WD_BREAK

from deployment_guide import create_guide


ROOT = Path(__file__).resolve().parent.parent
VERSION = "Entwicklungsstand"


def main():
    guide = create_guide(VERSION)
    doc_dir = ROOT / "doc"
    for name in ("Beiratio_Deploymentanleitung.docx", "Beiratio_Deploymentanleitung_aktuell.docx"):
        (doc_dir / name).write_bytes(guide)

    doc = Document(BytesIO(guide))
    first = doc.paragraphs[0]
    first.insert_paragraph_before("Beiratio – Installation unter Proxmox", "Heading 1")
    for text in (
        "Aktueller Entwicklungsstand, nicht als Release paketiert. Der nachfolgende Installations- und Betriebsweg verwendet Docker Engine mit Compose v2 in einer eigenen Debian-VM.",
        "VM vorbereiten: aktuelle Debian-Stable-Version, 2 vCPU, 4 GB RAM und mindestens 30 GB virtuelle Festplatte zuzüglich Daten und Backups; feste IP oder DHCP-Reservierung, SSH aus dem Administrationsnetz und aktuelle Sicherheitsupdates. Keine Anwendungscontainer direkt auf dem Proxmox-Host installieren.",
        "Docker Engine und Compose-v2-Plugin nach der offiziellen Debian-Anleitung installieren: https://docs.docker.com/engine/install/debian/. docker version und docker compose version müssen erfolgreich sein. Zusätzlich Python 3, unzip und curl bereitstellen. Benutzer mit Docker-Zugriff besitzen weitreichende Systemrechte.",
        "Der Compose-Webdienst bindet standardmäßig nur an die VM-Loopbackadresse 127.0.0.1:8080. Erstzugriff per SSH-Tunnel wie in Kapitel 4; http://VM-IP:8080 funktioniert ohne bewusst geändertes WEB_BIND nicht. Produktiv HTTPS-Reverse-Proxy verwenden, Datenbank und API nicht direkt veröffentlichen. Bei separatem Proxy Kapitel 5 beachten.",
        "In Proxmox VM-Autostart und regelmäßige unabhängige Backups einschließlich der virtuellen Platte mit Docker-Volumes konfigurieren. Für einen konsistenten einfachen VM-Backupweg den Stack im Wartungsfenster ohne -v stoppen, Backup erstellen und wieder starten. Zusätzlich PostgreSQL-Dump, Uploads, .env und Archivprüfpunkte wie in Kapitel 6 sichern. Wiederherstellung und VM-Neustart praktisch prüfen; Snapshots allein ersetzen kein Backup.",
        "Paketbau, Prüfsummen, Erststart, Geheimnisse, Updates und Wiederherstellung folgen vollständig in den nachstehenden Kapiteln. Keine pauschalen Tar-Archive des Arbeitsverzeichnisses verwenden; das freigegebene Paketskript schließt lokale Nutzdaten und Geheimnisse aus.",
    ):
        first.insert_paragraph_before(text)
    first.insert_paragraph_before().add_run().add_break(WD_BREAK.PAGE)
    doc.core_properties.title = "Beiratio – Installation unter Proxmox"
    doc.save(doc_dir / "beiratio_Proxmox_Installationsanleitung.docx")


if __name__ == "__main__":
    main()
