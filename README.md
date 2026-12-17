# AI Agent Workflow Builder

![Python](https://img.shields.io/badge/Python-3.11+-blue?style=flat-square&logo=python)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat-square&logo=sqlite)

Build a workflow from simulated tools, run it, and see what each step returned.
A second demo runs a typed document pipeline over two sample files, shows how
its steps connect, and resumes a failed run from the step that failed.

## Features

- Build workflows visually: add, rename, reorder, and remove steps, and fill in
  each tool's settings with plain form fields. The raw JSON stays available
  under **Edit as JSON**.
- Try simulated search, parse, summarize, and export steps. Each returns a sample message.
- See each step's status and output on the workflow itself, or retrieve previous runs through the API.
- Save workflows locally, then open or rerun them from **Saved workflows**.
- Validate document pipeline dependencies and input/output mappings before execution.
- Resume a document run from saved outputs and download the resulting Markdown handoff.

## Quick Start

```bash
uv sync
uv run uvicorn src.main:app --reload --port 8109
```

Open [the local demo](http://localhost:8109). Click **Save and run** to try the
example, then use **Run** under **Saved workflows** to rerun it.

## Document pipeline demo

1. Open [Document pipeline](http://localhost:8109/document-pipeline) and click
   **Start sample** with **Fail the first summary attempt** selected.
2. Follow the run on the step map and in the run log. The first four steps
   finish and the summary step records a failure. The URL contains the saved
   run ID, so refreshing the page restores the run.
3. Click **Resume run**. The summary is attempted again and Markdown rendering
   follows. The four successful attempts retain their original durations.
4. Use **Download Markdown** to save the handoff. The sample uses two fictional
   text files and extracts the first sentence of each selected paragraph.
   The output is deterministic and requires no network or model.

**How the steps connect** draws each dependency. The complete definition,
including input mappings, is under **Show pipeline definition (JSON)**.
See [the document pipeline contract](docs/ARCHITECTURE.md#document-pipeline)
for step types and recovery behavior.

## API

| Method | Path                        | Description                           |
| ------ | --------------------------- | ------------------------------------- |
| GET    | `/`                         | Browser demo                          |
| GET    | `/api/health`               | Health check and record count         |
| POST   | `/api/workflows`            | Save a workflow definition            |
| GET    | `/api/workflows`            | List workflow definitions             |
| POST   | `/api/runs`                 | Run a workflow with a JSON name field |
| POST   | `/api/workflows/{name}/run` | Run a workflow by its URL path name   |
| GET    | `/api/runs`                 | List saved run logs                   |
| GET    | `/docs`                     | Interactive API documentation         |

| Method | Path                             | Description                    |
| ------ | -------------------------------- | ------------------------------ |
| GET    | `/document-pipeline`             | Document pipeline demo         |
| GET    | `/api/document-pipeline/sample`  | Sample typed definition        |
| POST   | `/api/document-runs`             | Start a typed run              |
| GET    | `/api/document-runs/{id}`        | Read a saved run and timeline  |
| POST   | `/api/document-runs/{id}/resume` | Retry and continue a saved run |

## Tests

```bash
uv run pytest -q
```
