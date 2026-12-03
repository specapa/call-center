"""Дерево скрипта, откат шага и точные числа глубины и отвала."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.repositories.common import fetch_all, fetch_one
from app.repositories.operations import run_analytics
from tests.factories import base_graph, make_script, stamp


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


async def _fails(conn, sqlstate: str, callback) -> None:
    with pytest.raises(psycopg.Error) as caught:
        async with conn.transaction():
            await callback()
    assert caught.value.sqlstate == sqlstate


async def _node(conn, script_id: int, parent_id: int | None, step_type: str, title: str) -> dict:
    row = await fetch_one(
        conn,
        """
        INSERT INTO script_nodes (script_id, parent_node_id, step_type, title, prompt_text)
        VALUES (%(script_id)s, %(parent_id)s, %(step_type)s, %(title)s, %(prompt)s)
        RETURNING id
        """,
        {
            "script_id": script_id,
            "parent_id": parent_id,
            "step_type": step_type,
            "title": title,
            "prompt": f"Текст шага «{title}».",
        },
    )
    assert row is not None
    return row


async def test_second_root_is_conflict(client, conn):
    graph = await base_graph(conn)
    await conn.commit()
    body = {
        "step_type": "greeting",
        "title": "Корень",
        "prompt_text": "Представиться и назвать причину звонка.",
    }
    first = await client.post(f"/api/v1/scripts/{graph.script['id']}/nodes", json=body)
    assert first.status_code == 201, first.text
    second = await client.post(f"/api/v1/scripts/{graph.script['id']}/nodes", json=body)
    assert second.status_code == 409
    assert second.json()["error"] == "23505"


async def test_parent_from_another_script_is_rejected(client, conn):
    graph = await base_graph(conn)
    other = await make_script(conn, graph.campaign["id"], version=2, active=False)
    await conn.commit()
    root = await client.post(
        f"/api/v1/scripts/{other['id']}/nodes",
        json={
            "step_type": "greeting",
            "title": "Чужой корень",
            "prompt_text": "Этот узел принадлежит другой версии скрипта.",
        },
    )
    assert root.status_code == 201, root.text
    child = await client.post(
        f"/api/v1/scripts/{graph.script['id']}/nodes",
        json={
            "parent_node_id": root.json()["id"],
            "step_type": "qualification",
            "title": "Чужой родитель",
            "prompt_text": "Родитель взят из другого скрипта.",
        },
    )
    assert child.status_code == 400
    assert child.json()["error"] == "P0001"


async def test_cycle_and_self_parent_are_rejected(conn):
    graph = await base_graph(conn)
    root = await _node(conn, graph.script["id"], None, "greeting", "Корень")
    middle = await _node(conn, graph.script["id"], root["id"], "qualification", "Середина")
    leaf = await _node(conn, graph.script["id"], middle["id"], "pitch", "Лист")

    async def close_cycle():
        await conn.execute(
            "UPDATE script_nodes SET parent_node_id = %(parent)s WHERE id = %(id)s",
            {"parent": leaf["id"], "id": root["id"]},
        )

    await _fails(conn, "P0001", close_cycle)

    async def self_parent():
        await conn.execute(
            "UPDATE script_nodes SET parent_node_id = id WHERE id = %(id)s",
            {"id": root["id"]},
        )

    await _fails(conn, "23514", self_parent)


async def test_bad_step_rolls_back_and_nine_arguments_still_work(conn):
    graph = await base_graph(conn, max_attempts_per_contact=5)
    own = await _node(conn, graph.script["id"], None, "greeting", "Свой")
    other_script = await make_script(conn, graph.campaign["id"], version=2, active=False)
    foreign = await _node(conn, other_script["id"], None, "greeting", "Чужой")
    started = stamp(12, 9)
    ended = started + timedelta(seconds=60)

    async def complete(node_id: int, reached, arguments: int):
        steps = Jsonb(
            [
                {
                    "node_id": node_id,
                    "step_order": 1,
                    "reached_at": reached.isoformat(),
                    "duration_sec": 10,
                    "client_reaction": "neutral",
                }
            ]
        )
        base = (
            graph.assignment["id"],
            graph.operator["id"],
            graph.script["id"],
            started,
            ended,
            "rejected",
            None,
            None,
            None,
        )
        if arguments == 9:
            await conn.execute(
                """
                SELECT * FROM fn_complete_call(
                    %s, %s, %s, %s, %s, %s::call_outcome, %s, %s, %s::deal_stage
                )
                """,
                base,
            )
            return
        await conn.execute(
            """
            SELECT * FROM fn_complete_call(
                %s, %s, %s, %s, %s, %s::call_outcome, %s, %s, %s::deal_stage, %s::jsonb
            )
            """,
            (*base, steps),
        )

    await _fails(conn, "P0001", lambda: complete(foreign["id"], started, 10))
    await _fails(conn, "P0001", lambda: complete(own["id"], started - timedelta(minutes=5), 10))
    calls = await fetch_one(conn, "SELECT COUNT(*) AS n FROM calls")
    attempts = await fetch_one(
        conn,
        "SELECT attempts_count FROM campaign_assignments WHERE id = %(id)s",
        {"id": graph.assignment["id"]},
    )
    assert calls is not None and calls["n"] == 0
    assert attempts is not None and attempts["attempts_count"] == 0

    later = stamp(12, 11)
    await conn.execute(
        """
        SELECT * FROM fn_complete_call(
            %s, %s, %s, %s, %s, %s::call_outcome, %s, %s, %s::deal_stage
        )
        """,
        (
            graph.assignment["id"],
            graph.operator["id"],
            graph.script["id"],
            later,
            later + timedelta(seconds=40),
            "no_answer",
            None,
            None,
            None,
        ),
    )
    silent = await fetch_one(conn, "SELECT COUNT(*) AS n FROM call_steps")
    assert silent is not None and silent["n"] == 0

    interested_at = stamp(12, 13)
    await conn.execute(
        """
        SELECT * FROM fn_complete_call(
            %s, %s, %s, %s, %s, %s::call_outcome, %s, %s, %s::deal_stage, %s::jsonb
        )
        """,
        (
            graph.assignment["id"],
            graph.operator["id"],
            graph.script["id"],
            interested_at,
            interested_at + timedelta(seconds=50),
            "interested",
            "пилот",
            Decimal("1000.00"),
            "qualified",
            Jsonb(
                [
                    {
                        "node_id": own["id"],
                        "step_order": 1,
                        "reached_at": interested_at.isoformat(),
                        "duration_sec": 50,
                        "client_reaction": "positive",
                    }
                ]
            ),
        ),
    )
    stored = await fetch_one(
        conn,
        """
        SELECT cs.client_reaction, d.amount
        FROM call_steps cs
        JOIN calls cl ON cl.id = cs.call_id
        JOIN deals d ON d.call_id = cl.id
        WHERE cl.outcome = 'interested'
        """,
    )
    assert stored is not None
    assert stored["client_reaction"] == "positive"
    assert money(stored["amount"]) == Decimal("1000.00")


async def test_funnel_depth_and_dropoff_match_the_control_set(conn, client):
    graph = await base_graph(conn, max_attempts_per_contact=5)
    script_id = graph.script["id"]
    greet = await _node(conn, script_id, None, "greeting", "Приветствие")
    qual = await _node(conn, script_id, greet["id"], "qualification", "Квалификация")
    pitch = await _node(conn, script_id, qual["id"], "pitch", "Презентация")
    close = await _node(conn, script_id, pitch["id"], "closing", "Закрытие")
    nodes = [greet, qual, pitch, close]

    async def add_call(hour: int, outcome: str, depth: int, reaction: str):
        started = stamp(10, hour)
        ended = started + timedelta(seconds=60)
        call = await fetch_one(
            conn,
            """
            INSERT INTO calls (
                assignment_id, operator_id, contact_id, script_id,
                started_at, ended_at, duration_sec, outcome
            )
            VALUES (
                %(assignment_id)s, %(operator_id)s, %(contact_id)s, %(script_id)s,
                %(started)s, %(ended)s, 60, %(outcome)s
            )
            RETURNING id
            """,
            {
                "assignment_id": graph.assignment["id"],
                "operator_id": graph.operator["id"],
                "contact_id": graph.contact["id"],
                "script_id": script_id,
                "started": started,
                "ended": ended,
                "outcome": outcome,
            },
        )
        assert call is not None
        for index in range(depth):
            reached = ended if index == depth - 1 else started + timedelta(seconds=15 * index)
            await conn.execute(
                """
                INSERT INTO call_steps (
                    call_id, node_id, step_order, reached_at, duration_sec, client_reaction
                )
                VALUES (%(call_id)s, %(node_id)s, %(step)s, %(reached)s, 15, %(reaction)s)
                """,
                {
                    "call_id": call["id"],
                    "node_id": nodes[index]["id"],
                    "step": index + 1,
                    "reached": reached,
                    "reaction": reaction if index == depth - 1 else "neutral",
                },
            )
        return call

    await add_call(9, "rejected", 2, "hangup")
    await add_call(11, "callback_requested", 3, "objection")
    await add_call(13, "no_answer", 0, "neutral")
    interested = await add_call(15, "interested", 4, "positive")
    await conn.execute(
        """
        INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount, stage)
        VALUES (%s, %s, %s, %s, 500, 'qualified')
        """,
        (interested["id"], graph.company["id"], graph.contact["id"], graph.operator["id"]),
    )

    params = {"script_id": script_id, "date_from": None, "date_to": None}
    funnel = await run_analytics(conn, "script_funnel_depth", params)
    assert [int(row["depth"]) for row in funnel] == [1, 2, 3, 4]
    assert [int(row["calls_reached"]) for row in funnel] == [3, 3, 2, 1]
    assert [money(row["retention_pct"]) for row in funnel] == [
        Decimal("100.00"),
        Decimal("100.00"),
        Decimal("66.67"),
        Decimal("33.33"),
    ]
    assert [money(row["interested_pct"]) for row in funnel] == [
        Decimal("33.33"),
        Decimal("33.33"),
        Decimal("50.00"),
        Decimal("100.00"),
    ]
    assert [int(row["deals_count"]) for row in funnel] == [1, 1, 1, 1]
    assert all(money(row["avg_max_depth"]) == Decimal("3.00") for row in funnel)

    dropoff = await run_analytics(conn, "script_dropoff", params)
    assert [(row["title"], int(row["calls_passed"]), money(row["dropoff_pct"])) for row in dropoff] == [
        ("Квалификация", 3, Decimal("33.33")),
        ("Презентация", 2, Decimal("50.00")),
    ]

    await conn.commit()
    response = await client.get("/api/v1/analytics/script-funnel-depth", params={"script_id": script_id})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert [row["calls_reached"] for row in payload] == [3, 3, 2, 1]
    assert abs(float(payload[2]["retention_pct"]) - 66.67) < 0.01
    dropped = await client.get("/api/v1/analytics/script-dropoff", params={"script_id": script_id})
    assert dropped.status_code == 200, dropped.text
    assert [row["title"] for row in dropped.json()] == ["Квалификация", "Презентация"]


async def test_tree_and_claim_expose_depth_and_path(client, conn):
    graph = await base_graph(conn)
    await conn.commit()
    script_id = graph.script["id"]
    chain = [
        ("greeting", "Приветствие", None),
        ("qualification", "Квалификация", "parent"),
        ("pitch", "Презентация", "parent"),
        ("closing", "Закрытие", "parent"),
        ("closing", "Подтверждение", "parent"),
    ]
    parent_id = None
    for step_type, title, parent in chain:
        created = await client.post(
            f"/api/v1/scripts/{script_id}/nodes",
            json={
                "parent_node_id": parent_id if parent else None,
                "step_type": step_type,
                "title": title,
                "prompt_text": f"Текст шага «{title}».",
            },
        )
        assert created.status_code == 201, created.text
        parent_id = created.json()["id"]

    tree = await client.get(f"/api/v1/scripts/{script_id}/tree")
    assert tree.status_code == 200, tree.text
    nodes = tree.json()["nodes"]
    assert [node["depth"] for node in nodes] == [1, 2, 3, 4, 5]
    assert nodes[-1]["path"] == "Приветствие > Квалификация > Презентация > Закрытие > Подтверждение"

    claimed = await client.post(
        f"/api/v1/campaigns/{graph.campaign['id']}/claim-next",
        json={"operator_id": graph.operator["id"], "lock_minutes": 10},
    )
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["nodes"][-1]["depth"] == 5
