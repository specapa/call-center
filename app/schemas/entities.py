"""Pydantic-схемы доменных сущностей."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

OperatorRole = Literal["junior", "senior", "supervisor"]
WorkShift = Literal["morning", "day", "evening", "night"]
CompanyStatus = Literal["prospect", "active_lead", "customer", "churned"]
CampaignStatus = Literal["draft", "active", "paused", "completed"]
DealStage = Literal["qualified", "proposal", "won", "lost"]
CallOutcome = Literal[
    "no_answer",
    "busy",
    "voicemail",
    "rejected",
    "callback_requested",
    "interested",
    "wrong_number",
    "dnc_request",
]


class OperatorCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    role: OperatorRole = "junior"
    daily_call_quota: int = Field(default=80, ge=1, le=500)
    is_active: bool = True
    hired_at: date
    sip_extension: str = Field(pattern=r"^[0-9]{3,6}$")
    work_shift: WorkShift = "day"
    timezone: str = "Europe/Moscow"
    max_concurrent_locks: int = Field(default=1, ge=1, le=5)
    notes: str | None = None


class OperatorUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    email: EmailStr | None = None
    role: OperatorRole | None = None
    daily_call_quota: int | None = Field(default=None, ge=1, le=500)
    is_active: bool | None = None
    hired_at: date | None = None
    sip_extension: str | None = Field(default=None, pattern=r"^[0-9]{3,6}$")
    work_shift: WorkShift | None = None
    timezone: str | None = None
    max_concurrent_locks: int | None = Field(default=None, ge=1, le=5)
    notes: str | None = None


class OperatorRead(BaseModel):
    id: int
    full_name: str
    email: str
    role: str
    daily_call_quota: int
    is_active: bool
    hired_at: date
    created_at: datetime
    sip_extension: str | None = None
    work_shift: str | None = None
    timezone: str | None = None
    max_concurrent_locks: int | None = None
    notes: str | None = None


class CompanyCreate(BaseModel):
    inn: str = Field(pattern=r"^\d{10}(\d{2})?$")
    name: str = Field(min_length=2, max_length=300)
    industry: str = Field(min_length=2, max_length=120)
    region: str = Field(min_length=2, max_length=120)
    timezone: str | None = None
    website: str | None = None
    status: CompanyStatus = "prospect"


class CompanyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=300)
    industry: str | None = Field(default=None, min_length=2, max_length=120)
    region: str | None = None
    timezone: str | None = None
    website: str | None = None
    status: CompanyStatus | None = None
    lead_score: int | None = Field(default=None, ge=0, le=100)


class CompanyRead(BaseModel):
    id: int
    inn: str
    name: str
    industry: str
    region: str
    federal_district: str | None = None
    timezone: str
    website: str | None
    status: str
    lead_score: int
    created_at: datetime


class ContactCreate(BaseModel):
    company_id: int
    full_name: str = Field(min_length=2, max_length=200)
    position: str | None = None
    phone: str = Field(pattern=r"^\+[1-9]\d{7,14}$")
    email: EmailStr | None = None
    is_dnc: bool = False
    dnc_reason: str | None = None


class ContactUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    position: str | None = None
    phone: str | None = Field(default=None, pattern=r"^\+[1-9]\d{7,14}$")
    email: EmailStr | None = None
    is_dnc: bool | None = None
    dnc_reason: str | None = None


class ContactRead(BaseModel):
    id: int
    company_id: int
    full_name: str
    position: str | None
    phone: str
    email: str | None
    is_dnc: bool
    dnc_reason: str | None
    dnc_at: datetime | None
    created_at: datetime


class CampaignCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str | None = None
    start_date: date
    end_date: date | None = None
    status: CampaignStatus = "draft"
    max_attempts_per_contact: int = Field(ge=1, le=20)
    target_conversions: int = Field(default=0, ge=0)


class CampaignUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    status: CampaignStatus | None = None
    max_attempts_per_contact: int | None = Field(default=None, ge=1, le=20)
    target_conversions: int | None = Field(default=None, ge=0)


class CampaignRead(BaseModel):
    id: int
    name: str
    description: str | None
    start_date: date
    end_date: date | None
    status: str
    max_attempts_per_contact: int
    target_conversions: int
    created_at: datetime


class ScriptCreate(BaseModel):
    campaign_id: int
    version: int | None = Field(default=None, ge=1)
    title: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=10)
    is_active: bool = False


class ScriptUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    body: str | None = Field(default=None, min_length=10)
    is_active: bool | None = None


class ScriptRead(BaseModel):
    id: int
    campaign_id: int
    version: int
    title: str
    body: str
    is_active: bool
    created_at: datetime


StepType = Literal[
    "greeting",
    "qualification",
    "pitch",
    "objection_handling",
    "closing",
    "rejection",
]


class ScriptNodeCreate(BaseModel):
    parent_node_id: int | None = None
    step_type: StepType
    title: str = Field(min_length=1, max_length=150)
    prompt_text: str = Field(min_length=1)
    sort_order: int = Field(default=0, ge=-32768, le=32767)
    is_terminal: bool = False


class ScriptNodeRead(BaseModel):
    id: int
    script_id: int
    parent_node_id: int | None
    step_type: str
    title: str
    prompt_text: str
    sort_order: int
    is_terminal: bool
    created_at: datetime
    depth: int | None = None
    path: str | None = None


class ScriptTreeRead(BaseModel):
    script_id: int
    nodes: list[ScriptNodeRead]


class TagCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    category: str = Field(min_length=2, max_length=80)


class TagRead(BaseModel):
    id: int
    name: str
    category: str


class DealCreate(BaseModel):
    call_id: int
    company_id: int
    contact_id: int
    operator_id: int
    amount: Decimal
    stage: DealStage = "qualified"


class DealUpdate(BaseModel):
    amount: Decimal | None = None
    stage: DealStage | None = None


class DealRead(BaseModel):
    id: int
    call_id: int
    company_id: int
    contact_id: int
    operator_id: int
    amount: Decimal
    stage: str
    created_at: datetime


class CallRead(BaseModel):
    id: int
    assignment_id: int
    operator_id: int
    contact_id: int
    script_id: int | None
    started_at: datetime
    ended_at: datetime
    duration_sec: int
    outcome: str
    notes: str | None
    quality_rating: int | None = None
