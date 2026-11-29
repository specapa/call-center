-- ColdCall CRM: начальная схема (миграция 001).
-- Выполняется ролью coldcall_migrator.
-- Расширение btree_gist уже установлено суперпользователем (sql/roles.sql).

DO $ext$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'btree_gist') THEN
        RAISE EXCEPTION 'Требуется расширение btree_gist. Его создаёт суперпользователь скриптом sql/roles.sql';
    END IF;
END
$ext$;

CREATE TYPE operator_role AS ENUM ('junior', 'senior', 'supervisor');
CREATE TYPE work_shift AS ENUM ('morning', 'day', 'evening', 'night');
CREATE TYPE company_status AS ENUM ('prospect', 'active_lead', 'customer', 'churned');
CREATE TYPE campaign_status AS ENUM ('draft', 'active', 'paused', 'completed');
CREATE TYPE assignment_status AS ENUM ('new', 'in_progress', 'callback', 'converted', 'exhausted', 'dnc_blocked');
CREATE TYPE call_outcome AS ENUM (
    'no_answer',
    'busy',
    'voicemail',
    'rejected',
    'callback_requested',
    'interested',
    'wrong_number',
    'dnc_request'
);
CREATE TYPE deal_stage AS ENUM ('qualified', 'proposal', 'won', 'lost');
CREATE TYPE audit_operation AS ENUM ('INSERT', 'UPDATE', 'DELETE');
CREATE TYPE import_status AS ENUM ('running', 'completed', 'failed');

-- ---------------------------------------------------------------------------
-- Операторы и профиль телефонии (1:1)
-- ---------------------------------------------------------------------------

CREATE TABLE operators (
    id BIGSERIAL PRIMARY KEY,
    full_name TEXT NOT NULL CHECK (char_length(btrim(full_name)) >= 2),
    email TEXT NOT NULL UNIQUE CHECK (email ~* '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'),
    role operator_role NOT NULL DEFAULT 'junior',
    daily_call_quota INTEGER NOT NULL DEFAULT 80 CHECK (daily_call_quota BETWEEN 1 AND 500),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    hired_at DATE NOT NULL DEFAULT CURRENT_DATE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_operators_hired_not_future CHECK (hired_at <= CURRENT_DATE)
);

CREATE TABLE operator_profiles (
    operator_id BIGINT PRIMARY KEY REFERENCES operators (id) ON DELETE CASCADE ON UPDATE CASCADE,
    sip_extension TEXT NOT NULL UNIQUE CHECK (sip_extension ~ '^[0-9]{3,6}$'),
    work_shift work_shift NOT NULL DEFAULT 'day',
    timezone TEXT NOT NULL DEFAULT 'Europe/Moscow',
    max_concurrent_locks INTEGER NOT NULL DEFAULT 1 CHECK (max_concurrent_locks BETWEEN 1 AND 5),
    notes TEXT
);

COMMENT ON TABLE operator_profiles IS
    '1:1 с operators. Кадровые данные отделены от настроек телефонии.';

-- ---------------------------------------------------------------------------
-- Компании и контакты (1:N)
-- ---------------------------------------------------------------------------

