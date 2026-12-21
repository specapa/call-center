-- Откат 003 возвращает сигнатуру fn_complete_call из ревизии 001.
-- Иначе downgrade 001 не найдёт функцию, которую должен удалить.

DROP TRIGGER IF EXISTS trg_validate_call_step ON call_steps;
DROP TRIGGER IF EXISTS trg_validate_script_node_tree ON script_nodes;
DROP FUNCTION IF EXISTS fn_validate_call_step();
DROP FUNCTION IF EXISTS fn_validate_script_node_tree();

DROP FUNCTION IF EXISTS fn_complete_call(
    BIGINT,
    BIGINT,
    BIGINT,
    TIMESTAMPTZ,
    TIMESTAMPTZ,
    call_outcome,
    TEXT,
    NUMERIC,
    deal_stage,
    JSONB
);

DROP TABLE IF EXISTS call_steps;
DROP TABLE IF EXISTS script_nodes;

CREATE FUNCTION fn_complete_call(
    p_assignment_id BIGINT,
    p_operator_id BIGINT,
    p_script_id BIGINT,
    p_started_at TIMESTAMPTZ,
    p_ended_at TIMESTAMPTZ,
    p_outcome call_outcome,
    p_notes TEXT,
    p_deal_amount NUMERIC,
    p_deal_stage deal_stage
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
        -- Подтранзакция функции уже откатывает INSERT звонка, счётчик попыток и сделку.
        RAISE;
    WHEN OTHERS THEN
        RAISE;
END;
$fn$;

REVOKE ALL ON FUNCTION fn_complete_call(
    BIGINT, BIGINT, BIGINT, TIMESTAMPTZ, TIMESTAMPTZ, call_outcome, TEXT, NUMERIC, deal_stage
) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION fn_complete_call(
    BIGINT, BIGINT, BIGINT, TIMESTAMPTZ, TIMESTAMPTZ, call_outcome, TEXT, NUMERIC, deal_stage
) TO coldcall_app;
