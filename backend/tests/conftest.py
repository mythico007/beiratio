import os
import tempfile
from pathlib import Path

import pytest

test_data = tempfile.TemporaryDirectory(prefix="weg-board-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{test_data.name}/test.db"
os.environ["SECRET_KEY"] = "test-secret-key-that-is-long-enough-for-unit-tests"
os.environ["BOOTSTRAP_ADMIN_EMAIL"] = "admin@example.com"
os.environ["BOOTSTRAP_ADMIN_PASSWORD"] = "Admin-Test-Password-1"
os.environ["UPLOAD_DIR"] = f"{test_data.name}/uploads"
os.environ["MFA_REQUIRE_ADMINS"] = "false"
os.environ["AUDIT_SIGNING_KEY"] = "history-test-independent-key-at-least-32-characters"
os.environ["AUDIT_CHECKPOINT_DIR"] = str(Path(test_data.name) / "proofs")
Path(os.environ["AUDIT_CHECKPOINT_DIR"]).mkdir()


@pytest.fixture(scope="session", autouse=True)
def clean_test_database():
    yield
    from app.main import engine

    engine.dispose()
    test_data.cleanup()
