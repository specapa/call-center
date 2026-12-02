-- Тяжёлые запросы бенчмарка. Параметры подставляет scripts/benchmark.py.
-- Имена секций читает загрузчик `-- name:`.

-- name: queue_next
SELECT ca.id
FROM campaign_assignments ca
JOIN contacts ct ON ct.id = ca.contact_id
JOIN campaigns c ON c.id = ca.campaign_id
WHERE ca.campaign_id = %(campaign_id)s
  AND ct.is_dnc = FALSE
  AND ca.attempts_count < c.max_attempts_per_contact
  AND (ca.locked_until IS NULL OR ca.locked_until <= now())
  AND (ca.next_call_at IS NULL OR ca.next_call_at <= now())
  AND ca.status IN ('new', 'callback')
ORDER BY ca.priority DESC, ca.next_call_at NULLS FIRST, ca.id
LIMIT 1

-- name: operator_calls
SELECT cl.outcome, COUNT(*) AS calls_count, AVG(cl.duration_sec) AS avg_duration
FROM calls cl
WHERE cl.operator_id = %(operator_id)s
  AND cl.started_at >= %(operator_date_from)s
  AND cl.started_at < %(operator_date_to)s
  AND cl.outcome::text = ANY(%(outcomes)s)
GROUP BY cl.outcome

-- name: contact_search
SELECT ct.id, ct.full_name, ct.phone, co.name AS company_name
FROM contacts ct
JOIN companies co ON co.id = ct.company_id
WHERE ct.full_name ILIKE %(name_pattern)s
   OR ct.phone ILIKE %(phone_pattern)s

-- name: industry_calls
SELECT co.industry, co.status, COUNT(cl.id) AS calls_count, AVG(cl.duration_sec) AS avg_duration
FROM companies co
JOIN contacts ct ON ct.company_id = co.id
JOIN calls cl ON cl.contact_id = ct.id
WHERE co.industry = %(industry)s
  AND co.status = %(status)s
  AND cl.started_at >= %(date_from)s
  AND cl.started_at < %(date_to)s
GROUP BY co.industry, co.status

-- name: script_funnel_depth
-- OFFSET 0 не даёт планировщику слить поиск в одно хеш-соединение со всей call_steps:
-- рекурсивная CTE оценивается слишком широко, и индекс узла тогда не используется.
WITH RECURSIVE tree AS (
    SELECT id, 1 AS depth
    FROM script_nodes
    WHERE script_id = %(script_id)s
      AND parent_node_id IS NULL
    UNION ALL
    SELECT n.id, tree.depth + 1
    FROM script_nodes n
    JOIN tree ON n.parent_node_id = tree.id
)
SELECT tree.depth, COUNT(cs.id) AS steps
FROM tree
JOIN LATERAL (
    SELECT id
    FROM call_steps
    WHERE node_id = tree.id
    OFFSET 0
) cs ON TRUE
GROUP BY tree.depth
ORDER BY tree.depth
