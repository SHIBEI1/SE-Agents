"""Versioned, redacted projections. No references to live workflow objects."""

import json
from typing import Literal

from pydantic import BaseModel, Field, model_serializer

from integration.secret_guard import redact_secrets


class ExportModel(BaseModel):
    @model_serializer(mode="wrap")
    def _safe(self, handler):
        return json.loads(redact_secrets(json.dumps(handler(self), ensure_ascii=False)))


class SpanRecord(ExportModel):
    run_id: str
    span_id: str
    parent_span_id: str | None = None
    group: Literal["A1", "A2", "Build"]
    stage: str
    title: str
    state: str
    started_at: float | None = None
    finished_at: float | None = None
    duration_s: float = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens: int = 0
    revision: int | None = None
    calls: list[dict] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)


class ChangeSet(ExportModel):
    added: dict[str, dict]
    removed: dict[str, dict]
    changed: dict[str, dict]


class RevisionDiff(ExportModel):
    run_id: str
    from_rev: int
    to_rev: int
    candidates: ChangeSet
    objections: ChangeSet
    closed_objections: list[str]
    requirements: ChangeSet
    modules: ChangeSet
    tasks: ChangeSet


class PostMortemReport(ExportModel):
    total_duration_s: float
    total_calls: int
    total_tokens: int
    tokens_in: int
    tokens_out: int
    cached_tokens: int
    cache_hit_rate: float
    top_stages: list[dict]
    top_calls: list[dict]
    rework_count: int
    rework_paths: list[dict]
    human_interventions: int
    human_duration_s: float | None
    root_causes: list[dict]


class WorkflowTraceBundle(ExportModel):
    schema_version: Literal["1.0"] = "1.0"
    run_meta: dict
    spans: list[SpanRecord]
    activities: list[dict]
    model_calls: list[dict]
    chat_messages: list[dict]
    decisions: list[dict]
    revisions_summary: list[dict]
    trace_matrix: dict
    postmortem: PostMortemReport | None = None
