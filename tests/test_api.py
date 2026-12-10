import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from pathlib import Path
from threading import Event

import pytest

from src import main


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["records"] == 0


def test_workflow_create_and_run(client):
    wf = {
        "name": "Test Pipe",
        "steps": [
            {"name": "Search", "tool": "search", "params": {"query": "test"}},
            {"name": "Export", "tool": "export", "params": {"format": "csv"}},
        ],
    }
    assert client.post("/api/workflows", json=wf).status_code == 200
    data = client.get("/api/workflows").json()
    assert len(data["workflows"]) == 1
    run_res = client.post("/api/workflows/Test Pipe/run").json()
    assert run_res["total_steps"] == 2
    assert client.get("/api/health").json()["records"] == 2


def test_no_wildcard_cors(client):
    """No CORS middleware: responses must not carry permissive CORS headers."""
    r = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_workflow_collision_is_409_not_silent_overwrite(client):
    """'a_b' and 'a b' both sanitize to 'a_b' — the second must not silently
    overwrite the first's saved file (409 instead)."""
    r1 = client.post(
        "/api/workflows",
        json={
            "name": "a_b",
            "steps": [{"name": "s", "tool": "search", "params": {}}],
        },
    )
    assert r1.status_code == 200
    r2 = client.post(
        "/api/workflows",
        json={
            "name": "a b",
            "steps": [{"name": "s", "tool": "search", "params": {}}],
        },
    )
    assert r2.status_code == 409
    assert client.post("/api/workflows/a_b/run").status_code == 200


def test_empty_steps_rejected(client):
    r = client.post("/api/workflows", json={"name": "Empty", "steps": []})
    assert r.status_code == 422


def test_params_not_shared_between_steps(client):
    """Two steps with no params must each get their OWN dict — a shared
    mutable default would leak params across steps."""
    wf = {
        "name": "Isolation",
        "steps": [
            {"name": "A", "tool": "search", "params": {"query": "x"}},
            {"name": "B", "tool": "parse"},
        ],
    }
    assert client.post("/api/workflows", json=wf).status_code == 200
    run_res = client.post("/api/workflows/Isolation/run").json()
    assert run_res["total_steps"] == 2
    assert "length 0" in run_res["logs"][1]["result"]


@pytest.mark.parametrize("name", ["Team/weekly report #1?", "..", "  Team Update  "])
def test_run_saved_workflow_by_json_name(client, name):
    workflow = {"name": name, "steps": [{"name": "Parse", "tool": "parse"}]}
    assert client.post("/api/workflows", json=workflow).status_code == 200

    response = client.post("/api/runs", json={"name": name})
    assert response.status_code == 200
    assert response.json()["name"] == name
    assert response.json()["logs"][0]["step"] == "Parse"
    assert client.get("/api/runs").json()["runs"][0]["name"] == name


def test_run_by_json_preserves_errors(client):
    assert client.post("/api/runs", json={"name": ""}).status_code == 422
    assert client.post("/api/runs", json={"name": "missing"}).status_code == 404
    assert client.get("/api/runs").json() == {"runs": []}


def test_concurrent_workflow_aliases_cannot_both_save(client, monkeypatch):
    first_check = Event()
    release_first = Event()
    original_exists = Path.exists

    def pause_first_file_check(path):
        exists = original_exists(path)
        if path.name == "a_b.json" and not first_check.is_set():
            first_check.set()
            assert release_first.wait(5)
        return exists

    def create(name):
        return client.post(
            "/api/workflows",
            json={"name": name, "steps": [{"name": "Parse", "tool": "parse"}]},
        )

    monkeypatch.setattr(Path, "exists", pause_first_file_check)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(create, "a_b")
        try:
            assert first_check.wait(5)
            second = pool.submit(create, "a b")
            with suppress(TimeoutError):
                second.result(timeout=0.5)
        finally:
            release_first.set()

    assert first.result().status_code == 200
    assert second.result().status_code == 409
    assert [
        item["name"] for item in client.get("/api/workflows").json()["workflows"]
    ] == ["a_b"]


def test_failed_workflow_insert_keeps_existing_file(client):
    workflow = {"name": "Retry", "steps": [{"name": "Original", "tool": "parse"}]}
    assert client.post("/api/workflows", json=workflow).status_code == 200
    path = main.WORKFLOWS_DIR / "retry.json"
    original = path.read_bytes()
    with closing(main._connect()) as conn:
        conn.execute(
            "create trigger reject_workflow before insert on records "
            "when new.kind = 'workflow' "
            "begin select raise(abort, 'simulated write failure'); end"
        )

    changed = workflow | {"steps": [{"name": "Changed", "tool": "search"}]}
    with pytest.raises(sqlite3.IntegrityError, match="simulated write failure"):
        client.post("/api/workflows", json=changed)
    assert path.read_bytes() == original
    assert (
        client.post("/api/runs", json={"name": "Retry"}).json()["logs"][0]["step"]
        == "Original"
    )


def test_failed_file_replacement_rolls_back_workflow_insert(client, monkeypatch):
    def fail_replacement(*args):
        raise OSError("simulated file replacement failure")

    monkeypatch.setattr(Path, "replace", fail_replacement)
    workflow = {"name": "Retry", "steps": [{"name": "Parse", "tool": "parse"}]}
    with pytest.raises(OSError, match="simulated file replacement failure"):
        client.post("/api/workflows", json=workflow)
    assert client.get("/api/workflows").json() == {"workflows": []}
    assert list(main.WORKFLOWS_DIR.iterdir()) == []
