import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from docx import Document

from build_deploy_package import GUIDE_PATH, ROOT, build, source_files
from deployment_guide import create_guide


class DeploymentPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="beiratio-package-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "source"
        self.root.mkdir()
        for name, content in source_files(ROOT).items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.output = Path(self.temp.name) / "output"

    def test_package_contains_build_inputs_guide_and_valid_checksums_but_no_local_data(self):
        excluded = (
            ".env", "backend/beiratio.db", "backend/uploads/private.pdf",
            "frontend/node_modules/private.js", "frontend/dist/index.html",
            "doc/other-private-document.docx", "backend/app/__pycache__/private.pyc",
        )
        for name in excluded:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("SENSITIVE-TEST-CONTENT", encoding="utf-8")
        archive = build(self.root, self.output, "2026.10.25-test")
        digest, name = Path(f"{archive}.sha256").read_text().strip().split("  ")
        self.assertEqual(name, archive.name)
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), digest)
        with zipfile.ZipFile(archive) as package:
            prefix = "beiratio-deploy-2026.10.25-test/"
            names = {name.removeprefix(prefix) for name in package.namelist()}
            self.assertTrue(all(name.startswith(prefix) for name in package.namelist()))
            self.assertTrue(set(excluded).isdisjoint(names))
            self.assertIn(".env.example", names)
            self.assertEqual(package.read(prefix + "doc/Featureliste.md"),
                             (self.root / "doc" / "Featureliste.md").read_bytes())
            self.assertEqual(package.read(prefix + "doc/Beiratio.html"),
                             (self.root / "doc" / "Beiratio.html").read_bytes())
            self.assertEqual(package.read(prefix + "logo_transparent.png"), (self.root / "logo_transparent.png").read_bytes())
            self.assertIn("backend/.dockerignore", names)
            self.assertIn("frontend/package-lock.json", names)
            self.assertIn("scripts/update_guides.py", names)
            self.assertIn("frontend/public/onedrive-auth-callback.html", names)
            self.assertIn("backend/app/calendar_feed.py", names)
            for name in (".dockerignore", "doc/berichtsvorlage_webapp/bericht-template.hbs",
                         "doc/berichtsvorlage_webapp/bericht.css", "doc/berichtsvorlage_webapp/render-report.mjs",
                         "doc/berichtsvorlage_webapp/package.json", "doc/berichtsvorlage_webapp/package-lock.json"):
                self.assertIn(name, names)
            self.assertIn("frontend/public/favicon.svg", names)
            self.assertEqual(package.read(prefix + "frontend/public/apple-touch-icon.png"),
                             (self.root / "frontend" / "public" / "apple-touch-icon.png").read_bytes())
            self.assertIn('rel="apple-touch-icon" href="/apple-touch-icon.png"',
                          package.read(prefix + "frontend/index.html").decode())
            for name in package.namelist():
                self.assertNotIn(b"SENSITIVE-TEST-CONTENT", package.read(name))
                self.assertNotIn("..", Path(name).parts)
            manifest = json.loads(package.read(prefix + "release-manifest.json"))
            self.assertEqual(manifest["version"], "2026.10.25-test")
            self.assertIn("Docker Compose", manifest["target"])
            self.assertIn("Podman", manifest["target"])
            frontend_package = json.loads(package.read(prefix + "frontend/package.json"))
            frontend_lock = json.loads(package.read(prefix + "frontend/package-lock.json"))
            self.assertEqual(frontend_package["version"], manifest["version"])
            self.assertEqual(frontend_lock["version"], manifest["version"])
            self.assertEqual(frontend_lock["packages"][""]["version"], manifest["version"])
            self.assertNotEqual(json.loads((self.root / "frontend" / "package.json").read_bytes())["version"], manifest["version"])
            for entry in manifest["files"]:
                content = package.read(prefix + entry["path"])
                self.assertEqual(len(content), entry["bytes"])
                self.assertEqual(hashlib.sha256(content).hexdigest(), entry["sha256"])
            for line in package.read(prefix + "SHA256SUMS").decode().splitlines():
                digest, name = line.split("  ", 1)
                self.assertEqual(hashlib.sha256(package.read(prefix + name)).hexdigest(), digest)
            guide = Document(io.BytesIO(package.read(prefix + GUIDE_PATH.as_posix())))
            text = "\n".join(paragraph.text for paragraph in guide.paragraphs)
            for required in ("Deploymentanleitung", "Wiederherstellung", '"$ENGINE" compose build --pull', "podman compose version", "HTTPS",
                             "Files.Read.All", "OneDrive & Dokumentcache", "TT.MM.JJJJ"):
                self.assertIn(required, text)
            self.assertEqual((self.root / GUIDE_PATH).read_bytes(), package.read(prefix + GUIDE_PATH.as_posix()))

    def test_existing_release_is_not_overwritten(self):
        archive = build(self.root, self.output, "test")
        original = archive.read_bytes()
        with self.assertRaisesRegex(ValueError, "existiert bereits"):
            build(self.root, self.output, "test")
        self.assertEqual(archive.read_bytes(), original)

    def test_release_created_during_build_is_not_overwritten(self):
        archive = self.output / "beiratio-deploy-test.zip"
        checksum = Path(f"{archive}.sha256")

        def concurrent_release(root):
            files = source_files(root)
            self.output.mkdir()
            archive.write_bytes(b"existing-release")
            checksum.write_text("existing-checksum", encoding="ascii")
            return files

        with patch("build_deploy_package.source_files", side_effect=concurrent_release):
            with self.assertRaisesRegex(ValueError, "existiert bereits"):
                build(self.root, self.output, "test")
        self.assertEqual(archive.read_bytes(), b"existing-release")
        self.assertEqual(checksum.read_text(), "existing-checksum")
        self.assertFalse(list(self.output.glob("*.tmp")))

    def test_checksum_created_during_build_is_preserved_and_own_archive_removed(self):
        archive = self.output / "beiratio-deploy-test.zip"
        checksum = Path(f"{archive}.sha256")

        def concurrent_checksum(root):
            files = source_files(root)
            self.output.mkdir()
            checksum.write_text("existing-checksum", encoding="ascii")
            return files

        with patch("build_deploy_package.source_files", side_effect=concurrent_checksum):
            with self.assertRaises(FileExistsError):
                build(self.root, self.output, "test")
        self.assertFalse(archive.exists())
        self.assertEqual(checksum.read_text(), "existing-checksum")
        self.assertFalse(list(self.output.glob("*.tmp")))

    def test_concurrent_builds_publish_one_complete_release(self):
        barrier = Barrier(2)

        def simultaneous_sources(root):
            files = source_files(root)
            barrier.wait(timeout=30)
            return files

        def run():
            try:
                return build(self.root, self.output, "concurrent")
            except ValueError:
                return None

        with patch("build_deploy_package.source_files", side_effect=simultaneous_sources):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: run(), range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        archive = next(result for result in results if result is not None)
        checksum = Path(f"{archive}.sha256").read_text(encoding="ascii").split("  ")[0]
        self.assertEqual(checksum, hashlib.sha256(archive.read_bytes()).hexdigest())
        with zipfile.ZipFile(archive) as package:
            self.assertIsNone(package.testzip())
        self.assertFalse(list(self.output.glob("*.tmp")))

    def test_guide_keeps_update_stopped_and_proxy_limits_match_container(self):
        guide = Document(io.BytesIO(create_guide("test")))
        text = "\n".join(paragraph.text for paragraph in guide.paragraphs)
        backup = text.split("6  Sicherung vor Updates", 2)[-1].split("7  Update und Rückkehr", 1)[0]
        self.assertIn('"$ENGINE" compose stop web api', backup)
        self.assertNotIn('"$ENGINE" compose up', backup)
        self.assertIn('"$ENGINE" compose start web api', backup)
        self.assertIn("web und api bleiben nach der Sicherung gestoppt", backup)
        self.assertIn("weder start noch up im alten Releaseordner", text)
        proxy = text.split("5  HTTPS und Netzwerk", 2)[-1].split("6  Sicherung vor Updates", 1)[0]
        self.assertIn("location ~ ^/api/settings/data-(import|export)$", proxy)
        self.assertIn("client_max_body_size 251m;", proxy)
        self.assertIn("client_max_body_size 51m;", proxy)
        self.assertIn("proxy_read_timeout 300s;", proxy)
        self.assertIn("location = /api/events/export", proxy)
        self.assertIn("proxy_read_timeout 150s;", proxy)

    def test_guide_explains_onedrive_setup_read_only_and_cache(self):
        guide = Document(io.BytesIO(create_guide("test")))
        text = "\n".join(paragraph.text for paragraph in guide.paragraphs)
        for required in (
            "Tenant-ID", "Client-ID", "Client-Secret", "Files.Read.All",
            "Keine Schreibberechtigungen", "ausgehendes HTTPS", "GRAPH_CLIENT_SECRET",
            "OneDrive-Dateien selbst sind nicht enthalten",
            "Microsoft 365 Family", "Single-page application (SPA)", "Files.Read und offline_access",
            "onedrive-auth-callback.html", "Microsoft Authenticator", "OneDrive-Dateipfad",
            "Allow public client flows", "Mit Gerätecode verbinden", "microsoft.com/devicelogin",
            "Support & Hilfe", "support@beiratio.de", "Zählerstände",
        ):
            self.assertIn(required, text)

    def test_missing_required_input_fails_without_release(self):
        (self.root / "frontend" / "package-lock.json").unlink()
        with self.assertRaisesRegex(ValueError, "fehlt"):
            build(self.root, self.output, "test")
        self.assertFalse(self.output.exists())

    def test_unexpected_source_file_is_not_silently_packaged(self):
        (self.root / "backend" / "app" / ".env").write_text("PRIVATE", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Nicht freigegebener"):
            build(self.root, self.output, "test")
        self.assertFalse(self.output.exists())

    def test_missing_apple_icon_fails_without_release(self):
        (self.root / "frontend" / "public" / "apple-touch-icon.png").unlink()
        with self.assertRaisesRegex(ValueError, "apple-touch-icon"):
            build(self.root, self.output, "test")
        self.assertFalse(self.output.exists())

    def test_path_traversal_versions_are_rejected(self):
        for version in ("../test", "foo/bar", "", "..", "test\\evil", "a" * 81):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "Version"):
                build(self.root, self.output, version)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
