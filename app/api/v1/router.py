"""HTTP-слой ColdCall CRM."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from psycopg import AsyncConnection

from app.core.db import get_conn
from app.core.errors import NotFoundError, QueueEmptyError
from app.repositories import entities, operations
from app.schemas.common import ERROR_RESPONSES, Page
from app.schemas.entities import (
    CallRead,
    CampaignCreate,
    CampaignRead,
    CampaignUpdate,
    CompanyCreate,
    CompanyRead,
    CompanyUpdate,
    ContactCreate,
    ContactRead,
    ContactUpdate,
    DealCreate,
    DealRead,
    DealUpdate,
    OperatorCreate,
    OperatorRead,
    OperatorUpdate,
    ScriptCreate,
    ScriptNodeCreate,
    ScriptNodeRead,
    ScriptRead,
    ScriptTreeRead,
    ScriptUpdate,
    TagCreate,
    TagRead,
)
from app.schemas.operations import (
    ClaimedLead,
    ClaimNext,
    CompleteCall,
    CompleteCallResult,
    ImportReport,
    PopulateCampaign,
    PopulateResult,
)
from app.services.deals import update_deal_serializable
from app.services.imports import get_import_job, import_contact_rows, parse_upload

router = APIRouter(prefix="/api/v1")


def _page(items: list, total: int, limit: int, offset: int) -> dict[str, Any]:
    return {"items": items, "total": total, "limit": limit, "offset": offset}


async def _actor(request: Request) -> str:
    return request.headers.get("x-actor", "api")[:120] or "api"


@router.get("/operators", response_model=Page[OperatorRead], tags=["operators"])
async def list_operators(
    conn: AsyncConnection = Depends(get_conn),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort_by: str | None = None,
    sort_dir: str = Query("asc", pattern="^(asc|desc)$"),
    role: str | None = None,
    is_active: bool | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    """Список операторов с профилем телефонии."""
    rows, total = await entities.list_operators(
        conn,
        limit=limit,
        offset=offset,
        sort_by=sort_by,
        sort_dir=sort_dir,
        role=role,
        is_active=is_active,
        q=q,
    )
    return _page(rows, total, limit, offset)


@router.post(
    "/operators",
    response_model=OperatorRead,
    status_code=201,
    tags=["operators"],
    responses=ERROR_RESPONSES,
)
async def create_operator(payload: OperatorCreate, conn: AsyncConnection = Depends(get_conn)) -> dict:
    """Создаёт оператора и связанный 1:1 профиль."""
    return await entities.create_operator(conn, payload.model_dump())


@router.get("/operators/{operator_id}", response_model=OperatorRead, tags=["operators"], responses=ERROR_RESPONSES)
async def get_operator(operator_id: int, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.get_operator(conn, operator_id)


@router.patch("/operators/{operator_id}", response_model=OperatorRead, tags=["operators"], responses=ERROR_RESPONSES)
async def update_operator(
    operator_id: int,
    payload: OperatorUpdate,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    return await entities.update_operator(conn, operator_id, payload.model_dump(exclude_unset=True))


@router.delete("/operators/{operator_id}", status_code=204, tags=["operators"], responses=ERROR_RESPONSES)
async def delete_operator(operator_id: int, conn: AsyncConnection = Depends(get_conn)) -> Response:
    await entities.delete_operator(conn, operator_id)
    return Response(status_code=204)


@router.get("/companies", response_model=Page[CompanyRead], tags=["companies"])
async def list_companies(
    conn: AsyncConnection = Depends(get_conn),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort_by: str | None = None,
    sort_dir: str = Query("asc", pattern="^(asc|desc)$"),
    industry: str | None = None,
    region: str | None = None,
    status: str | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    rows, total = await entities.list_companies(
        conn,
        limit=limit,
        offset=offset,
        sort_by=sort_by,
        sort_dir=sort_dir,
        industry=industry,
        region=region,
        status=status,
        q=q,
    )
    return _page(rows, total, limit, offset)


@router.post("/companies", response_model=CompanyRead, status_code=201, tags=["companies"], responses=ERROR_RESPONSES)
async def create_company(payload: CompanyCreate, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.create_company(conn, payload.model_dump())


@router.get("/companies/{company_id}", response_model=CompanyRead, tags=["companies"], responses=ERROR_RESPONSES)
async def get_company(company_id: int, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.get_company(conn, company_id)


@router.patch("/companies/{company_id}", response_model=CompanyRead, tags=["companies"], responses=ERROR_RESPONSES)
async def update_company(
    company_id: int,
    payload: CompanyUpdate,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    return await entities.update_company(conn, company_id, payload.model_dump(exclude_unset=True))


@router.delete("/companies/{company_id}", status_code=204, tags=["companies"], responses=ERROR_RESPONSES)
async def delete_company(company_id: int, conn: AsyncConnection = Depends(get_conn)) -> Response:
    await entities.delete_company(conn, company_id)
    return Response(status_code=204)


@router.get("/contacts", response_model=Page[ContactRead], tags=["contacts"])
async def list_contacts(
    conn: AsyncConnection = Depends(get_conn),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort_by: str | None = None,
    sort_dir: str = Query("asc", pattern="^(asc|desc)$"),
    company_id: int | None = None,
    is_dnc: bool | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    rows, total = await entities.list_contacts(
        conn,
        limit=limit,
        offset=offset,
        sort_by=sort_by,
        sort_dir=sort_dir,
        company_id=company_id,
        is_dnc=is_dnc,
        q=q,
    )
    return _page(rows, total, limit, offset)


@router.post("/contacts", response_model=ContactRead, status_code=201, tags=["contacts"], responses=ERROR_RESPONSES)
async def create_contact(payload: ContactCreate, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.create_contact(conn, payload.model_dump())


@router.get("/contacts/{contact_id}", response_model=ContactRead, tags=["contacts"], responses=ERROR_RESPONSES)
async def get_contact(contact_id: int, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.get_contact(conn, contact_id)


@router.patch("/contacts/{contact_id}", response_model=ContactRead, tags=["contacts"], responses=ERROR_RESPONSES)
async def update_contact(
    contact_id: int,
    payload: ContactUpdate,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    return await entities.update_contact(conn, contact_id, payload.model_dump(exclude_unset=True))


@router.delete("/contacts/{contact_id}", status_code=204, tags=["contacts"], responses=ERROR_RESPONSES)
async def delete_contact(contact_id: int, conn: AsyncConnection = Depends(get_conn)) -> Response:
    await entities.delete_contact(conn, contact_id)
    return Response(status_code=204)


@router.post("/contacts/{contact_id}/tags/{tag_id}", status_code=204, tags=["contacts"], responses=ERROR_RESPONSES)
async def add_tag(contact_id: int, tag_id: int, conn: AsyncConnection = Depends(get_conn)) -> Response:
    await entities.add_contact_tag(conn, contact_id, tag_id)
    return Response(status_code=204)


@router.delete("/contacts/{contact_id}/tags/{tag_id}", status_code=204, tags=["contacts"], responses=ERROR_RESPONSES)
async def remove_tag(contact_id: int, tag_id: int, conn: AsyncConnection = Depends(get_conn)) -> Response:
    await entities.remove_contact_tag(conn, contact_id, tag_id)
    return Response(status_code=204)


@router.get("/campaigns", response_model=Page[CampaignRead], tags=["campaigns"])
async def list_campaigns(
    conn: AsyncConnection = Depends(get_conn),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort_by: str | None = None,
    sort_dir: str = Query("asc", pattern="^(asc|desc)$"),
    status: str | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    rows, total = await entities.list_campaigns(
        conn, limit=limit, offset=offset, sort_by=sort_by, sort_dir=sort_dir, status=status, q=q
    )
    return _page(rows, total, limit, offset)


@router.post("/campaigns", response_model=CampaignRead, status_code=201, tags=["campaigns"], responses=ERROR_RESPONSES)
async def create_campaign(payload: CampaignCreate, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.create_campaign(conn, payload.model_dump())


@router.get("/campaigns/{campaign_id}", response_model=CampaignRead, tags=["campaigns"], responses=ERROR_RESPONSES)
async def get_campaign(campaign_id: int, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.get_campaign(conn, campaign_id)


@router.patch("/campaigns/{campaign_id}", response_model=CampaignRead, tags=["campaigns"], responses=ERROR_RESPONSES)
async def update_campaign(
    campaign_id: int,
    payload: CampaignUpdate,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    return await entities.update_campaign(conn, campaign_id, payload.model_dump(exclude_unset=True))


@router.delete("/campaigns/{campaign_id}", status_code=204, tags=["campaigns"], responses=ERROR_RESPONSES)
async def delete_campaign(campaign_id: int, conn: AsyncConnection = Depends(get_conn)) -> Response:
    await entities.delete_campaign(conn, campaign_id)
    return Response(status_code=204)


@router.post(
    "/campaigns/{campaign_id}/populate",
    response_model=PopulateResult,
    tags=["scenarios"],
    responses=ERROR_RESPONSES,
    summary="Сформировать очередь обзвона",
)
async def populate_campaign(
    campaign_id: int,
    payload: PopulateCampaign,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    """Добавляет в кампанию контакты по индустрии, региону и тегам. DNC исключаются."""
    await entities.get_campaign(conn, campaign_id)
    inserted = await operations.populate_campaign(conn, campaign_id, payload.model_dump())
    return {"campaign_id": campaign_id, "inserted": inserted}


@router.post(
    "/campaigns/{campaign_id}/claim-next",
    response_model=ClaimedLead,
    tags=["scenarios"],
    responses=ERROR_RESPONSES,
    summary="Выдать оператору следующий контакт",
)
async def claim_next(
    campaign_id: int,
    payload: ClaimNext,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    """Атомарный захват лида (SKIP LOCKED) вместе с активным скриптом и историей звонков."""
    assignment_id = await operations.claim_next_lead(
        conn, campaign_id, payload.operator_id, payload.lock_minutes
    )
    if assignment_id is None:
        raise QueueEmptyError(f"В кампании {campaign_id} нет свободных контактов")
    return await operations.load_claimed_lead(conn, assignment_id)


@router.get("/scripts", response_model=Page[ScriptRead], tags=["scripts"])
async def list_scripts(
    conn: AsyncConnection = Depends(get_conn),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort_by: str | None = None,
    sort_dir: str = Query("asc", pattern="^(asc|desc)$"),
    campaign_id: int | None = None,
    is_active: bool | None = None,
) -> dict[str, Any]:
    rows, total = await entities.list_scripts(
        conn,
        limit=limit,
        offset=offset,
        sort_by=sort_by,
        sort_dir=sort_dir,
        campaign_id=campaign_id,
        is_active=is_active,
    )
    return _page(rows, total, limit, offset)


@router.post("/scripts", response_model=ScriptRead, status_code=201, tags=["scripts"], responses=ERROR_RESPONSES)
async def create_script(payload: ScriptCreate, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.create_script(conn, payload.model_dump())


@router.get("/scripts/{script_id}", response_model=ScriptRead, tags=["scripts"], responses=ERROR_RESPONSES)
async def get_script(script_id: int, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.get_script(conn, script_id)


@router.patch("/scripts/{script_id}", response_model=ScriptRead, tags=["scripts"], responses=ERROR_RESPONSES)
async def update_script(
    script_id: int,
    payload: ScriptUpdate,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    return await entities.update_script(conn, script_id, payload.model_dump(exclude_unset=True))


@router.delete("/scripts/{script_id}", status_code=204, tags=["scripts"], responses=ERROR_RESPONSES)
async def delete_script(script_id: int, conn: AsyncConnection = Depends(get_conn)) -> Response:
    await entities.delete_script(conn, script_id)
    return Response(status_code=204)


@router.post(
    "/scripts/{script_id}/nodes",
    response_model=ScriptNodeRead,
    status_code=201,
    tags=["scripts"],
    responses=ERROR_RESPONSES,
    summary="Добавить узел дерева скрипта",
)
async def create_script_node(
    script_id: int,
    payload: ScriptNodeCreate,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    """Второй корень скрипта — 409, родитель из другого скрипта или цикл — 400."""
    return await entities.create_script_node(conn, script_id, payload.model_dump())


@router.get(
    "/scripts/{script_id}/tree",
    response_model=ScriptTreeRead,
    tags=["scripts"],
    responses=ERROR_RESPONSES,
    summary="Дерево скрипта",
)
async def script_tree(script_id: int, conn: AsyncConnection = Depends(get_conn)) -> dict:
    """Плоский список с глубиной и путём от корня."""
    nodes = await entities.list_script_nodes(conn, script_id)
    return {"script_id": script_id, "nodes": nodes}


@router.get("/tags", response_model=Page[TagRead], tags=["tags"])
async def list_tags(
    conn: AsyncConnection = Depends(get_conn),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort_by: str | None = None,
    sort_dir: str = Query("asc", pattern="^(asc|desc)$"),
    category: str | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    rows, total = await entities.list_tags(
        conn, limit=limit, offset=offset, sort_by=sort_by, sort_dir=sort_dir, category=category, q=q
    )
    return _page(rows, total, limit, offset)


@router.post("/tags", response_model=TagRead, status_code=201, tags=["tags"], responses=ERROR_RESPONSES)
async def create_tag(payload: TagCreate, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.create_tag(conn, payload.model_dump())


@router.delete("/tags/{tag_id}", status_code=204, tags=["tags"], responses=ERROR_RESPONSES)
async def delete_tag(tag_id: int, conn: AsyncConnection = Depends(get_conn)) -> Response:
    await entities.delete_tag(conn, tag_id)
    return Response(status_code=204)


@router.get("/deals", response_model=Page[DealRead], tags=["deals"])
async def list_deals(
    conn: AsyncConnection = Depends(get_conn),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort_by: str | None = None,
    sort_dir: str = Query("asc", pattern="^(asc|desc)$"),
    stage: str | None = None,
    operator_id: int | None = None,
    company_id: int | None = None,
    contact_id: int | None = None,
) -> dict[str, Any]:
    rows, total = await entities.list_deals(
        conn,
        limit=limit,
        offset=offset,
        sort_by=sort_by,
        sort_dir=sort_dir,
        stage=stage,
        operator_id=operator_id,
        company_id=company_id,
        contact_id=contact_id,
    )
    return _page(rows, total, limit, offset)


@router.post("/deals", response_model=DealRead, status_code=201, tags=["deals"], responses=ERROR_RESPONSES)
async def create_deal(payload: DealCreate, conn: AsyncConnection = Depends(get_conn)) -> dict:
    """Прямое создание сделки. Триггер отклонит звонок с итогом, отличным от interested."""
    return await entities.create_deal(conn, payload.model_dump())


@router.get("/deals/{deal_id}", response_model=DealRead, tags=["deals"], responses=ERROR_RESPONSES)
async def get_deal(deal_id: int, conn: AsyncConnection = Depends(get_conn)) -> dict:
    return await entities.get_deal(conn, deal_id)


@router.patch("/deals/{deal_id}", response_model=DealRead, tags=["deals"], responses=ERROR_RESPONSES)
async def update_deal(deal_id: int, payload: DealUpdate, request: Request) -> dict:
    """Меняет сумму и стадию в SERIALIZABLE. После исчерпания повторов клиент получает 409."""
    return await update_deal_serializable(
        request.app.state.pool,
        deal_id,
        payload.model_dump(exclude_unset=True),
        await _actor(request),
    )


@router.get("/calls", response_model=Page[CallRead], tags=["calls"])
async def list_calls(
    conn: AsyncConnection = Depends(get_conn),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort_by: str | None = None,
    sort_dir: str = Query("asc", pattern="^(asc|desc)$"),
    operator_id: int | None = None,
    contact_id: int | None = None,
    campaign_id: int | None = None,
    outcome: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> dict[str, Any]:
    rows, total = await entities.list_calls(
        conn,
        limit=limit,
        offset=offset,
        sort_by=sort_by,
        sort_dir=sort_dir,
        operator_id=operator_id,
        contact_id=contact_id,
        campaign_id=campaign_id,
        outcome=outcome,
        date_from=date_from,
        date_to=date_to,
    )
    return _page(rows, total, limit, offset)


@router.post(
    "/calls/complete",
    response_model=CompleteCallResult,
    tags=["scenarios"],
    responses=ERROR_RESPONSES,
    summary="Завершить звонок",
)
async def complete_call(payload: CompleteCall, conn: AsyncConnection = Depends(get_conn)) -> dict:
    """Фиксирует звонок, обновляет назначение и при interested создаёт сделку в одной транзакции."""
    return await operations.complete_call(conn, payload.model_dump())


@router.post(
    "/imports/contacts",
    response_model=ImportReport,
    tags=["scenarios"],
    responses=ERROR_RESPONSES,
    summary="Пакетная загрузка контактов",
)
async def import_contacts(
    conn: AsyncConnection = Depends(get_conn),
    file: UploadFile = File(...),
) -> dict:
    """CSV или JSON. Валидные строки сохраняются, ошибки пишутся в batch_import_errors."""
    raw = await file.read()
    if len(raw) > 5_000_000:
        from app.core.errors import ImportFileError

        raise ImportFileError("Файл больше 5 МБ")
    rows = parse_upload(file.filename or "upload.csv", raw)
    return await import_contact_rows(conn, rows, file.filename or "upload")


@router.get("/imports/{job_id}", response_model=ImportReport, tags=["scenarios"], responses=ERROR_RESPONSES)
async def read_import(job_id: int, conn: AsyncConnection = Depends(get_conn)) -> dict:
    job = await get_import_job(conn, job_id)
    if job is None:
        raise NotFoundError(f"Задача импорта {job_id} не найдена")
    return job


def _dt(value: datetime | None) -> datetime | None:
    return value


@router.get("/analytics/funnel", tags=["analytics"], responses=ERROR_RESPONSES)
async def funnel(
    conn: AsyncConnection = Depends(get_conn),
    campaign_id: int | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[dict]:
    """Воронка: назначено, дозвонились, интерес, сделки, сумма и конверсия."""
    return await operations.run_analytics(
        conn,
        "funnel",
        {"campaign_id": campaign_id, "date_from": _dt(date_from), "date_to": _dt(date_to)},
    )


@router.get("/analytics/operator-ranking", tags=["analytics"])
async def operator_ranking(
    conn: AsyncConnection = Depends(get_conn),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[dict]:
    """Рейтинг операторов: RANK, DENSE_RANK и доля выручки отдела."""
    return await operations.run_analytics(
        conn, "operator_ranking", {"date_from": date_from, "date_to": date_to}
    )


@router.get("/analytics/weekly-dynamics", tags=["analytics"])
async def weekly_dynamics(
    conn: AsyncConnection = Depends(get_conn),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[dict]:
    """Недельная динамика звонков и выручки, LAG и скользящее среднее 3 недель."""
    return await operations.run_analytics(
        conn, "weekly_dynamics", {"date_from": date_from, "date_to": date_to}
    )


@router.get("/analytics/forgotten-callbacks", tags=["analytics"])
async def forgotten_callbacks(
    conn: AsyncConnection = Depends(get_conn),
    older_than_hours: int = Query(24, ge=1, le=24 * 90),
) -> list[dict]:
    """Контакты с callback_requested, которым не перезвонили дольше заданного порога и которые не в DNC."""
    return await operations.run_analytics(
        conn, "forgotten_callbacks", {"older_than_hours": older_than_hours}
    )


@router.get("/analytics/script-effectiveness", tags=["analytics"])
async def script_effectiveness(
    conn: AsyncConnection = Depends(get_conn),
    campaign_id: int | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    min_calls: int = Query(1, ge=1),
) -> list[dict]:
    """Сравнение версий скриптов внутри кампаний."""
    return await operations.run_analytics(
        conn,
        "script_effectiveness",
        {
            "campaign_id": campaign_id,
            "date_from": date_from,
            "date_to": date_to,
            "min_calls": min_calls,
        },
    )


@router.get("/analytics/best-hours", tags=["analytics"])
async def best_hours(
    conn: AsyncConnection = Depends(get_conn),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    industry: str | None = None,
    min_calls: int = Query(1, ge=1),
) -> list[dict]:
    """Часы местного времени компании с наибольшей долей интереса."""
    return await operations.run_analytics(
        conn,
        "best_hours",
        {
            "date_from": date_from,
            "date_to": date_to,
            "industry": industry,
            "min_calls": min_calls,
        },
    )


@router.get("/analytics/top-operators-by-industry", tags=["analytics"])
async def top_operators(
    conn: AsyncConnection = Depends(get_conn),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[dict]:
    """Три сильнейших оператора в каждой индустрии."""
    return await operations.run_analytics(
        conn, "top_operators_by_industry", {"date_from": date_from, "date_to": date_to}
    )


@router.get("/analytics/attempt-cohorts", tags=["analytics"])
async def attempt_cohorts(
    conn: AsyncConnection = Depends(get_conn),
    campaign_id: int | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[dict]:
    """На какой по счёту попытке случается конверсия или отказ, с накопительным итогом."""
    return await operations.run_analytics(
        conn,
        "attempt_cohorts",
        {"campaign_id": campaign_id, "date_from": date_from, "date_to": date_to},
    )


@router.get("/analytics/active-queue", tags=["analytics"])
async def active_queue(
    conn: AsyncConnection = Depends(get_conn),
    campaign_id: int | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> list[dict]:
    """Представление v_active_call_queue."""
    return await operations.run_analytics(
        conn, "active_queue", {"campaign_id": campaign_id, "limit": limit}
    )


@router.get("/analytics/operator-daily-kpi", tags=["analytics"])
async def operator_daily_kpi(conn: AsyncConnection = Depends(get_conn)) -> list[dict]:
    """Представление v_operator_daily_kpi за текущие сутки UTC."""
    return await operations.run_analytics(conn, "operator_daily_kpi", {})


@router.get("/analytics/campaign-summary", tags=["analytics"])
async def campaign_summary(
    conn: AsyncConnection = Depends(get_conn),
    campaign_id: int | None = None,
) -> list[dict]:
    """Материализованная витрина эффективности кампаний."""
    return await operations.run_analytics(conn, "campaign_summary", {"campaign_id": campaign_id})


@router.get("/analytics/script-funnel-depth", tags=["analytics"])
async def script_funnel_depth(
    conn: AsyncConnection = Depends(get_conn),
    script_id: int | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[dict]:
    """Сколько звонков дошло до каждой глубины дерева и какая доля осталась."""
    return await operations.run_analytics(
        conn,
        "script_funnel_depth",
        {"script_id": script_id, "date_from": date_from, "date_to": date_to},
    )


@router.get("/analytics/script-dropoff", tags=["analytics"])
async def script_dropoff(
    conn: AsyncConnection = Depends(get_conn),
    script_id: int | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[dict]:
    """Узлы, на которых неуспешный звонок закончился сбросом или возражением."""
    return await operations.run_analytics(
        conn,
        "script_dropoff",
        {"script_id": script_id, "date_from": date_from, "date_to": date_to},
    )


@router.post("/analytics/campaign-summary/refresh", tags=["analytics"])
async def refresh_summary(conn: AsyncConnection = Depends(get_conn)) -> dict:
    """Обновляет витрину функцией владельца схемы. CONCURRENTLY доступен роли migrator вне транзакции."""
    await operations.refresh_campaign_summary(conn)
    return {"refreshed": True}
