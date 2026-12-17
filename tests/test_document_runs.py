from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from src.main import app


def _sample(client):
    response = client.get("/api/document-pipeline/sample")
    assert response.status_code == 200
    return response.json()


def _create(client, fail_once_at=None):
    request = {"pipeline": _sample(client), "fail_once_at": fail_once_at}
    response = client.post("/api/document-runs", json=request)
    assert response.status_code == 201
    return response.json()


def test_document_pipeline_uses_mapped_outputs_and_persists_failure(client):
    failed = _create(client, "summarize")
    run_id = failed["id"]
    assert failed["status"] == "failed"
    assert failed["artifacts"] == {}
    attempts = failed["attempts"]
    assert len(attempts) == 5
    assert [(attempt["step"], attempt["status"]) for attempt in attempts[-2:]] == [
        ("extract_support", "succeeded"),
        ("summarize", "failed"),
    ]
    assert all(attempt["duration_ms"] >= 0 for attempt in attempts)
    assert all(attempt["started_at"] for attempt in attempts)
    assert attempts[-1]["error"] == "Simulated failure recorded for this step."

    with TestClient(app) as restarted_client:
        assert restarted_client.get(f"/api/document-runs/{run_id}").json() == failed
        response = restarted_client.post(f"/api/document-runs/{run_id}/resume")
        assert response.status_code == 200
        recovered = response.json()
        assert recovered["id"] == run_id
        assert recovered["status"] == "succeeded"
        assert recovered["attempts"][:5] == attempts
        assert [(a["step"], a["attempt"]) for a in recovered["attempts"][5:]] == [
            ("summarize", 2),
            ("render", 1),
        ]
        markdown = recovered["artifacts"]["render"]
        assert markdown.startswith("# Pilot handoff\n\n")
        assert "customer success team" in markdown
        assert "review the onboarding checklist" in markdown
        assert (
            restarted_client.post(f"/api/document-runs/{run_id}/resume").json()
            == recovered
        )


def test_document_pipeline_accepts_steps_out_of_order(client):
    pipeline = _sample(client)
    pipeline["steps"].reverse()
    response = client.post("/api/document-runs", json={"pipeline": pipeline})
    assert response.status_code == 201
    details = response.json()
    assert details["status"] == "succeeded"
    assert len(details["attempts"]) == 6
    assert details["attempts"][-1]["step"] == "render"
    assert _create(client)["artifacts"] == details["artifacts"]


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda steps: steps[0].update(depends_on=["render"]), "cycle"),
        (lambda steps: steps[2].update(depends_on=[]), "direct dependency"),
        (lambda steps: steps[0].update(depends_on=["absent"]), "Unknown dependency"),
        (lambda steps: steps[0].update(id=steps[1]["id"]), "Duplicate step"),
        (
            lambda steps: steps[4]["inputs"]["paragraphs"][0].update(field="text"),
            "does not publish",
        ),
        (
            lambda steps: steps[2].update(
                depends_on=["extract_support"],
                inputs={"text": {"step": "extract_support", "field": "paragraphs"}},
            ),
            "requires text",
        ),
    ],
)
def test_invalid_pipeline_wiring_is_rejected_before_execution(client, mutate, message):
    pipeline = _sample(client)
    mutate(pipeline["steps"])
    response = client.post("/api/document-runs", json={"pipeline": pipeline})
    assert response.status_code == 422
    assert message in response.text


def test_invalid_sample_selection_and_failure_step_are_rejected(client):
    pipeline = _sample(client)
    assert (
        client.post(
            "/api/document-runs", json={"pipeline": pipeline, "fail_once_at": "missing"}
        ).status_code
        == 422
    )
    pipeline["steps"][0]["fixture"] = "unsupported"
    assert (
        client.post("/api/document-runs", json={"pipeline": pipeline}).status_code
        == 422
    )


def test_resume_requests_do_not_duplicate_attempts(client):
    run_id = _create(client, "summarize")["id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(client.post, [f"/api/document-runs/{run_id}/resume"] * 2)
        )
    assert [response.status_code for response in responses] == [200, 200]
    result = client.get(f"/api/document-runs/{run_id}").json()
    assert result["status"] == "succeeded"
    assert [a["step"] for a in result["attempts"]].count("summarize") == 2
    assert [a["step"] for a in result["attempts"]].count("render") == 1


def test_document_demo_and_missing_runs(client):
    page = client.get("/document-pipeline")
    assert page.status_code == 200
    assert "Document pipeline" in page.text
    for method, endpoint in [
        ("GET", "/api/document-runs/1234"),
        ("POST", "/api/document-runs/1234/resume"),
    ]:
        assert client.request(method, endpoint).status_code == 404


def test_pages_load_their_shared_assets(client):
    for path in ("/", "/document-pipeline"):
        assert (
            '<link rel="stylesheet" href="/static/app.css" />' in client.get(path).text
        )
    for asset, kind in [
        ("/static/app.css", "text/css"),
        ("/static/app.js", "javascript"),
        ("/static/icon.svg", "image/svg+xml"),
    ]:
        response = client.get(asset)
        assert response.status_code == 200
        assert kind in response.headers["content-type"]
