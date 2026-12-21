-- Аналитическая поверхность ColdCall CRM.
-- Представления ниже создаются миграцией 001 (sql/schema.sql) и повторены здесь,
-- чтобы файл был самодостаточным описанием аналитики.
-- Запросы с маркером `-- name:` выполняет API /api/v1/analytics.

CREATE OR REPLACE VIEW v_active_call_queue AS
SELECT
    ca.id AS assignment_id,
    ca.campaign_id,
    c.name AS campaign_name,
    ca.contact_id,
    ct.full_name AS contact_name,
    ct.phone,
    ct.company_id,
    co.name AS company_name,
    co.industry,
    co.timezone AS company_timezone,
    ca.assigned_operator_id,
    ca.status,
    ca.priority,
    ca.attempts_count,
    c.max_attempts_per_contact,
    ca.next_call_at,
    ca.locked_until
FROM campaign_assignments ca
JOIN campaigns c ON c.id = ca.campaign_id
JOIN contacts ct ON ct.id = ca.contact_id
JOIN companies co ON co.id = ct.company_id
WHERE c.status = 'active'
  AND ct.is_dnc = FALSE
  AND ca.attempts_count < c.max_attempts_per_contact
  AND (ca.locked_until IS NULL OR ca.locked_until <= now())
  AND (ca.next_call_at IS NULL OR ca.next_call_at <= now())
  AND (
      ca.status IN ('new', 'callback')
      OR (ca.status = 'in_progress' AND (ca.locked_until IS NULL OR ca.locked_until <= now()))
  );

CREATE OR REPLACE VIEW v_operator_daily_kpi AS
SELECT
    o.id AS operator_id,
    o.full_name,
    o.role::TEXT AS role,
    o.daily_call_quota,
    COUNT(cl.id)::INTEGER AS calls_today,
    GREATEST(o.daily_call_quota - COUNT(cl.id)::INTEGER, 0) AS remaining_quota,
    ROUND(100.0 * COUNT(cl.id) / NULLIF(o.daily_call_quota, 0), 2) AS quota_pct,
    COUNT(cl.id) FILTER (WHERE cl.outcome = 'interested')::INTEGER AS interested_today
FROM operators o
LEFT JOIN calls cl
    ON cl.operator_id = o.id
   AND cl.started_at >= date_trunc('day', now())
   AND cl.started_at < date_trunc('day', now()) + INTERVAL '1 day'
WHERE o.is_active = TRUE
GROUP BY o.id, o.full_name, o.role, o.daily_call_quota;

-- Витрина создаётся в миграции вместе с уникальным индексом campaign_id.
-- Повторное создание здесь не выполняется: MATERIALIZED VIEW нельзя заменить через OR REPLACE.

