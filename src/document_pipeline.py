from __future__ import annotations

import re
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

StepId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")]
Value = str | list[str]
Outputs = dict[str, Value]
FixtureName = Literal["pilot-notes", "support-notes"]
FIXTURES_DIR = Path(__file__).with_name("fixtures")


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Reference(Definition):
    step: StepId
    field: Annotated[str, Field(min_length=1, max_length=40)]


class Step(Definition):
    id: StepId
    depends_on: tuple[StepId, ...] = Field(default=(), max_length=24)


class ReadFixture(Step):
    tool: Literal["read_fixture"]
    fixture: FixtureName


class TextInput(Definition):
    text: Reference


class ExtractParagraphs(Step):
    tool: Literal["extract_paragraphs"]
    inputs: TextInput


class ParagraphsInput(Definition):
    paragraphs: tuple[Reference, ...] = Field(min_length=1, max_length=12)


class Summarize(Step):
    tool: Literal["summarize"]
    inputs: ParagraphsInput
    limit: int = Field(default=6, ge=1, le=15)


class BulletsInput(Definition):
    bullets: Reference


class RenderMarkdown(Step):
    tool: Literal["render_markdown"]
    inputs: BulletsInput
    title: str = Field(min_length=1, max_length=200)


DocumentStep = Annotated[
    ReadFixture | ExtractParagraphs | Summarize | RenderMarkdown,
    Field(discriminator="tool"),
]
OUTPUT_PORTS = {
    "read_fixture": {"text": "text"},
    "extract_paragraphs": {"paragraphs": "paragraph list"},
    "summarize": {"bullets": "bullet list"},
    "render_markdown": {"markdown": "text"},
}


def _input_references(step: DocumentStep) -> list[tuple[Reference, str]]:
    if isinstance(step, ExtractParagraphs):
        return [(step.inputs.text, "text")]
    if isinstance(step, Summarize):
        return [(ref, "paragraph list") for ref in step.inputs.paragraphs]
    if isinstance(step, RenderMarkdown):
        return [(step.inputs.bullets, "bullet list")]
    return []


class Pipeline(Definition):
    name: str = Field(min_length=1, max_length=200)
    steps: tuple[DocumentStep, ...] = Field(min_length=1, max_length=24)

    @model_validator(mode="after")
    def validate_graph(self) -> Self:
        by_id = {step.id: step for step in self.steps}
        if len(by_id) != len(self.steps):
            raise ValueError("Duplicate step identifiers are forbidden.")
        for step in self.steps:
            if len(set(step.depends_on)) != len(step.depends_on):
                raise ValueError(f"Duplicate dependency in step {step.id!r}.")
            missing = set(step.depends_on) - by_id.keys()
            if missing:
                raise ValueError(
                    f"Unknown dependency for step {step.id!r}: {', '.join(sorted(missing))}."
                )
            for reference, expected_type in _input_references(step):
                _validate_reference(step, reference, expected_type, by_id)
        self.ordered_steps()
        return self

    def ordered_steps(self) -> tuple[DocumentStep, ...]:
        by_id = {step.id: step for step in self.steps}
        graph = {step.id: step.depends_on for step in self.steps}
        try:
            return tuple(
                by_id[step_id] for step_id in TopologicalSorter(graph).static_order()
            )
        except CycleError as error:
            cycle = " → ".join(error.args[1])
            raise ValueError(f"Dependency cycle: {cycle}.") from error


def _validate_reference(
    step: DocumentStep,
    reference: Reference,
    expected_type: str,
    steps: dict[str, DocumentStep],
) -> None:
    if reference.step not in step.depends_on:
        raise ValueError(
            f"Step {step.id!r} must declare {reference.step!r} as a direct dependency."
        )
    published = OUTPUT_PORTS[steps[reference.step].tool].get(reference.field)
    if published is None:
        raise ValueError(
            f"Step {reference.step!r} does not publish {reference.field!r}."
        )
    if published != expected_type:
        raise ValueError(
            f"Step {step.id!r} requires {expected_type}, received {published}."
        )


class RunRequest(Definition):
    pipeline: Pipeline
    fail_once_at: StepId | None = None

    @model_validator(mode="after")
    def validate_simulated_failure(self) -> Self:
        if self.fail_once_at is not None and all(
            step.id != self.fail_once_at for step in self.pipeline.steps
        ):
            raise ValueError("The simulated failure step must exist in the pipeline.")
        return self


def execute_step(step: DocumentStep, outputs: dict[str, Outputs]) -> Outputs:
    def value(reference: Reference) -> Value:
        return outputs[reference.step][reference.field]

    if isinstance(step, ReadFixture):
        return {
            "text": (FIXTURES_DIR / f"{step.fixture}.txt").read_text(encoding="utf-8")
        }
    if isinstance(step, ExtractParagraphs):
        text = value(step.inputs.text)
        assert isinstance(text, str)
        paragraphs = [item.strip() for item in text.split("\n\n") if item.strip()]
        return {"paragraphs": paragraphs}
    if isinstance(step, Summarize):
        paragraphs = []
        for reference in step.inputs.paragraphs:
            items = value(reference)
            assert isinstance(items, list)
            paragraphs.extend(items)
        return {
            "bullets": [
                re.split(r"(?<=[.!?])\s+", paragraph, maxsplit=1)[0]
                for paragraph in paragraphs[: step.limit]
            ]
        }
    bullets = value(step.inputs.bullets)
    assert isinstance(bullets, list)
    body = "\n".join(f"- {bullet}" for bullet in bullets)
    return {"markdown": f"# {step.title}\n\n{body}\n"}


def sample_pipeline() -> Pipeline:
    return Pipeline.model_validate_json(
        (FIXTURES_DIR / "pipeline.json").read_text(encoding="utf-8")
    )
