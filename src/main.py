from __future__ import annotations

import json
import re
import sqlite3
from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src import document_runs
from src.document_pipeline import Pipeline, RunRequest, sample_pipeline

APP_NAME = "AI Agent Workflow Builder"
INDEX_HTML = Path(__file__).with_name("index.html").read_text(encoding="utf-8")
DOCUMENT_HTML = (
    Path(__file__).with_name("document_demo.html").read_text(encoding="utf-8")
)
DB_FILE = Path(__file__).resolve().parent.parent / "data" / "app.sqlite"
DB_FILE.parent.mkdir(exist_ok=True)


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma journal_mode=wal")
    # A concurrent writer surfaces "database is locked" instantly without this.
    conn.execute("pragma busy_timeout=5000")
    return conn


@asynccontextmanager
async def lifespan(_: FastAPI):
    with closing(_connect()) as conn, conn:
        conn.execute(
            "create table if not exists records (id integer primary key autoincrement, kind text not null, title text not null, payload text not null, created_at text not null)"
        )
        document_runs.init_tables(conn)
    yield


app = FastAPI(title=APP_NAME, version="0.1.0", lifespan=lifespan)
app.mount(
    "/static",
    StaticFiles(directory=Path(__file__).with_name("static")),
    name="static",
)


def save_record(kind: str, title: str, payload: str) -> int:
    with closing(_connect()) as conn, conn:
        return _insert_record(conn, kind, title, payload)


def _insert_record(
    conn: sqlite3.Connection, kind: str, title: str, payload: str
) -> int:
    cur = conn.execute(
        "insert into records(kind,title,payload,created_at) values (?,?,?,?)",
        (kind, title, payload, datetime.now(UTC).isoformat()),
    )
    return int(cur.lastrowid)


def rows(kind: str | None = None) -> list[dict[str, Any]]:
    with closing(_connect()) as conn:
        data = (
            conn.execute(
                "select * from records where kind=? order by id desc", (kind,)
            ).fetchall()
            if kind
            else conn.execute("select * from records order by id desc").fetchall()
        )
    return [dict(r) for r in data]


@app.get("/api/health")
def health():
    with closing(_connect()) as conn:
        total = conn.execute("select count(*) from records").fetchone()[0]
    return {"ok": True, "app": APP_NAME, "records": total}


@app.get("/", response_class=HTMLResponse)
def home():
    return INDEX_HTML


@app.get("/document-pipeline", response_class=HTMLResponse)
def document_demo():
    return DOCUMENT_HTML


@app.get("/api/document-pipeline/sample")
def document_sample() -> Pipeline:
    return sample_pipeline()


@app.post("/api/document-runs", status_code=201)
def start_document_run(request: RunRequest):
    return document_runs.start_run(_connect, request)


@app.get("/api/document-runs/{run_id}")
def get_document_run(run_id: int):
    return document_runs.get_run(_connect, run_id)


@app.post("/api/document-runs/{run_id}/resume")
def resume_document_run(run_id: int):
    return document_runs.advance_run(_connect, run_id)


WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / "data" / "workflows"
WORKFLOWS_DIR.mkdir(parents=True, exist_ok=True)


class WorkflowStep(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    tool: str = Field(..., pattern=r"^(search|parse|summarize|export)$")
    # NOTE: default_factory (never a shared mutable default — `params: dict = {}`
    # would be ONE dict object shared by every step instance).
    params: dict[str, Any] = Field(default_factory=dict, max_length=50)


class Workflow(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    steps: list[WorkflowStep] = Field(..., min_length=1, max_length=100)


class WorkflowRun(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)


BUILTIN_TOOLS = {
    "search": lambda p: f"Searched: {p.get('query', 'n/a')} -> returned results",
    "parse": lambda p: f"Parsed content of length {p.get('length', 0)}",
    "summarize": lambda p: (
        f"Summarized text with target length {p.get('target_length', 'brief')}"
    ),
    "export": lambda p: f"Exported to {p.get('format', 'csv')}",
}


def _sanitize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "", name.replace(" ", "_").lower()) or "workflow"


def _replace_workflow_file(path: Path, content: bytes) -> None:
    with TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        staged.write_bytes(content)
        staged.replace(path)


@app.post("/api/workflows")
def create_workflow(wf: Workflow):
    safe_name = _sanitize_name(wf.name)
    path = WORKFLOWS_DIR / f"{safe_name}.json"
    payload = json.dumps(wf.model_dump())
    with closing(_connect()) as conn, conn:
        # Keep the collision check and file replacement under the SQLite writer lock.
        conn.execute("begin immediate")
        original = path.read_bytes() if path.exists() else None
        if original is not None and json.loads(original).get("name") != wf.name:
            raise HTTPException(
                status_code=409,
                detail=f"Workflow name collides with an existing saved file ({path.name}). "
                "Choose a name that sanitizes differently.",
            )
        _insert_record(conn, "workflow", wf.name, payload)
        _replace_workflow_file(path, payload.encode("utf-8"))
        try:
            conn.commit()
        except sqlite3.Error:
            if original is None:
                path.unlink()
            else:
                _replace_workflow_file(path, original)
            raise
    return {"name": wf.name, "steps": len(wf.steps), "saved_to": path.name}


@app.get("/api/workflows")
def list_workflows():
    return {
        "workflows": [
            json.loads(r["payload"]) | {"id": r["id"], "created_at": r["created_at"]}
            for r in rows("workflow")
        ]
    }


@app.post("/api/workflows/{name}/run")
def run_workflow(name: str):
    items = [
        r for r in rows("workflow") if json.loads(r["payload"]).get("name") == name
    ]
    if not items:
        raise HTTPException(status_code=404, detail=f"Workflow '{name}' not found")
    wf = json.loads(items[0]["payload"])
    logs = []
    for step in wf["steps"]:
        tool_fn = BUILTIN_TOOLS.get(step["tool"])
        if tool_fn:
            logs.append(
                {
                    "step": step["name"],
                    "tool": step["tool"],
                    "result": tool_fn(step["params"]),
                    "status": "ok",
                }
            )
        else:
            logs.append(
                {
                    "step": step["name"],
                    "tool": step["tool"],
                    "result": "Unknown tool",
                    "status": "error",
                }
            )
    record = {"name": name, "logs": logs, "total_steps": len(logs)}
    save_record("run", name, json.dumps(record))
    return record


@app.post("/api/runs")
def create_run(workflow: WorkflowRun):
    return run_workflow(workflow.name)


@app.get("/api/runs")
def list_runs():
    return {
        "runs": [
            json.loads(r["payload"]) | {"id": r["id"], "created_at": r["created_at"]}
            for r in rows("run")
        ]
    }