-- name: funnel
WITH campaign_scope AS (
    SELECT c.id, c.name, c.status
    FROM campaigns c
    WHERE %(campaign_id)s::bigint IS NULL OR c.id = %(campaign_id)s::bigint
),
assigned AS (
    SELECT ca.campaign_id, COUNT(*)::INTEGER AS assigned_contacts
    FROM campaign_assignments ca
    JOIN campaign_scope cs ON cs.id = ca.campaign_id
    GROUP BY ca.campaign_id
),
call_stats AS (
    SELECT
        ca.campaign_id,
        COUNT(DISTINCT ca.contact_id) FILTER (
            WHERE cl.outcome IN (
                'rejected', 'callback_requested', 'interested', 'wrong_number', 'dnc_request'
            )
        )::INTEGER AS reached_contacts,
        COUNT(DISTINCT ca.contact_id) FILTER (
            WHERE cl.outcome = 'interested'
        )::INTEGER AS interested_contacts
    FROM campaign_assignments ca
    JOIN campaign_scope cs ON cs.id = ca.campaign_id
    LEFT JOIN calls cl ON cl.assignment_id = ca.id
        AND (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
        AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
    GROUP BY ca.campaign_id
),
deal_stats AS (
    SELECT
        ca.campaign_id,
        COUNT(d.id)::INTEGER AS deals_created,
        COALESCE(SUM(d.amount), 0)::NUMERIC(14, 2) AS deals_amount
    FROM campaign_assignments ca
    JOIN campaign_scope cs ON cs.id = ca.campaign_id
    LEFT JOIN calls cl ON cl.assignment_id = ca.id
        AND (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
        AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
    LEFT JOIN deals d ON d.call_id = cl.id
    GROUP BY ca.campaign_id
)
SELECT
    cs.id AS campaign_id,
    cs.name AS campaign_name,
    cs.status::TEXT AS status,
    COALESCE(a.assigned_contacts, 0) AS assigned_contacts,
    COALESCE(cstat.reached_contacts, 0) AS reached_contacts,
    COALESCE(cstat.interested_contacts, 0) AS interested_contacts,
    COALESCE(ds.deals_created, 0) AS deals_created,
    COALESCE(ds.deals_amount, 0)::NUMERIC(14, 2) AS deals_amount,
    ROUND(
        100.0 * COALESCE(ds.deals_created, 0) / NULLIF(a.assigned_contacts, 0),
        2
    ) AS conversion_pct
FROM campaign_scope cs
LEFT JOIN assigned a ON a.campaign_id = cs.id
LEFT JOIN call_stats cstat ON cstat.campaign_id = cs.id
LEFT JOIN deal_stats ds ON ds.campaign_id = cs.id
ORDER BY cs.id

-- name: operator_ranking
WITH stats AS (
    SELECT
        o.id AS operator_id,
        o.full_name,
        o.role::TEXT AS role,
        COUNT(cl.id)::INTEGER AS calls_count,
        ROUND(COALESCE(AVG(cl.duration_sec), 0), 2) AS avg_duration_sec,
        COUNT(d.id)::INTEGER AS deals_count,
        COALESCE(SUM(d.amount), 0)::NUMERIC(14, 2) AS revenue
    FROM operators o
    LEFT JOIN calls cl
        ON cl.operator_id = o.id
       AND (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
       AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
    LEFT JOIN deals d ON d.call_id = cl.id
    GROUP BY o.id, o.full_name, o.role
)
SELECT
    operator_id,
    full_name,
    role,
    calls_count,
    avg_duration_sec,
    deals_count,
    revenue,
    ROUND(100.0 * deals_count / NULLIF(calls_count, 0), 2) AS conversion_pct,
    RANK() OVER (ORDER BY revenue DESC, deals_count DESC, operator_id) AS rank_by_revenue,
    DENSE_RANK() OVER (ORDER BY deals_count DESC) AS dense_rank_by_deals,
    SUM(revenue) OVER () AS department_revenue,
    ROUND(100.0 * revenue / NULLIF(SUM(revenue) OVER (), 0), 2) AS revenue_share_pct
FROM stats
ORDER BY rank_by_revenue, operator_id

-- name: weekly_dynamics
WITH weeks AS (
    SELECT
        date_trunc('week', cl.started_at) AS week_start,
        COUNT(cl.id)::INTEGER AS calls_count,
        COALESCE(SUM(d.amount), 0)::NUMERIC(14, 2) AS revenue
    FROM calls cl
    LEFT JOIN deals d ON d.call_id = cl.id
    WHERE (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
      AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
    GROUP BY date_trunc('week', cl.started_at)
),
ordered AS (
    SELECT
        week_start,
        calls_count,
        revenue,
        LAG(calls_count) OVER (ORDER BY week_start) AS prev_calls,
        LAG(revenue) OVER (ORDER BY week_start) AS prev_revenue,
        AVG(calls_count) OVER (
            ORDER BY week_start
            ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
        ) AS calls_ma_3,
        AVG(revenue) OVER (
            ORDER BY week_start
            ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
        ) AS revenue_ma_3
    FROM weeks
)
SELECT
    week_start,
    calls_count,
    revenue,
    calls_count - COALESCE(prev_calls, 0) AS calls_delta,
    revenue - COALESCE(prev_revenue, 0) AS revenue_delta,
    ROUND(calls_ma_3, 2) AS calls_moving_avg_3w,
    ROUND(revenue_ma_3, 2) AS revenue_moving_avg_3w
FROM ordered
ORDER BY week_start

-- name: forgotten_callbacks
SELECT
    ct.id AS contact_id,
    ct.full_name,
    ct.phone,
    co.id AS company_id,
    co.name AS company_name,
    pending.ended_at AS callback_requested_at,
    ROUND(EXTRACT(EPOCH FROM (now() - pending.ended_at)) / 3600.0, 2) AS hours_since_callback
FROM contacts ct
JOIN companies co ON co.id = ct.company_id
JOIN LATERAL (
    SELECT cl.ended_at
    FROM calls cl
    WHERE cl.contact_id = ct.id
      AND cl.outcome = 'callback_requested'
      AND NOT EXISTS (
          SELECT 1
          FROM calls later
          WHERE later.contact_id = ct.id
            AND later.started_at > cl.ended_at
      )
    ORDER BY cl.ended_at DESC
    LIMIT 1
) pending ON TRUE
WHERE ct.is_dnc = FALSE
  AND EXISTS (
      SELECT 1
      FROM calls cl
      WHERE cl.contact_id = ct.id
        AND cl.outcome = 'callback_requested'
        AND cl.ended_at < now() - make_interval(hours => %(older_than_hours)s::integer)
        AND NOT EXISTS (
            SELECT 1
            FROM calls later
            WHERE later.contact_id = ct.id
              AND later.started_at > cl.ended_at
        )
  )
ORDER BY callback_requested_at

-- name: script_effectiveness
SELECT
    c.id AS campaign_id,
    c.name AS campaign_name,
    s.id AS script_id,
    s.version,
    s.title,
    s.is_active,
    COUNT(cl.id)::INTEGER AS calls_count,
    COUNT(cl.id) FILTER (WHERE cl.outcome = 'interested')::INTEGER AS interested_count,
    ROUND(
        100.0 * COUNT(cl.id) FILTER (WHERE cl.outcome = 'interested') / NULLIF(COUNT(cl.id), 0),
        2
    ) AS interest_pct
FROM scripts s
JOIN campaigns c ON c.id = s.campaign_id
JOIN calls cl ON cl.script_id = s.id
WHERE (%(campaign_id)s::bigint IS NULL OR c.id = %(campaign_id)s::bigint)
  AND (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
  AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
GROUP BY c.id, c.name, s.id, s.version, s.title, s.is_active
HAVING COUNT(cl.id) >= %(min_calls)s::integer
ORDER BY c.id, interest_pct DESC NULLS LAST, s.version

-- name: best_hours
SELECT
    co.timezone,
    EXTRACT(HOUR FROM cl.started_at AT TIME ZONE co.timezone)::INTEGER AS local_hour,
    COUNT(*)::INTEGER AS calls_count,
    COUNT(*) FILTER (WHERE cl.outcome = 'interested')::INTEGER AS interested_count,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE cl.outcome = 'interested') / NULLIF(COUNT(*), 0),
        2
    ) AS interest_pct
FROM calls cl
JOIN contacts ct ON ct.id = cl.contact_id
JOIN companies co ON co.id = ct.company_id
WHERE (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
  AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
  AND (%(industry)s::text IS NULL OR co.industry = %(industry)s::text)
GROUP BY co.timezone, EXTRACT(HOUR FROM cl.started_at AT TIME ZONE co.timezone)
HAVING COUNT(*) >= %(min_calls)s::integer
ORDER BY interest_pct DESC, calls_count DESC, local_hour

-- name: top_operators_by_industry
WITH stats AS (
    SELECT
        co.industry,
        o.id AS operator_id,
        o.full_name,
        COUNT(DISTINCT d.id)::INTEGER AS deals_count,
        COALESCE(SUM(d.amount) FILTER (WHERE d.stage = 'won'), 0)::NUMERIC(14, 2) AS won_amount,
        COUNT(cl.id) FILTER (WHERE cl.outcome = 'interested')::INTEGER AS interested_calls
    FROM calls cl
    JOIN operators o ON o.id = cl.operator_id
    JOIN contacts ct ON ct.id = cl.contact_id
    JOIN companies co ON co.id = ct.company_id
    LEFT JOIN deals d ON d.call_id = cl.id
    WHERE (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
      AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
    GROUP BY co.industry, o.id, o.full_name
),
ranked AS (
    SELECT
        stats.*,
        ROW_NUMBER() OVER (
            PARTITION BY industry
            ORDER BY won_amount DESC, deals_count DESC, interested_calls DESC, operator_id
        ) AS rn
    FROM stats
)
SELECT
    industry,
    rn,
    operator_id,
    full_name,
    deals_count,
    won_amount,
    interested_calls
FROM ranked
WHERE rn <= 3
ORDER BY industry, rn

-- name: attempt_cohorts
WITH numbered AS (
    SELECT
        cl.id,
        cl.outcome,
        ROW_NUMBER() OVER (
            PARTITION BY cl.assignment_id
            ORDER BY cl.started_at, cl.id
        ) AS attempt_num
    FROM calls cl
    JOIN campaign_assignments ca ON ca.id = cl.assignment_id
    WHERE (%(campaign_id)s::bigint IS NULL OR ca.campaign_id = %(campaign_id)s::bigint)
      AND (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
      AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
),
grouped AS (
    SELECT
        attempt_num,
        COUNT(*)::INTEGER AS calls_count,
        COUNT(*) FILTER (WHERE outcome = 'interested')::INTEGER AS conversions,
        COUNT(*) FILTER (
            WHERE outcome IN ('rejected', 'dnc_request', 'wrong_number')
        )::INTEGER AS refusals
    FROM numbered
    GROUP BY attempt_num
)
SELECT
    attempt_num,
    calls_count,
    conversions,
    refusals,
    SUM(calls_count) OVER (ORDER BY attempt_num) AS cumulative_calls,
    SUM(conversions) OVER (ORDER BY attempt_num) AS cumulative_conversions
FROM grouped
ORDER BY attempt_num

-- name: active_queue
SELECT *
FROM v_active_call_queue
WHERE (%(campaign_id)s::bigint IS NULL OR campaign_id = %(campaign_id)s::bigint)
ORDER BY priority DESC, next_call_at NULLS FIRST, assignment_id
LIMIT %(limit)s::integer

-- name: operator_daily_kpi
SELECT *
FROM v_operator_daily_kpi
ORDER BY quota_pct DESC NULLS LAST, operator_id

-- name: campaign_summary
SELECT *
FROM mv_campaign_performance_summary
WHERE (%(campaign_id)s::bigint IS NULL OR campaign_id = %(campaign_id)s::bigint)
ORDER BY campaign_id

-- name: script_funnel_depth
WITH RECURSIVE tree AS (
    SELECT
        id,
        script_id,
        1 AS depth
    FROM script_nodes
    WHERE parent_node_id IS NULL
      AND (%(script_id)s::bigint IS NULL OR script_id = %(script_id)s::bigint)
    UNION ALL
    SELECT
        n.id,
        n.script_id,
        t.depth + 1
    FROM script_nodes n
    JOIN tree t ON n.parent_node_id = t.id
),
call_depth AS (
    SELECT
        cl.id AS call_id,
        cl.script_id,
        cl.outcome::text AS outcome,
        MAX(t.depth) AS max_depth
    FROM calls cl
    JOIN call_steps cs ON cs.call_id = cl.id
    JOIN tree t ON t.id = cs.node_id
    WHERE (%(script_id)s::bigint IS NULL OR cl.script_id = %(script_id)s::bigint)
      AND (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
      AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
    GROUP BY cl.id, cl.script_id, cl.outcome
),
levels AS (
    SELECT DISTINCT script_id, depth
    FROM tree
),
reached AS (
    SELECT
        lv.script_id,
        lv.depth,
        COUNT(cd.call_id) FILTER (WHERE cd.max_depth >= lv.depth) AS calls_reached,
        COUNT(cd.call_id) FILTER (
            WHERE cd.max_depth >= lv.depth AND cd.outcome = 'interested'
        ) AS interested_calls
    FROM levels lv
    LEFT JOIN call_depth cd ON cd.script_id = lv.script_id
    GROUP BY lv.script_id, lv.depth
),
deals_at AS (
    SELECT
        lv.script_id,
        lv.depth,
        COUNT(DISTINCT d.id) AS deals_count
    FROM levels lv
    LEFT JOIN call_depth cd
        ON cd.script_id = lv.script_id
       AND cd.max_depth >= lv.depth
    LEFT JOIN deals d ON d.call_id = cd.call_id
    GROUP BY lv.script_id, lv.depth
),
avg_depth AS (
    SELECT script_id, ROUND(AVG(max_depth)::numeric, 2) AS avg_max_depth
    FROM call_depth
    GROUP BY script_id
)
SELECT
    r.script_id,
    r.depth,
    r.calls_reached,
    CASE
        WHEN r.depth = 1 THEN 100.00
        ELSE ROUND(100.0 * r.calls_reached / NULLIF(root.calls_reached, 0), 2)
    END AS retention_pct,
    ROUND(100.0 * r.interested_calls / NULLIF(r.calls_reached, 0), 2) AS interested_pct,
    COALESCE(da.deals_count, 0) AS deals_count,
    ROUND(100.0 * COALESCE(da.deals_count, 0) / NULLIF(r.calls_reached, 0), 2) AS deal_pct,
    ad.avg_max_depth
FROM reached r
LEFT JOIN reached root ON root.script_id = r.script_id AND root.depth = 1
LEFT JOIN deals_at da ON da.script_id = r.script_id AND da.depth = r.depth
LEFT JOIN avg_depth ad ON ad.script_id = r.script_id
ORDER BY r.script_id, r.depth

-- name: script_dropoff
WITH RECURSIVE tree AS (
    SELECT
        id,
        script_id,
        title,
        step_type,
        1 AS depth,
        title::text AS node_path
    FROM script_nodes
    WHERE parent_node_id IS NULL
      AND (%(script_id)s::bigint IS NULL OR script_id = %(script_id)s::bigint)
    UNION ALL
    SELECT
        n.id,
        n.script_id,
        n.title,
        n.step_type,
        t.depth + 1,
        t.node_path || ' > ' || n.title
    FROM script_nodes n
    JOIN tree t ON n.parent_node_id = t.id
),
last_step AS (
    SELECT DISTINCT ON (cs.call_id)
        cs.call_id,
        cs.node_id,
        cs.client_reaction,
        cl.outcome::text AS outcome
    FROM call_steps cs
    JOIN calls cl ON cl.id = cs.call_id
    WHERE (%(script_id)s::bigint IS NULL OR cl.script_id = %(script_id)s::bigint)
      AND (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
      AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
    ORDER BY cs.call_id, cs.step_order DESC
),
passed AS (
    SELECT t.id AS node_id, COUNT(DISTINCT cs.call_id) AS calls_passed
    FROM tree t
    JOIN call_steps cs ON cs.node_id = t.id
    JOIN calls cl ON cl.id = cs.call_id
    WHERE (%(date_from)s::timestamptz IS NULL OR cl.started_at >= %(date_from)s::timestamptz)
      AND (%(date_to)s::timestamptz IS NULL OR cl.started_at < %(date_to)s::timestamptz)
    GROUP BY t.id
)
SELECT
    t.script_id,
    t.id AS node_id,
    t.title,
    t.step_type,
    t.depth,
    t.node_path,
    p.calls_passed,
    COUNT(ls.call_id) AS dropoffs,
    ROUND(100.0 * COUNT(ls.call_id) / NULLIF(p.calls_passed, 0), 2) AS dropoff_pct
FROM tree t
JOIN passed p ON p.node_id = t.id
LEFT JOIN last_step ls
    ON ls.node_id = t.id
   AND ls.client_reaction IN ('hangup', 'objection')
   AND ls.outcome NOT IN ('interested', 'no_answer', 'busy', 'voicemail')
GROUP BY t.script_id, t.id, t.title, t.step_type, t.depth, t.node_path, p.calls_passed
HAVING COUNT(ls.call_id) > 0
ORDER BY t.script_id, t.depth, t.id
