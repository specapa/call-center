"""Схемы бизнес-сценариев: очередь, завершение звонка, импорт."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.entities import CallOutcome, CallRead, DealStage, ScriptNodeRead


class PopulateCampaign(BaseModel):
    industry: str | None = None
    region: str | None = None
    tag_ids: list[int] | None = None
    priority: int = Field(default=50, ge=0, le=100)


class PopulateResult(BaseModel):
    campaign_id: int
    inserted: int


class ClaimNext(BaseModel):
    operator_id: int
    lock_minutes: int = Field(default=15, ge=1, le=120)


class ClaimedLead(BaseModel):
    assignment_id: int
    campaign_id: int
    status: str
    priority: int
    attempts_count: int
    locked_until: datetime | None
    contact_id: int
    contact_name: str
    phone: str
    company_id: int
    company_name: str
    script_id: int | None = None
    script_title: str | None = None
    script_body: str | None = None
    nodes: list[ScriptNodeRead] = Field(default_factory=list)
    recent_calls: list[CallRead]


class CallStepInput(BaseModel):
    node_id: int
    step_order: int = Field(ge=1, le=32767)
    reached_at: datetime
    duration_sec: int = Field(default=0, ge=0)
    client_reaction: Literal["positive", "neutral", "objection", "hangup"] = "neutral"


class CompleteCall(BaseModel):
    assignment_id: int
    operator_id: int
    script_id: int | None = None
    started_at: datetime
    ended_at: datetime
    outcome: CallOutcome
    notes: str | None = None
    deal_amount: Decimal | None = None
    deal_stage: DealStage | None = None
    quality_rating: int | None = Field(default=None, ge=1, le=5)
    steps: list[CallStepInput] | None = None


class CompleteCallResult(BaseModel):
    call_id: int
    deal_id: int | None
    assignment_status: str
    quality_rating: int | None = None


class ImportErrorItem(BaseModel):
    row_number: int
    error_reason: str
    raw_payload: dict


class ImportReport(BaseModel):
    job_id: int
    source_name: str
    status: Literal["running", "completed", "failed"]
    total_rows: int
    inserted_rows: int
    error_rows: int
    errors: list[ImportErrorItem]