CREATE TABLE companies (
    id BIGSERIAL PRIMARY KEY,
    inn TEXT NOT NULL UNIQUE CHECK (inn ~ '^\d{10}(\d{2})?$'),
    name TEXT NOT NULL CHECK (char_length(btrim(name)) >= 2),
    industry TEXT NOT NULL CHECK (char_length(btrim(industry)) >= 2),
    region TEXT NOT NULL CHECK (char_length(btrim(region)) >= 2),
    timezone TEXT NOT NULL DEFAULT 'Europe/Moscow',
    website TEXT,
    status company_status NOT NULL DEFAULT 'prospect',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE contacts (
    id BIGSERIAL PRIMARY KEY,
    company_id BIGINT NOT NULL REFERENCES companies (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    full_name TEXT NOT NULL CHECK (char_length(btrim(full_name)) >= 2),
    position TEXT,
    phone TEXT NOT NULL UNIQUE CHECK (phone ~ '^\+[1-9]\d{7,14}$'),
    email TEXT,
    is_dnc BOOLEAN NOT NULL DEFAULT FALSE,
    dnc_reason TEXT,
    dnc_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_contacts_dnc_pair CHECK (
        (is_dnc = FALSE AND dnc_at IS NULL AND dnc_reason IS NULL)
        OR (is_dnc = TRUE AND dnc_at IS NOT NULL)
    )
);

CREATE INDEX ix_contacts_company_id ON contacts (company_id);

COMMENT ON COLUMN contacts.phone IS 'E.164, например +74951234567';
COMMENT ON COLUMN contacts.is_dnc IS 'Do Not Call. Звонок такому контакту запрещён триггером.';

-- ---------------------------------------------------------------------------
-- Кампании, скрипты, теги
-- ---------------------------------------------------------------------------

CREATE TABLE campaigns (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL CHECK (char_length(btrim(name)) >= 2),
    description TEXT,
    start_date DATE NOT NULL,
    end_date DATE,
    status campaign_status NOT NULL DEFAULT 'draft',
    max_attempts_per_contact INTEGER NOT NULL CHECK (max_attempts_per_contact BETWEEN 1 AND 20),
    target_conversions INTEGER NOT NULL DEFAULT 0 CHECK (target_conversions >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_campaigns_dates CHECK (end_date IS NULL OR end_date >= start_date)
);

CREATE TABLE scripts (
    id BIGSERIAL PRIMARY KEY,
    campaign_id BIGINT NOT NULL REFERENCES campaigns (id) ON DELETE CASCADE ON UPDATE CASCADE,
    version INTEGER NOT NULL CHECK (version >= 1),
    title TEXT NOT NULL CHECK (char_length(btrim(title)) >= 2),
    body TEXT NOT NULL CHECK (char_length(body) >= 10),
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_scripts_campaign_version UNIQUE (campaign_id, version)
);

CREATE INDEX ix_scripts_campaign_id ON scripts (campaign_id);

-- У кампании не больше одного активного скрипта.
CREATE UNIQUE INDEX uq_scripts_one_active_per_campaign
    ON scripts (campaign_id)
    WHERE is_active = TRUE;

CREATE TABLE tags (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (char_length(btrim(name)) >= 2),
    category TEXT NOT NULL CHECK (char_length(btrim(category)) >= 2)
);

CREATE TABLE contact_tags (
    contact_id BIGINT NOT NULL REFERENCES contacts (id) ON DELETE CASCADE ON UPDATE CASCADE,
    tag_id BIGINT NOT NULL REFERENCES tags (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    PRIMARY KEY (contact_id, tag_id)
);

CREATE INDEX ix_contact_tags_tag_id ON contact_tags (tag_id);

-- ---------------------------------------------------------------------------
-- Очередь обзвона. attempts_count денормализован и ведётся триггером calls.
-- ---------------------------------------------------------------------------

CREATE TABLE campaign_assignments (
    id BIGSERIAL PRIMARY KEY,
    campaign_id BIGINT NOT NULL REFERENCES campaigns (id) ON DELETE CASCADE ON UPDATE CASCADE,
    contact_id BIGINT NOT NULL REFERENCES contacts (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    assigned_operator_id BIGINT REFERENCES operators (id) ON DELETE SET NULL ON UPDATE CASCADE,
    status assignment_status NOT NULL DEFAULT 'new',
    priority SMALLINT NOT NULL DEFAULT 0 CHECK (priority BETWEEN 0 AND 100),
    attempts_count INTEGER NOT NULL DEFAULT 0 CHECK (attempts_count >= 0),
    locked_until TIMESTAMPTZ,
    next_call_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_assignments_campaign_contact UNIQUE (campaign_id, contact_id)
);

CREATE INDEX ix_assignments_contact_id ON campaign_assignments (contact_id);
CREATE INDEX ix_assignments_operator_id ON campaign_assignments (assigned_operator_id);
CREATE INDEX ix_assignments_campaign_id ON campaign_assignments (campaign_id);

COMMENT ON COLUMN campaign_assignments.attempts_count IS
    'Денормализация: число звонков по назначению. Пишет только trg_sync_assignment_after_call, чтобы очередь не агрегировала журнал calls.';

-- ---------------------------------------------------------------------------
-- Журнал звонков и сделки (сделка 1:1 со звонком)
-- ---------------------------------------------------------------------------

CREATE TABLE calls (
    id BIGSERIAL PRIMARY KEY,
    assignment_id BIGINT NOT NULL REFERENCES campaign_assignments (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    operator_id BIGINT NOT NULL REFERENCES operators (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    contact_id BIGINT NOT NULL REFERENCES contacts (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    script_id BIGINT REFERENCES scripts (id) ON DELETE SET NULL ON UPDATE CASCADE,
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ NOT NULL,
    duration_sec INTEGER NOT NULL,
    outcome call_outcome NOT NULL,
    notes TEXT,
    CONSTRAINT ck_calls_interval CHECK (ended_at >= started_at),
    CONSTRAINT ck_calls_duration CHECK (
        duration_sec = FLOOR(EXTRACT(EPOCH FROM (ended_at - started_at)))::INTEGER
        AND duration_sec >= 0
    ),
    -- Один оператор не говорит с двумя абонентами одновременно.
    CONSTRAINT ex_operator_no_overlapping_calls EXCLUDE USING gist (
        operator_id WITH =,
        tstzrange(started_at, ended_at, '[)') WITH &&
    )
);

CREATE INDEX ix_calls_assignment_id ON calls (assignment_id);
CREATE INDEX ix_calls_operator_id ON calls (operator_id);
CREATE INDEX ix_calls_contact_id ON calls (contact_id);
CREATE INDEX ix_calls_script_id ON calls (script_id);

CREATE TABLE deals (
    id BIGSERIAL PRIMARY KEY,
    call_id BIGINT NOT NULL UNIQUE REFERENCES calls (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    company_id BIGINT NOT NULL REFERENCES companies (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    contact_id BIGINT NOT NULL REFERENCES contacts (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    operator_id BIGINT NOT NULL REFERENCES operators (id) ON DELETE RESTRICT ON UPDATE CASCADE,
    amount NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
    stage deal_stage NOT NULL DEFAULT 'qualified',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX ix_deals_company_id ON deals (company_id);
CREATE INDEX ix_deals_contact_id ON deals (contact_id);
CREATE INDEX ix_deals_operator_id ON deals (operator_id);

-- ---------------------------------------------------------------------------
-- Служебные таблицы
-- ---------------------------------------------------------------------------

CREATE TABLE audit_log (
    id BIGSERIAL PRIMARY KEY,
    table_name TEXT NOT NULL,
    record_id BIGINT NOT NULL,
    operation audit_operation NOT NULL,
    changed_by TEXT NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    old_data JSONB,
    new_data JSONB
);

CREATE INDEX ix_audit_log_record ON audit_log (table_name, record_id, changed_at DESC);

CREATE TABLE batch_import_jobs (
    id BIGSERIAL PRIMARY KEY,
    source_name TEXT NOT NULL,
    status import_status NOT NULL DEFAULT 'running',
    total_rows INTEGER NOT NULL DEFAULT 0 CHECK (total_rows >= 0),
    inserted_rows INTEGER NOT NULL DEFAULT 0 CHECK (inserted_rows >= 0),
    error_rows INTEGER NOT NULL DEFAULT 0 CHECK (error_rows >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

CREATE TABLE batch_import_errors (
    id BIGSERIAL PRIMARY KEY,
    job_id BIGINT NOT NULL REFERENCES batch_import_jobs (id) ON DELETE CASCADE ON UPDATE CASCADE,
    row_number INTEGER NOT NULL CHECK (row_number > 0),
    raw_payload JSONB NOT NULL,
    error_reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX ix_batch_import_errors_job_id ON batch_import_errors (job_id);

-- ---------------------------------------------------------------------------
-- Триггеры бизнес-ограничений
-- ---------------------------------------------------------------------------

CREATE FUNCTION fn_validate_call_before_insert()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $fn$
DECLARE
    v_contact_id BIGINT;
    v_campaign_id BIGINT;
    v_attempts INTEGER;
    v_assignment_status assignment_status;
    v_assigned_operator BIGINT;
    v_campaign_status campaign_status;
    v_max_attempts INTEGER;
    v_is_dnc BOOLEAN;
BEGIN
    SELECT
        ca.contact_id,
        ca.campaign_id,
        ca.attempts_count,
        ca.status,
        ca.assigned_operator_id,
        c.status,
        c.max_attempts_per_contact
    INTO
        v_contact_id,
        v_campaign_id,
        v_attempts,
        v_assignment_status,
        v_assigned_operator,
        v_campaign_status,
        v_max_attempts
    FROM campaign_assignments ca
    JOIN campaigns c ON c.id = ca.campaign_id
    WHERE ca.id = NEW.assignment_id
    FOR UPDATE OF ca;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Назначение % не найдено', NEW.assignment_id
            USING ERRCODE = 'P0001';
    END IF;

    PERFORM 1 FROM campaigns WHERE id = v_campaign_id FOR SHARE;

    IF NEW.contact_id IS DISTINCT FROM v_contact_id THEN
        RAISE EXCEPTION 'Контакт звонка не совпадает с назначением %', NEW.assignment_id
            USING ERRCODE = 'P0001';
    END IF;

    IF v_assigned_operator IS NOT NULL AND v_assigned_operator IS DISTINCT FROM NEW.operator_id THEN
        RAISE EXCEPTION 'Назначение % закреплено за другим оператором', NEW.assignment_id
            USING ERRCODE = 'P0001';
    END IF;

    SELECT is_dnc INTO v_is_dnc FROM contacts WHERE id = NEW.contact_id FOR SHARE;
    IF v_is_dnc THEN
        RAISE EXCEPTION 'Нельзя звонить контакту %: включён режим Do Not Call', NEW.contact_id
            USING ERRCODE = 'P0001';
    END IF;

    IF v_campaign_status IS DISTINCT FROM 'active' THEN
        RAISE EXCEPTION 'Кампания % не активна (статус %)', v_campaign_id, v_campaign_status
            USING ERRCODE = 'P0001';
    END IF;

    IF v_assignment_status IN ('exhausted', 'dnc_blocked', 'converted') THEN
        RAISE EXCEPTION 'Назначение % закрыто статусом %', NEW.assignment_id, v_assignment_status
            USING ERRCODE = 'P0001';
    END IF;

    IF v_attempts >= v_max_attempts THEN
        RAISE EXCEPTION 'Лимит попыток исчерпан для назначения % (% из %)',
            NEW.assignment_id, v_attempts, v_max_attempts
            USING ERRCODE = 'P0001';
    END IF;

    IF NEW.script_id IS NOT NULL THEN
        PERFORM 1
        FROM scripts s
        WHERE s.id = NEW.script_id
          AND s.campaign_id = v_campaign_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Скрипт % не принадлежит кампании назначения', NEW.script_id
                USING ERRCODE = 'P0001';
        END IF;
    END IF;

    RETURN NEW;
END;
$fn$;

CREATE TRIGGER trg_validate_call_before_insert
BEFORE INSERT ON calls
FOR EACH ROW
EXECUTE FUNCTION fn_validate_call_before_insert();

CREATE FUNCTION fn_sync_assignment_after_call()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $fn$
DECLARE
    v_max INTEGER;
BEGIN
    SELECT c.max_attempts_per_contact
    INTO v_max
    FROM campaign_assignments ca
    JOIN campaigns c ON c.id = ca.campaign_id
    WHERE ca.id = NEW.assignment_id;

    -- Разрешает защитному триггеру изменить денормализованный счётчик.
    PERFORM set_config('app.syncing_attempts', 'on', TRUE);

    UPDATE campaign_assignments
    SET
        attempts_count = attempts_count + 1,
        updated_at = now(),
        locked_until = NULL,
        status = CASE
            WHEN NEW.outcome = 'interested' THEN 'converted'::assignment_status
            WHEN NEW.outcome = 'dnc_request' THEN 'dnc_blocked'::assignment_status
            WHEN NEW.outcome = 'callback_requested' THEN 'callback'::assignment_status
            WHEN attempts_count + 1 >= v_max THEN 'exhausted'::assignment_status
            ELSE 'new'::assignment_status
        END,
        next_call_at = CASE
            WHEN NEW.outcome = 'callback_requested' THEN NEW.ended_at + INTERVAL '24 hours'
            WHEN NEW.outcome IN ('interested', 'dnc_request') THEN NULL
            WHEN NEW.outcome IN ('no_answer', 'busy', 'voicemail') THEN NEW.ended_at + INTERVAL '2 hours'
            ELSE NEW.ended_at + INTERVAL '1 day'
        END
    WHERE id = NEW.assignment_id;

    PERFORM set_config('app.syncing_attempts', 'off', TRUE);
    RETURN NEW;
END;
$fn$;

CREATE TRIGGER trg_sync_assignment_after_call
AFTER INSERT ON calls
FOR EACH ROW
EXECUTE FUNCTION fn_sync_assignment_after_call();

CREATE FUNCTION fn_protect_attempts_count()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $fn$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.attempts_count <> 0
           AND current_setting('app.syncing_attempts', TRUE) IS DISTINCT FROM 'on' THEN
            RAISE EXCEPTION 'attempts_count ведётся только триггером звонков'
                USING ERRCODE = 'P0001';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.attempts_count IS DISTINCT FROM OLD.attempts_count
       AND current_setting('app.syncing_attempts', TRUE) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION 'attempts_count ведётся только триггером звонков'
            USING ERRCODE = 'P0001';
    END IF;
    RETURN NEW;
END;
$fn$;

CREATE TRIGGER trg_protect_attempts_count
BEFORE INSERT OR UPDATE ON campaign_assignments
FOR EACH ROW
EXECUTE FUNCTION fn_protect_attempts_count();

CREATE FUNCTION fn_validate_deal_call_outcome()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $fn$
DECLARE
    v_outcome call_outcome;
    v_contact_company BIGINT;
BEGIN
    SELECT outcome INTO v_outcome FROM calls WHERE id = NEW.call_id;
    IF v_outcome IS DISTINCT FROM 'interested' THEN
        RAISE EXCEPTION 'Сделку можно создать только по звонку с итогом interested (звонок %, итог %)',
            NEW.call_id, v_outcome
            USING ERRCODE = 'P0001';
    END IF;

    SELECT company_id INTO v_contact_company FROM contacts WHERE id = NEW.contact_id;
    IF v_contact_company IS DISTINCT FROM NEW.company_id THEN
        RAISE EXCEPTION 'Компания сделки не совпадает с компанией контакта'
            USING ERRCODE = 'P0001';
    END IF;

    IF NEW.operator_id IS DISTINCT FROM (SELECT operator_id FROM calls WHERE id = NEW.call_id)
       OR NEW.contact_id IS DISTINCT FROM (SELECT contact_id FROM calls WHERE id = NEW.call_id) THEN
        RAISE EXCEPTION 'Сделка должна ссылаться на оператора и контакт исходного звонка'
            USING ERRCODE = 'P0001';
    END IF;

    RETURN NEW;
END;
$fn$;

CREATE TRIGGER trg_validate_deal_call_outcome
BEFORE INSERT OR UPDATE OF call_id, company_id, contact_id, operator_id ON deals
FOR EACH ROW
EXECUTE FUNCTION fn_validate_deal_call_outcome();

-- ---------------------------------------------------------------------------
-- Аудит DNC/телефона и суммы/стадии сделки
-- ---------------------------------------------------------------------------

CREATE FUNCTION fn_audit_trigger()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $fn$
DECLARE
    v_old JSONB;
    v_new JSONB;
    v_id BIGINT;
    v_op audit_operation;
    v_actor TEXT;
BEGIN
    IF TG_OP = 'INSERT' THEN
        v_new := to_jsonb(NEW);
        v_old := NULL;
        v_id := NEW.id;
        v_op := 'INSERT';
    ELSIF TG_OP = 'UPDATE' THEN
        v_old := to_jsonb(OLD);
        v_new := to_jsonb(NEW);
        v_id := NEW.id;
        v_op := 'UPDATE';
    ELSE
        v_old := to_jsonb(OLD);
        v_new := NULL;
        v_id := OLD.id;
        v_op := 'DELETE';
    END IF;

    v_actor := NULLIF(current_setting('app.user', TRUE), '');
    IF v_actor IS NULL THEN
        v_actor := current_user;
    END IF;

    INSERT INTO audit_log (table_name, record_id, operation, changed_by, old_data, new_data)
    VALUES (TG_TABLE_NAME, v_id, v_op, v_actor, v_old, v_new);

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$fn$;

CREATE TRIGGER trg_audit_contacts_row
AFTER INSERT OR DELETE ON contacts
FOR EACH ROW
EXECUTE FUNCTION fn_audit_trigger();

CREATE TRIGGER trg_audit_contacts_phone_dnc
AFTER UPDATE OF phone, is_dnc, dnc_reason, dnc_at ON contacts
FOR EACH ROW
EXECUTE FUNCTION fn_audit_trigger();

CREATE TRIGGER trg_audit_deals_row
AFTER INSERT OR DELETE ON deals
FOR EACH ROW
EXECUTE FUNCTION fn_audit_trigger();

CREATE TRIGGER trg_audit_deals_amount_stage
AFTER UPDATE OF amount, stage ON deals
FOR EACH ROW
EXECUTE FUNCTION fn_audit_trigger();

-- ---------------------------------------------------------------------------
-- Атомарный захват лида: FOR UPDATE SKIP LOCKED + лимит блокировок оператора
-- ---------------------------------------------------------------------------

CREATE FUNCTION fn_claim_next_lead(
    p_campaign_id BIGINT,
    p_operator_id BIGINT,
    p_lock_minutes INTEGER DEFAULT 15
)
RETURNS BIGINT
LANGUAGE plpgsql
AS $fn$
DECLARE
    v_assignment_id BIGINT;
    v_active_locks INTEGER;
    v_max_locks INTEGER;
    v_campaign_status campaign_status;
    v_operator_active BOOLEAN;
BEGIN
    IF p_lock_minutes IS NULL OR p_lock_minutes < 1 OR p_lock_minutes > 120 THEN
        RAISE EXCEPTION 'Длительность блокировки должна быть от 1 до 120 минут'
            USING ERRCODE = 'P0001';
    END IF;

    SELECT status
    INTO v_campaign_status
    FROM campaigns
    WHERE id = p_campaign_id
    FOR SHARE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Кампания % не найдена', p_campaign_id
            USING ERRCODE = 'P0001';
    END IF;

    IF v_campaign_status IS DISTINCT FROM 'active' THEN
        RAISE EXCEPTION 'Кампания % не активна', p_campaign_id
            USING ERRCODE = 'P0001';
    END IF;

    SELECT is_active
    INTO v_operator_active
    FROM operators
    WHERE id = p_operator_id;

    IF NOT FOUND OR v_operator_active IS DISTINCT FROM TRUE THEN
        RAISE EXCEPTION 'Оператор % не активен', p_operator_id
            USING ERRCODE = 'P0001';
    END IF;

    -- Сериализует захваты одного оператора, не блокируя остальных.
    SELECT max_concurrent_locks
    INTO v_max_locks
    FROM operator_profiles
    WHERE operator_id = p_operator_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'У оператора % нет профиля телефонии', p_operator_id
            USING ERRCODE = 'P0001';
    END IF;

    SELECT COUNT(*)::INTEGER
    INTO v_active_locks
    FROM campaign_assignments
    WHERE assigned_operator_id = p_operator_id
      AND status = 'in_progress'
      AND locked_until IS NOT NULL
      AND locked_until > now();

    IF v_active_locks >= v_max_locks THEN
        RAISE EXCEPTION 'Достигнут лимит одновременных блокировок оператора % (%).',
            p_operator_id, v_max_locks
            USING ERRCODE = 'P0001';
    END IF;

    SELECT ca.id
    INTO v_assignment_id
    FROM campaign_assignments ca
    JOIN contacts ct ON ct.id = ca.contact_id
    JOIN campaigns c ON c.id = ca.campaign_id
    WHERE ca.campaign_id = p_campaign_id
      AND ct.is_dnc = FALSE
      AND ca.attempts_count < c.max_attempts_per_contact
      AND (ca.locked_until IS NULL OR ca.locked_until <= now())
      AND (ca.next_call_at IS NULL OR ca.next_call_at <= now())
      AND (
          ca.status IN ('new', 'callback')
          OR (ca.status = 'in_progress' AND (ca.locked_until IS NULL OR ca.locked_until <= now()))
      )
    ORDER BY ca.priority DESC, ca.next_call_at NULLS FIRST, ca.id
    FOR UPDATE OF ca SKIP LOCKED
    LIMIT 1;

    IF v_assignment_id IS NULL THEN
        RETURN NULL;
    END IF;

    UPDATE campaign_assignments
    SET
        assigned_operator_id = p_operator_id,
        status = 'in_progress',
        locked_until = now() + make_interval(mins => p_lock_minutes),
        updated_at = now()
    WHERE id = v_assignment_id;

    RETURN v_assignment_id;
END;
$fn$;

-- ---------------------------------------------------------------------------
-- Атомарное завершение звонка. EXCEPTION откатывает все шаги функции.
-- ---------------------------------------------------------------------------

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

-- ---------------------------------------------------------------------------
-- Представления
-- ---------------------------------------------------------------------------

CREATE VIEW v_active_call_queue AS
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

COMMENT ON VIEW v_active_call_queue IS
    'Очередь обзвона: активная кампания, не DNC, лимит попыток не исчерпан, нет чужой блокировки, наступило время перезвона.';

CREATE VIEW v_operator_daily_kpi AS
SELECT
    o.id AS operator_id,
    o.full_name,
    o.role::TEXT AS role,
    o.daily_call_quota,
    COUNT(cl.id)::INTEGER AS calls_today,
    GREATEST(o.daily_call_quota - COUNT(cl.id)::INTEGER, 0) AS remaining_quota,
    ROUND(
        100.0 * COUNT(cl.id) / NULLIF(o.daily_call_quota, 0),
        2
    ) AS quota_pct,
    COUNT(cl.id) FILTER (WHERE cl.outcome = 'interested')::INTEGER AS interested_today
FROM operators o
LEFT JOIN calls cl
    ON cl.operator_id = o.id
   AND cl.started_at >= date_trunc('day', now())
   AND cl.started_at < date_trunc('day', now()) + INTERVAL '1 day'
WHERE o.is_active = TRUE
GROUP BY o.id, o.full_name, o.role, o.daily_call_quota;

COMMENT ON VIEW v_operator_daily_kpi IS
    'Дневная квота операторов. Граница суток — TimeZone сессии (API выставляет UTC).';

CREATE MATERIALIZED VIEW mv_campaign_performance_summary AS
SELECT
    c.id AS campaign_id,
    c.name AS campaign_name,
    c.status::TEXT AS status,
    COUNT(DISTINCT ca.id)::INTEGER AS assigned_contacts,
    COUNT(cl.id)::INTEGER AS calls_made,
    COUNT(cl.id) FILTER (WHERE cl.outcome = 'interested')::INTEGER AS interested_calls,
    COUNT(d.id)::INTEGER AS deals_created,
    COALESCE(SUM(d.amount), 0)::NUMERIC(14, 2) AS deals_amount,
    CASE
        WHEN COUNT(DISTINCT ca.id) = 0 THEN 0::NUMERIC(8, 2)
        ELSE ROUND(100.0 * COUNT(d.id) / COUNT(DISTINCT ca.id), 2)
    END AS conversion_pct
FROM campaigns c
LEFT JOIN campaign_assignments ca ON ca.campaign_id = c.id
LEFT JOIN calls cl ON cl.assignment_id = ca.id
LEFT JOIN deals d ON d.call_id = cl.id
GROUP BY c.id, c.name, c.status;

CREATE UNIQUE INDEX uq_mv_campaign_performance_campaign
    ON mv_campaign_performance_summary (campaign_id);

-- REFRESH CONCURRENTLY нельзя вызвать из функции: PostgreSQL считает тело функции
-- транзакционным блоком. Функция обновляет витрину обычным REFRESH от имени владельца.
-- Уникальный индекс оставлен для REFRESH CONCURRENTLY из autocommit (роль migrator).
CREATE FUNCTION fn_refresh_campaign_performance()
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $fn$
BEGIN
    REFRESH MATERIALIZED VIEW mv_campaign_performance_summary;
END;
$fn$;

-- ---------------------------------------------------------------------------
-- Права приложения. audit_log только на добавление.
-- ---------------------------------------------------------------------------

GRANT SELECT, INSERT, UPDATE, DELETE ON
    operators,
    operator_profiles,
    companies,
    contacts,
    campaigns,
    scripts,
    tags,
    contact_tags,
    campaign_assignments,
    calls,
    deals,
    batch_import_jobs,
    batch_import_errors
TO coldcall_app;

GRANT SELECT, INSERT ON audit_log TO coldcall_app;
REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM coldcall_app;

GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO coldcall_app;

GRANT SELECT ON
    v_active_call_queue,
    v_operator_daily_kpi,
    mv_campaign_performance_summary
TO coldcall_app;

REVOKE INSERT, UPDATE, DELETE ON
    v_active_call_queue,
    v_operator_daily_kpi,
    mv_campaign_performance_summary
FROM coldcall_app;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO coldcall_app;
