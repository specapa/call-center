"""Общий шаблон дерева скрипта для демо-набора и нагрузочного набора.

Девять узлов, максимальная глубина 5: приветствие, квалификация,
презентация или возражение, закрытие или отказ, подтверждение.
"""

from __future__ import annotations

from datetime import datetime, timedelta

NODES = [
    (
        "greet",
        None,
        "greeting",
        "Приветствие",
        "Представиться, назвать компанию и причину звонка.",
        0,
        False,
    ),
    (
        "qual",
        "greet",
        "qualification",
        "Квалификация",
        "Уточнить роль собеседника и есть ли задача, которую мы закрываем.",
        0,
        False,
    ),
    (
        "pitch",
        "qual",
        "pitch",
        "Презентация",
        "Коротко описать результат и спросить, насколько это похоже на их ситуацию.",
        0,
        False,
    ),
    (
        "early",
        "qual",
        "rejection",
        "Ранний отказ",
        "Зафиксировать отказ до презентации и вежливо завершить разговор.",
        1,
        True,
    ),
    (
        "obj",
        "qual",
        "objection_handling",
        "Возражение",
        "Принять возражение и уточнить, что именно мешает продолжить.",
        2,
        False,
    ),
    (
        "close",
        "pitch",
        "closing",
        "Закрытие",
        "Предложить конкретный следующий шаг и согласовать время.",
        0,
        False,
    ),
    (
        "proof",
        "pitch",
        "objection_handling",
        "Доказательство",
        "Ответить на сомнение примером и вернуться к вопросу о следующем шаге.",
        1,
        False,
    ),
    (
        "reject",
        "obj",
        "rejection",
        "Отказ",
        "Поблагодарить и завершить разговор, если интерес не появился.",
        0,
        True,
    ),
    (
        "confirm",
        "close",
        "closing",
        "Подтверждение",
        "Повторить договорённость и завершить звонок.",
        0,
        True,
    ),
]

INTERESTED_PATH = ["greet", "qual", "pitch", "close", "confirm"]
LONG_PATH = ["greet", "qual", "pitch", "proof", "close", "confirm"]
SILENT = {"no_answer", "busy", "voicemail"}


def plan(outcome: str, salt: int) -> tuple[list[str], str]:
    """Путь демо-звонка. Тишина без разговора не оставляет шагов."""
    if outcome in SILENT:
        return [], "neutral"
    if outcome == "interested":
        return list(INTERESTED_PATH), "positive"
    if outcome == "callback_requested":
        options = [
            ["greet", "qual"],
            ["greet", "qual", "pitch"],
            ["greet", "qual", "pitch", "proof"],
        ]
        return options[salt % 3], "objection"
    options = [
        ["greet"],
        ["greet", "qual"],
        ["greet", "qual", "pitch"],
    ]
    return options[salt % 3], "hangup"


def path_keys(outcome: str, count: int) -> list[str]:
    source = INTERESTED_PATH if outcome == "interested" else LONG_PATH
    return source[:count]


def step_times(started: datetime, duration: int, count: int) -> list[tuple[datetime, int]]:
    """Точки внутри [started_at, ended_at]. Последний шаг заканчивается вместе со звонком."""
    ended = started + timedelta(seconds=duration)
    points: list[tuple[datetime, int]] = []
    for step in range(1, count + 1):
        if duration <= 0:
            points.append((started, 0))
            continue
        offset = (duration * (step - 1)) // count
        if step == count:
            points.append((ended, duration - offset))
        else:
            next_offset = (duration * step) // count
            points.append((started + timedelta(seconds=offset), next_offset - offset))
    return points


def row_id(row) -> int:
    if row is None:
        raise RuntimeError("INSERT script_nodes не вернул id")
    if isinstance(row, dict):
        return int(row["id"])
    return int(row[0])


def insert_tree(conn, script_id: int) -> dict[str, int]:
    local: dict[str, int] = {}
    for key, parent, step_type, title, prompt, sort_order, terminal in NODES:
        parent_id = None if parent is None else local[parent]
        row = conn.execute(
            """
            INSERT INTO script_nodes (
                script_id, parent_node_id, step_type, title, prompt_text, sort_order, is_terminal
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (script_id, parent_id, step_type, title, prompt, sort_order, terminal),
        ).fetchone()
        local[key] = row_id(row)
    return local


def write_steps(conn, call_id: int, nodes: dict[str, int], keys: list[str], reaction: str, started: datetime, duration: int) -> None:
    times = step_times(started, duration, len(keys))
    for index, key in enumerate(keys):
        reached, step_duration = times[index]
        conn.execute(
            """
            INSERT INTO call_steps (call_id, node_id, step_order, reached_at, duration_sec, client_reaction)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                call_id,
                nodes[key],
                index + 1,
                reached,
                step_duration,
                reaction if index == len(keys) - 1 else "neutral",
            ),
        )
