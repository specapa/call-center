-- Полный откат начальной схемы. Данные доменных таблиц удаляются:
-- это первая ревизия, до неё сохранять нечего.

DROP MATERIALIZED VIEW IF EXISTS mv_campaign_performance_summary;
DROP VIEW IF EXISTS v_operator_daily_kpi;
DROP VIEW IF EXISTS v_active_call_queue;

DROP TABLE IF EXISTS
    audit_log,
    batch_import_errors,
    batch_import_jobs,
    deals,
    calls,
    campaign_assignments,
    contact_tags,
    tags,
    scripts,
    campaigns,
    contacts,
    companies,
    operator_profiles,
    operators
CASCADE;

DROP FUNCTION IF EXISTS fn_refresh_campaign_performance();
DROP FUNCTION IF EXISTS fn_claim_next_lead(BIGINT, BIGINT, INT);
DROP FUNCTION IF EXISTS fn_complete_call(BIGINT, BIGINT, BIGINT, TIMESTAMPTZ, TIMESTAMPTZ, call_outcome, TEXT, NUMERIC, deal_stage);
DROP FUNCTION IF EXISTS fn_sync_assignment_after_call();
DROP FUNCTION IF EXISTS fn_validate_call_before_insert();
DROP FUNCTION IF EXISTS fn_validate_deal_call_outcome();
DROP FUNCTION IF EXISTS fn_protect_attempts_count();
DROP FUNCTION IF EXISTS fn_audit_trigger();

DROP TYPE IF EXISTS import_status;
DROP TYPE IF EXISTS audit_operation;
DROP TYPE IF EXISTS deal_stage;
DROP TYPE IF EXISTS call_outcome;
DROP TYPE IF EXISTS assignment_status;
DROP TYPE IF EXISTS campaign_status;
DROP TYPE IF EXISTS company_status;
DROP TYPE IF EXISTS work_shift;
DROP TYPE IF EXISTS operator_role;
