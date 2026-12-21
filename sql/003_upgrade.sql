-- Миграция 003. Дерево скрипта и путь звонка.
-- sql/schema.sql остаётся базой ревизии 001 и эти таблицы не содержит.
-- Параметр к fn_complete_call нельзя добавить через CREATE OR REPLACE:
-- PostgreSQL оставит старую перегрузку, и вызов из девяти аргументов станет неоднозначным.
-- Старая сигнатура удаляется, новая получает p_steps JSONB DEFAULT NULL.

CREATE TABLE script_nodes (
    id BIGSERIAL PRIMARY KEY,
    script_id BIGINT NOT NULL REFERENCES scripts (id) ON DELETE CASCADE ON UPDATE CASCADE,
    parent_node_id BIGINT REFERENCES script_nodes (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    step_type VARCHAR(32) NOT NULL CHECK (
        step_type IN (
            'greeting',
            'qualification',
            'pitch',
            'objection_handling',
            'closing',
            'rejection'
        )
    ),
    title VARCHAR(150) NOT NULL,
    prompt_text TEXT NOT NULL,
    sort_order SMALLINT NOT NULL DEFAULT 0,
    is_terminal BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_script_nodes_not_self CHECK (parent_node_id IS NULL OR parent_node_id <> id)
);

CREATE UNIQUE INDEX uq_script_nodes_single_root
    ON script_nodes (script_id)
    WHERE parent_node_id IS NULL;

CREATE INDEX ix_script_nodes_script_parent
    ON script_nodes (script_id, parent_node_id);

CREATE TABLE call_steps (
    id BIGSERIAL PRIMARY KEY,
    call_id BIGINT NOT NULL REFERENCES calls (id) ON DELETE CASCADE ON UPDATE CASCADE,
    node_id BIGINT NOT NULL REFERENCES script_nodes (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    step_order SMALLINT NOT NULL CHECK (step_order >= 1),
    reached_at TIMESTAMPTZ NOT NULL,
    duration_sec INTEGER NOT NULL DEFAULT 0 CHECK (duration_sec >= 0),
    client_reaction VARCHAR(32) NOT NULL DEFAULT 'neutral' CHECK (
        client_reaction IN ('positive', 'neutral', 'objection', 'hangup')
    ),
    CONSTRAINT uq_call_steps_call_order UNIQUE (call_id, step_order)
);

CREATE INDEX ix_call_steps_node_call
    ON call_steps (node_id, call_id);

CREATE FUNCTION fn_validate_script_node_tree()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $fn$
DECLARE
    v_parent_script BIGINT;
BEGIN
    IF NEW.parent_node_id IS NOT NULL AND NEW.parent_node_id = NEW.id THEN
        RETURN NEW;
    END IF;

    IF NEW.parent_node_id IS NULL THEN
        RETURN NEW;
    END IF;

    SELECT script_id
    INTO v_parent_script
    FROM script_nodes
    WHERE id = NEW.parent_node_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Родительский узел % не найден', NEW.parent_node_id
            USING ERRCODE = 'P0001';
    END IF;

    IF v_parent_script IS DISTINCT FROM NEW.script_id THEN
        RAISE EXCEPTION 'Родительский узел принадлежит другому скрипту'
            USING ERRCODE = 'P0001';
    END IF;

    IF EXISTS (
        WITH RECURSIVE ancestors AS (
            SELECT id, parent_node_id
            FROM script_nodes
            WHERE id = NEW.parent_node_id
            UNION ALL
            SELECT n.id, n.parent_node_id
            FROM script_nodes n
            JOIN ancestors a ON n.id = a.parent_node_id
        )
        SELECT 1
        FROM ancestors
        WHERE id = NEW.id
    ) THEN
        RAISE EXCEPTION 'Узел % замыкает цикл в дереве скрипта', NEW.id
            USING ERRCODE = 'P0001';
    END IF;

    RETURN NEW;
END;
$fn$;

CREATE TRIGGER trg_validate_script_node_tree
BEFORE INSERT OR UPDATE ON script_nodes
FOR EACH ROW
EXECUTE FUNCTION fn_validate_script_node_tree();

CREATE FUNCTION fn_validate_call_step()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $fn$
DECLARE
    v_node_script BIGINT;
    v_call_script BIGINT;
    v_started TIMESTAMPTZ;
    v_ended TIMESTAMPTZ;
BEGIN
    SELECT sn.script_id, cl.script_id, cl.started_at, cl.ended_at
    INTO v_node_script, v_call_script, v_started, v_ended
    FROM script_nodes sn
    JOIN calls cl ON cl.id = NEW.call_id
    WHERE sn.id = NEW.node_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Шаг ссылается на отсутствующий звонок или узел'
            USING ERRCODE = 'P0001';
    END IF;

    IF v_call_script IS NULL OR v_node_script IS DISTINCT FROM v_call_script THEN
        RAISE EXCEPTION 'Узел шага не принадлежит скрипту звонка'
            USING ERRCODE = 'P0001';
    END IF;

    IF NEW.reached_at < v_started OR NEW.reached_at > v_ended THEN
        RAISE EXCEPTION 'Время шага вне интервала звонка'
            USING ERRCODE = 'P0001';
    END IF;

    RETURN NEW;
END;
$fn$;

CREATE TRIGGER trg_validate_call_step
BEFORE INSERT OR UPDATE ON call_steps
FOR EACH ROW
EXECUTE FUNCTION fn_validate_call_step();

DROP FUNCTION fn_complete_call(
    BIGINT,
    BIGINT,
    BIGINT,
    TIMESTAMPTZ,
    TIMESTAMPTZ,
    call_outcome,
    TEXT,
    NUMERIC,
    deal_stage
);

CREATE FUNCTION fn_complete_call(
    p_assignment_id BIGINT,
    p_operator_id BIGINT,
    p_script_id BIGINT,
    p_started_at TIMESTAMPTZ,
    p_ended_at TIMESTAMPTZ,
    p_outcome call_outcome,
    p_notes TEXT,
    p_deal_amount NUMERIC,
    p_deal_stage deal_stage,
    p_steps JSONB DEFAULT NULL
)
RETURNS TABLE (
    call_id BIGINT,
    deal_id BIGINT,
    assignment_status assignment_status
)
LANGUAGE plpgsql
AS $fn$
DECLARE
    v_call_id BIGINT;
    v_deal_id BIGINT;
    v_contact_id BIGINT;
    v_company_id BIGINT;
    v_campaign_id BIGINT;
    v_status assignment_status;
    v_duration INTEGER;
BEGIN
    IF p_ended_at < p_started_at THEN
        RAISE EXCEPTION 'Время окончания звонка раньше времени начала'
            USING ERRCODE = 'P0001';
    END IF;

    SELECT ca.contact_id, ca.campaign_id, ct.company_id
    INTO v_contact_id, v_campaign_id, v_company_id
    FROM campaign_assignments ca
    JOIN contacts ct ON ct.id = ca.contact_id
    WHERE ca.id = p_assignment_id
    FOR UPDATE OF ca;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Назначение % не найдено', p_assignment_id
            USING ERRCODE = 'P0001';
    END IF;

    PERFORM 1 FROM contacts WHERE id = v_contact_id FOR UPDATE;

    IF p_script_id IS NOT NULL THEN
        PERFORM 1 FROM scripts WHERE id = p_script_id AND campaign_id = v_campaign_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Скрипт % не принадлежит кампании назначения', p_script_id
                USING ERRCODE = 'P0001';
        END IF;
    END IF;

    v_duration := FLOOR(EXTRACT(EPOCH FROM (p_ended_at - p_started_at)))::INTEGER;

    INSERT INTO calls (
        assignment_id,
        operator_id,
        contact_id,
        script_id,
        started_at,
        ended_at,
        duration_sec,
        outcome,
        notes
    )
    VALUES (
        p_assignment_id,
        p_operator_id,
        v_contact_id,
        p_script_id,
        p_started_at,
        p_ended_at,
        v_duration,
        p_outcome,
        p_notes
    )
    RETURNING id INTO v_call_id;

    IF p_steps IS NOT NULL AND jsonb_typeof(p_steps) = 'array' THEN
        INSERT INTO call_steps (call_id, node_id, step_order, reached_at, duration_sec, client_reaction)
        SELECT
            v_call_id,
            (elem->>'node_id')::BIGINT,
            (elem->>'step_order')::SMALLINT,
            (elem->>'reached_at')::TIMESTAMPTZ,
            COALESCE((elem->>'duration_sec')::INTEGER, 0),
            COALESCE(elem->>'client_reaction', 'neutral')
        FROM jsonb_array_elements(p_steps) AS elem;
    END IF;

    IF p_outcome = 'dnc_request' THEN
        UPDATE contacts
        SET
            is_dnc = TRUE,
            dnc_reason = COALESCE(NULLIF(btrim(p_notes), ''), 'Отказ от звонков во время разговора'),
            dnc_at = p_ended_at
        WHERE id = v_contact_id;

        UPDATE campaign_assignments
        SET
            status = 'dnc_blocked',
            locked_until = NULL,
            next_call_at = NULL,
            updated_at = now()
        WHERE contact_id = v_contact_id
          AND status IN ('new', 'in_progress', 'callback');
    ELSIF p_outcome = 'interested' THEN
        IF p_deal_amount IS NULL THEN
            RAISE EXCEPTION 'Для итога interested нужна положительная сумма сделки'
                USING ERRCODE = 'P0001';
        END IF;

        INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount, stage)
        VALUES (
            v_call_id,
            v_company_id,
            v_contact_id,
            p_operator_id,
            p_deal_amount,
            COALESCE(p_deal_stage, 'qualified'::deal_stage)
        )
        RETURNING id INTO v_deal_id;
    END IF;

    SELECT ca.status
    INTO v_status
    FROM campaign_assignments ca
    WHERE ca.id = p_assignment_id;

    RETURN QUERY
    SELECT v_call_id, v_deal_id, v_status;
EXCEPTION
    WHEN check_violation OR exclusion_violation OR unique_violation OR raise_exception THEN
        RAISE;
    WHEN OTHERS THEN
        RAISE;
END;
$fn$;

REVOKE ALL ON FUNCTION fn_complete_call(
    BIGINT, BIGINT, BIGINT, TIMESTAMPTZ, TIMESTAMPTZ, call_outcome, TEXT, NUMERIC, deal_stage, JSONB
) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION fn_complete_call(
    BIGINT, BIGINT, BIGINT, TIMESTAMPTZ, TIMESTAMPTZ, call_outcome, TEXT, NUMERIC, deal_stage, JSONB
) TO coldcall_app;

REVOKE ALL ON FUNCTION fn_validate_script_node_tree() FROM PUBLIC;
REVOKE ALL ON FUNCTION fn_validate_call_step() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fn_validate_script_node_tree() TO coldcall_app;
GRANT EXECUTE ON FUNCTION fn_validate_call_step() TO coldcall_app;

GRANT SELECT, INSERT, UPDATE, DELETE ON script_nodes, call_steps TO coldcall_app;
GRANT USAGE, SELECT ON SEQUENCE script_nodes_id_seq, call_steps_id_seq TO coldcall_app;
