import pytest
from fastapi.testclient import TestClient

from src import main


@pytest.fixture
def client(tmp_path, monkeypatch):
    workflows_dir = tmp_path / "workflows"
    workflows_dir.mkdir()
    monkeypatch.setattr(main, "DB_FILE", tmp_path / "app.sqlite")
    monkeypatch.setattr(main, "WORKFLOWS_DIR", workflows_dir)
    with TestClient(main.app) as client:
        yield client
