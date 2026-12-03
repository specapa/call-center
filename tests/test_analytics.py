"""Точные числа воронки, рейтингов, недель, скриптов, часов, когорт и очереди."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.repositories.common import fetch_all
from app.repositories.operations import run_analytics
from tests.analytics_world import DATE_FROM, DATE_TO, build_analytics_world

UTC = timezone.utc


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def whole(value) -> int:
    return int(value)


async def test_all_analytics_match_the_control_set(conn, client):
    world = await build_analytics_world(conn)
    await conn.execute("SET TIME ZONE 'UTC'")
    period = {"date_from": DATE_FROM, "date_to": DATE_TO}
    campaign_id = world["campaign"]["id"]

    funnel = await run_analytics(conn, "funnel", {"campaign_id": campaign_id, "date_from": None, "date_to": None})
    assert len(funnel) == 1
    row = funnel[0]
    assert whole(row["assigned_contacts"]) == 6
    assert whole(row["reached_contacts"]) == 6
    assert whole(row["interested_contacts"]) == 2
    assert whole(row["deals_created"]) == 2
    assert money(row["deals_amount"]) == Decimal("1500.00")
    assert money(row["conversion_pct"]) == Decimal("33.33")

    ranking = {
        row["operator_id"]: row
        for row in await run_analytics(conn, "operator_ranking", period)
    }
    anna, boris, vera = (operator["id"] for operator in world["operators"])
    assert whole(ranking[anna]["calls_count"]) == 3
    assert money(ranking[anna]["avg_duration_sec"]) == Decimal("63.33")
    assert whole(ranking[anna]["deals_count"]) == 1
    assert money(ranking[anna]["revenue"]) == Decimal("1000.00")
    assert money(ranking[anna]["conversion_pct"]) == Decimal("33.33")
    assert whole(ranking[anna]["rank_by_revenue"]) == 1
    assert whole(ranking[anna]["dense_rank_by_deals"]) == 1
    assert money(ranking[anna]["revenue_share_pct"]) == Decimal("66.67")

    assert whole(ranking[vera]["calls_count"]) == 2
    assert money(ranking[vera]["avg_duration_sec"]) == Decimal("55.00")
    assert money(ranking[vera]["revenue"]) == Decimal("500.00")
    assert money(ranking[vera]["conversion_pct"]) == Decimal("50.00")
    assert whole(ranking[vera]["rank_by_revenue"]) == 2
    assert whole(ranking[vera]["dense_rank_by_deals"]) == 1
    assert money(ranking[vera]["revenue_share_pct"]) == Decimal("33.33")

    assert whole(ranking[boris]["deals_count"]) == 0
    assert money(ranking[boris]["avg_duration_sec"]) == Decimal("52.50")
    assert whole(ranking[boris]["rank_by_revenue"]) == 3
    assert whole(ranking[boris]["dense_rank_by_deals"]) == 2
    assert money(ranking[boris]["revenue_share_pct"]) == Decimal("0.00")
    assert money(ranking[anna]["department_revenue"]) == Decimal("1500.00")

    weeks = await run_analytics(conn, "weekly_dynamics", period)
    assert [item["week_start"] for item in weeks] == [
        datetime(2026, 1, 5, tzinfo=UTC),
        datetime(2026, 1, 12, tzinfo=UTC),
        datetime(2026, 1, 19, tzinfo=UTC),
    ]
    assert [whole(item["calls_count"]) for item in weeks] == [3, 3, 1]
    assert [money(item["revenue"]) for item in weeks] == [
        Decimal("1000.00"),
        Decimal("500.00"),
        Decimal("0.00"),
    ]
    assert [whole(item["calls_delta"]) for item in weeks] == [3, 0, -2]
    assert [money(item["revenue_delta"]) for item in weeks] == [
        Decimal("1000.00"),
        Decimal("-500.00"),
        Decimal("-500.00"),
    ]
    assert [money(item["calls_moving_avg_3w"]) for item in weeks] == [
        Decimal("3.00"),
        Decimal("3.00"),
        Decimal("2.33"),
    ]
    assert [money(item["revenue_moving_avg_3w"]) for item in weeks] == [
        Decimal("1000.00"),
        Decimal("750.00"),
        Decimal("500.00"),
    ]

    forgotten = await run_analytics(conn, "forgotten_callbacks", {"older_than_hours": 24})
    assert [item["full_name"] for item in forgotten] == ["Мария Соколова"]

    scripts = await run_analytics(
        conn,
        "script_effectiveness",
        {"campaign_id": campaign_id, "date_from": DATE_FROM, "date_to": DATE_TO, "min_calls": 1},
    )
    by_version = {row["version"]: row for row in scripts}
    assert whole(by_version[1]["calls_count"]) == 2
    assert whole(by_version[1]["interested_count"]) == 0
    assert money(by_version[1]["interest_pct"]) == Decimal("0.00")
    assert whole(by_version[2]["calls_count"]) == 5
    assert whole(by_version[2]["interested_count"]) == 2
    assert money(by_version[2]["interest_pct"]) == Decimal("40.00")

    hours = {
        row["local_hour"]: row
        for row in await run_analytics(
            conn,
            "best_hours",
            {"date_from": DATE_FROM, "date_to": DATE_TO, "industry": None, "min_calls": 1},
        )
    }
    assert whole(hours[9]["calls_count"]) == 2 and whole(hours[9]["interested_count"]) == 0
    assert whole(hours[10]["calls_count"]) == 1
    assert whole(hours[11]["calls_count"]) == 1 and money(hours[11]["interest_pct"]) == Decimal("100.00")
    assert whole(hours[12]["calls_count"]) == 2 and money(hours[12]["interest_pct"]) == Decimal("50.00")
    assert whole(hours[13]["calls_count"]) == 1

    leaders = await run_analytics(conn, "top_operators_by_industry", period)
    by_industry = {}
    for item in leaders:
        by_industry.setdefault(item["industry"], []).append(item)
    assert [row["operator_id"] for row in by_industry["IT"]] == [anna]
    assert money(by_industry["IT"][0]["won_amount"]) == Decimal("1000.00")
    assert [row["operator_id"] for row in by_industry["Finance"]] == [vera, boris]
    assert money(by_industry["Finance"][0]["won_amount"]) == Decimal("500.00")

    cohorts = await run_analytics(
        conn,
        "attempt_cohorts",
        {"campaign_id": campaign_id, "date_from": DATE_FROM, "date_to": DATE_TO},
    )
    assert [(whole(row["attempt_num"]), whole(row["calls_count"]), whole(row["conversions"]), whole(row["refusals"])) for row in cohorts] == [
        (1, 5, 0, 1),
        (2, 2, 2, 0),
    ]
    assert [whole(row["cumulative_calls"]) for row in cohorts] == [5, 7]
    assert [whole(row["cumulative_conversions"]) for row in cohorts] == [0, 2]

    queue = await fetch_all(
        conn,
        "SELECT assignment_id FROM v_active_call_queue WHERE campaign_id = %(id)s ORDER BY assignment_id",
        {"id": campaign_id},
    )
    assert [row["assignment_id"] for row in queue] == sorted(
        [world["assignments"]["maria"]["id"], world["assignments"]["petr"]["id"]]
    )

    summary = await run_analytics(conn, "campaign_summary", {"campaign_id": campaign_id})
    assert whole(summary[0]["calls_made"]) == 8
    assert whole(summary[0]["deals_created"]) == 2
    assert money(summary[0]["deals_amount"]) == Decimal("1500.00")
    assert money(summary[0]["conversion_pct"]) == Decimal("33.33")

    kpi = await fetch_all(conn, "SELECT operator_id, daily_call_quota, calls_today FROM v_operator_daily_kpi")
    quotas = {row["operator_id"]: row for row in kpi}
    assert all(row["daily_call_quota"] == 10 for row in quotas.values())
    manual = await fetch_all(
        conn,
        """
        SELECT o.id AS operator_id, COUNT(cl.id)::int AS calls_today
        FROM operators o
        LEFT JOIN calls cl
          ON cl.operator_id = o.id
         AND cl.started_at >= date_trunc('day', now())
         AND cl.started_at < date_trunc('day', now()) + INTERVAL '1 day'
        GROUP BY o.id
        """,
    )
    for row in manual:
        assert quotas[row["operator_id"]]["calls_today"] == row["calls_today"]

    response = await client.get("/api/v1/analytics/funnel", params={"campaign_id": campaign_id})
    assert response.status_code == 200
    payload = response.json()
    assert payload[0]["assigned_contacts"] == 6
    assert abs(float(payload[0]["conversion_pct"]) - 33.33) < 0.001
    for path in (
        "/api/v1/analytics/operator-ranking",
        "/api/v1/analytics/weekly-dynamics",
        "/api/v1/analytics/forgotten-callbacks",
        "/api/v1/analytics/script-effectiveness",
        "/api/v1/analytics/best-hours",
        "/api/v1/analytics/top-operators-by-industry",
        "/api/v1/analytics/attempt-cohorts",
        "/api/v1/analytics/active-queue",
        "/api/v1/analytics/operator-daily-kpi",
        "/api/v1/analytics/campaign-summary",
        "/api/v1/analytics/script-funnel-depth",
        "/api/v1/analytics/script-dropoff",
    ):
        assert (await client.get(path)).status_code == 200
