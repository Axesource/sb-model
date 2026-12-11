"""The test database: a local Postgres named by TEST_DATABASE_URL, emptied and given the schema for each test."""
import os

import pytest

from sbmodel import catalogue, db


@pytest.fixture()
def conn():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    c = db.connect(url)
    c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    c.commit()
    db.init_schema(c)
    catalogue._sport_codes = None
    yield c
    c.close()


@pytest.fixture(autouse=True)
def archived(monkeypatch, tmp_path):
    """Trims write their archive to a temp folder, and the uploads are recorded instead of sent."""
    from sbmodel import archive, config
    sent = []
    monkeypatch.setattr(config, "ARCHIVE_DIR", str(tmp_path / "archive"))
    monkeypatch.setattr(archive, "upload", lambda paths: sent.extend(paths))
    return sent
