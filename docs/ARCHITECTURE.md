# Architecture

The FastAPI app uses SQLite for workflow history and serves two local browser demos.

## Document pipeline

Submit an object with a `pipeline` field to `POST /api/document-runs`.
The value has a `name` and a list of steps. Each step has a unique `id` and
can declare predecessor IDs in `depends_on`. Mapped inputs reference a
predecessor's typed port with `{"step":"source_id","field":"text"}`.
The request can also include `fail_once_at` with the ID of the step to fail
on its first attempt.

| Step tool            | Inputs                         | Output                 |
| -------------------- | ------------------------------ | ---------------------- |
| `read_fixture`       | A bundled fixture name         | `text` as a string     |
| `extract_paragraphs` | A mapped `text` port           | `paragraphs` as a list |
| `summarize`          | One or more `paragraphs` ports | `bullets` as a list    |
| `render_markdown`    | A mapped `bullets` port        | `markdown` as a string |

The schema rejects duplicate IDs, unknown dependencies, cycles, missing ports,
and incompatible port types. Dependencies determine the execution order even
when the submitted list is out of order. The bundled definition and source notes
are in [src/fixtures](../src/fixtures).

Each step attempt stores its start time, duration, status, and result or error.
Durations cover the step operation and exclude HTTP and database overhead.
SQLite commits successful results per step. Resuming retries the failed or
interrupted step and reuses already committed outputs. Each attempt runs under
a short SQLite write transaction so overlapping resume requests cannot
duplicate successful steps. Repeating a resume for a completed run returns
the same timeline.

The runner executes bounded operations on the bundled text fixtures on the
request thread. Summary selection uses the first sentence of each paragraph and
Markdown artifacts are returned in the run response.
