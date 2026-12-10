"""Build a source-only Linux Docker Compose / Podman release without local data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from deployment_guide import create_guide

ROOT = Path(__file__).resolve().parent.parent
GUIDE_PATH = Path("doc") / "Beiratio_Deploymentanleitung.docx"
REQUIRED_FILES = (
    ".env.example", ".dockerignore", "docker-compose.yml", "docker-compose.local.yml", "README.md", "logo_transparent.png",
    "backend/Dockerfile", "backend/.dockerignore", "backend/requirements.txt",
    "frontend/Dockerfile", "frontend/.dockerignore", "frontend/package.json",
    "frontend/package-lock.json", "frontend/index.html", "frontend/nginx.conf",
    "frontend/tsconfig.json", "frontend/vite.config.ts",
    "scripts/build_deploy_package.py", "scripts/deployment_guide.py", "scripts/update_guides.py", "scripts/requirements.txt",
    "doc/Featureliste.md",
    "doc/Beiratio.html",
    "doc/berichtsvorlage_webapp/package.json", "doc/berichtsvorlage_webapp/package-lock.json",
    "doc/berichtsvorlage_webapp/bericht-template.hbs", "doc/berichtsvorlage_webapp/bericht.css",
    "doc/berichtsvorlage_webapp/uebersicht-template.hbs", "doc/berichtsvorlage_webapp/uebersicht.css",
    "doc/berichtsvorlage_webapp/render-report.mjs", "doc/berichtsvorlage_webapp/README.md",
    "doc/berichtsvorlage_webapp/bericht-daten.beispiel.json",
)
SOURCE_TREES = {
    "backend/app": {".py"},
    "frontend/src": {".ts", ".tsx", ".css", ".svg"},
    "frontend/public": {".svg", ".ico", ".png", ".jpg", ".jpeg", ".webp", ".woff", ".woff2", ".html"},
}
IGNORED_DIRECTORIES = {"__pycache__", "node_modules", ".git", ".pytest_cache"}


def source_files(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}

    def include(path: Path):
        relative = path.relative_to(root)
        if any((root / Path(*relative.parts[:index])).is_symlink() for index in range(1, len(relative.parts) + 1)):
            raise ValueError(f"Symbolische Links sind im Paket nicht erlaubt: {relative}")
        if not path.is_file():
            raise ValueError(f"Erforderliche Paketdatei fehlt: {relative}")
        files[relative.as_posix()] = path.read_bytes()

    for name in REQUIRED_FILES:
        include(root / name)
    for directory, extensions in SOURCE_TREES.items():
        base = root / directory
        if not base.is_dir() or base.is_symlink():
            raise ValueError(f"Quellordner fehlt oder ist ein Link: {directory}")
        for path in sorted(base.rglob("*")):
            if any(part in IGNORED_DIRECTORIES for part in path.relative_to(base).parts):
                continue
            if path.is_symlink():
                raise ValueError(f"Symbolische Links sind im Paket nicht erlaubt: {path.relative_to(root)}")
            if path.is_file():
                if path.suffix.lower() not in extensions:
                    raise ValueError(f"Nicht freigegebener Dateityp im Quellordner: {path.relative_to(root)}")
                include(path)
    for entry in ("backend/app/main.py", "backend/app/__init__.py", "frontend/src/main.tsx",
                  "frontend/src/App.tsx", "frontend/public/favicon.svg", "frontend/public/apple-touch-icon.png"):
        if entry not in files:
            raise ValueError(f"Erforderlicher Anwendungseinstieg fehlt: {entry}")
    return files


def build(root: Path, output: Path, version: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", version) or ".." in version:
        raise ValueError("Version: maximal 80 Buchstaben/Ziffern, Punkt, Bindestrich oder Unterstrich; kein '..'.")
    name = f"beiratio-deploy-{version}"
    archive = output / f"{name}.zip"
    checksum = output / f"{name}.zip.sha256"
    if archive.exists() or checksum.exists():
        raise ValueError(f"Release existiert bereits; bitte eine neue Version wählen: {archive}")
    files = source_files(root)
    for path in ("frontend/package.json", "frontend/package-lock.json"):
        package = json.loads(files[path])
        package["version"] = version
        if path.endswith("package-lock.json"):
            package["packages"][""]["version"] = version
        files[path] = (json.dumps(package, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    created = datetime.now(timezone.utc).isoformat()
    files[GUIDE_PATH.as_posix()] = create_guide(version)
    metadata = {
        "application": "Beiratio", "version": version, "created_utc": created,
        "package_type": "source", "target": "Linux / Docker Compose or Podman Compose",
        "contains_user_data": False,
        "files": [{"path": path, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
                  for path, content in sorted(files.items())],
    }
    files["release-manifest.json"] = (json.dumps(metadata, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    files["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(content).hexdigest()}  {path}\n" for path, content in sorted(files.items())
    ).encode("utf-8")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output, prefix=f".{name}-", suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as package:
            for path, content in sorted(files.items()):
                info = zipfile.ZipInfo(f"{name}/{path}")
                info.date_time = datetime.now().timetuple()[:6]
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                package.writestr(info, content)
        with zipfile.ZipFile(temporary) as package:
            damaged = package.testzip()
            if damaged:
                raise ValueError(f"ZIP-Prüfung fehlgeschlagen: {damaged}")
            for path, expected in files.items():
                if package.read(f"{name}/{path}") != expected:
                    raise ValueError(f"Paketinhalt stimmt nicht überein: {path}")
        digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
        guide = root / GUIDE_PATH
        guide.parent.mkdir(parents=True, exist_ok=True)
        guide.write_bytes(files[GUIDE_PATH.as_posix()])
        try:
            os.link(temporary, archive)
        except FileExistsError as error:
            raise ValueError(f"Release existiert bereits; bitte eine neue Version wählen: {archive}") from error
        checksum_created = False
        try:
            with checksum.open("x", encoding="ascii") as handle:
                checksum_created = True
                handle.write(f"{digest}  {archive.name}\n")
        except BaseException:
            if checksum_created:
                checksum.unlink(missing_ok=True)
            archive.unlink(missing_ok=True)
            raise
    finally:
        temporary.unlink(missing_ok=True)
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description="Beiratio-Quellcodepaket für Linux mit Docker Compose oder Podman erzeugen.")
    parser.add_argument("--version", default=datetime.now(timezone.utc).strftime("%Y.%m.%d-%H%M%S"), help="Eindeutige Releasekennung")
    parser.add_argument("--output", type=Path, default=ROOT / "release", help="Zielordner (Standard: release im Projekt)")
    args = parser.parse_args()
    try:
        archive = build(ROOT, args.output.resolve(), args.version)
    except (OSError, ValueError, zipfile.BadZipFile, ImportError) as error:
        print(f"Deployment-Paket nicht erstellt: {error}", file=sys.stderr)
        return 1
    print(f"Deployment-Paket: {archive}")
    print(f"SHA-256-Pruefsumme: {archive}.sha256")
    print(f"Word-Anleitung: {ROOT / GUIDE_PATH}")
    print("Quellcodepaket ohne Benutzerdaten oder .env; Container-Images werden auf dem Zielserver gebaut.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
