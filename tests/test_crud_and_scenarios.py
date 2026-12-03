"""CRUD, пагинация, импорт и сквозные сценарии очереди."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

UTC = timezone.utc

CSV = """inn,company_name,industry,region,contact_name,phone
5011000001,Импорт Север,IT,Москва,Анна Иванова,+74951000001
5011000001,Импорт Север,IT,Москва,Илья Петров,+74951000002
5011000099,,, ,Без компании,+74951000003
5011000002,Битый,IT,Москва,Ольга Сидорова,12345
5011000003,Пустое,IT,Москва, ,+74951000004
5011000004,Дубль,IT,Москва,Пётр Козлов,+74951000001
"""


async def test_operator_pagination_and_duplicate_email(client):
    first = await client.post(
        "/api/v1/operators",
        json={
            "full_name": "Анна Смирнова",
            "email": "anna@coldcall.io",
            "role": "senior",
            "daily_call_quota": 40,
            "hired_at": "2024-03-01",
            "sip_extension": "4101",
            "work_shift": "day",
            "timezone": "Europe/Moscow",
            "max_concurrent_locks": 2,
        },
    )
    assert first.status_code == 201, first.text
    second = await client.post(
        "/api/v1/operators",
        json={
            "full_name": "Борис Орлов",
            "email": "boris@coldcall.io",
            "role": "junior",
            "daily_call_quota": 30,
            "hired_at": "2024-04-01",
            "sip_extension": "4102",
            "timezone": "UTC",
        },
    )
    assert second.status_code == 201, second.text
    duplicate = await client.post(
        "/api/v1/operators",
        json={
            "full_name": "Другая Анна",
            "email": "anna@coldcall.io",
            "hired_at": "2024-03-01",
            "sip_extension": "4103",
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"] == "23505"

    page = await client.get(
        "/api/v1/operators",
        params={"limit": 1, "offset": 0, "sort_by": "full_name", "sort_dir": "asc", "role": "senior"},
    )
    assert page.status_code == 200
    body = page.json()
    assert body["total"] == 1
    assert body["limit"] == 1
    assert body["items"][0]["email"] == "anna@coldcall.io"
    assert body["items"][0]["sip_extension"] == "4101"


async def test_queue_claim_and_conversion(client):
    operator = await client.post(
        "/api/v1/operators",
        json={
            "full_name": "Вера Кузнецова",
            "email": "vera@coldcall.io",
            "role": "supervisor",
            "hired_at": "2023-05-01",
            "sip_extension": "4201",
            "max_concurrent_locks": 2,
        },
    )
    assert operator.status_code == 201, operator.text
    operator_id = operator.json()["id"]
    company = await client.post(
        "/api/v1/companies",
        json={"inn": "7702000001", "name": "Вектор", "industry": "IT", "region": "Москва", "status": "prospect"},
    )
    assert company.status_code == 201, company.text
    good = await client.post(
        "/api/v1/contacts",
        json={"company_id": company.json()["id"], "full_name": "Иван Петров", "phone": "+74952000001"},
    )
    assert good.status_code == 201, good.text
    blocked = await client.post(
        "/api/v1/contacts",
        json={
            "company_id": company.json()["id"],
            "full_name": "Отказник",
            "phone": "+74952000002",
            "is_dnc": True,
            "dnc_reason": "не звонить",
        },
    )
    assert blocked.status_code == 201, blocked.text
    bad_phone = await client.post(
        "/api/v1/contacts",
        json={"company_id": company.json()["id"], "full_name": "Кривой", "phone": "123"},
    )
    assert bad_phone.status_code == 422

    campaign = await client.post(
        "/api/v1/campaigns",
        json={
            "name": "Весенний обзвон",
            "start_date": "2026-05-01",
            "status": "active",
            "max_attempts_per_contact": 4,
            "target_conversions": 2,
        },
    )
    assert campaign.status_code == 201, campaign.text
    campaign_id = campaign.json()["id"]
    script = await client.post(
        "/api/v1/scripts",
        json={
            "campaign_id": campaign_id,
            "title": "Основной",
            "body": "Представиться, спросить о текущем поставщике и зафиксировать интерес.",
            "is_active": True,
        },
    )
    assert script.status_code == 201, script.text
    tag = await client.post("/api/v1/tags", json={"name": "hot-lead", "category": "priority"})
    assert tag.status_code == 201
    assert (
        await client.post(f"/api/v1/contacts/{good.json()['id']}/tags/{tag.json()['id']}")
    ).status_code == 204

    populated = await client.post(
        f"/api/v1/campaigns/{campaign_id}/populate",
        json={"industry": "IT", "tag_ids": [tag.json()["id"]], "priority": 80},
    )
    assert populated.status_code == 200, populated.text
    assert populated.json()["inserted"] == 1

    claimed = await client.post(
        f"/api/v1/campaigns/{campaign_id}/claim-next",
        json={"operator_id": operator_id, "lock_minutes": 15},
    )
    assert claimed.status_code == 200, claimed.text
    lead = claimed.json()
    assert lead["phone"] == "+74952000001"
    assert lead["script_title"] == "Основной"
    assert lead["attempts_count"] == 0
    assert lead["nodes"] == []

    started = datetime(2026, 6, 2, 9, 0, tzinfo=UTC)
    completed = await client.post(
        "/api/v1/calls/complete",
        json={
            "assignment_id": lead["assignment_id"],
            "operator_id": operator_id,
            "script_id": lead["script_id"],
            "started_at": started.isoformat(),
            "ended_at": (started + timedelta(seconds=95)).isoformat(),
            "outcome": "interested",
            "notes": "готов обсуждать пилот",
            "deal_amount": "180000.00",
            "deal_stage": "qualified",
            "quality_rating": 5,
        },
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["assignment_status"] == "converted"
    assert completed.json()["deal_id"] is not None

    deals = await client.get("/api/v1/deals", params={"company_id": company.json()["id"]})
    assert deals.status_code == 200
    assert deals.json()["total"] == 1
    assert float(deals.json()["items"][0]["amount"]) == 180000

    removed = await client.delete(f"/api/v1/companies/{company.json()['id']}")
    assert removed.status_code == 409


async def test_contact_import_keeps_valid_rows(client):
    response = await client.post(
        "/api/v1/imports/contacts",
        files={"file": ("contacts.csv", CSV, "text/csv")},
    )
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["total_rows"] == 6
    assert report["inserted_rows"] == 2
    assert report["error_rows"] == 4
    reasons = {item["error_reason"] for item in report["errors"]}
    assert "несуществующий ИНН" in reasons
    assert "битый телефон" in reasons
    assert "пустое имя" in reasons
    assert "дубликат телефона" in reasons

    stored = await client.get(f"/api/v1/imports/{report['job_id']}")
    assert stored.status_code == 200
    assert stored.json()["inserted_rows"] == 2
    contacts = await client.get("/api/v1/contacts", params={"limit": 20})
    assert contacts.json()["total"] == 2
