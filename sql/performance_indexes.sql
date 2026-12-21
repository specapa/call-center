-- Оптимизирующие индексы. Не входят в миграцию 001, чтобы scripts/benchmark.py
-- мог снять план до и после. Повторный запуск безопасен.

CREATE INDEX IF NOT EXISTS ix_opt_assignments_queue
    ON campaign_assignments (campaign_id, priority DESC, id)
    WHERE status IN ('new', 'callback');

CREATE INDEX IF NOT EXISTS ix_opt_calls_operator_started_outcome
    ON calls (operator_id, started_at DESC, outcome);

CREATE INDEX IF NOT EXISTS ix_opt_calls_started_brin
    ON calls USING BRIN (started_at);

CREATE INDEX IF NOT EXISTS ix_opt_calls_contact_started
    ON calls (contact_id, started_at);

CREATE INDEX IF NOT EXISTS ix_opt_contacts_name_trgm
    ON contacts USING GIN (full_name gin_trgm_ops);

CREATE INDEX IF NOT EXISTS ix_opt_contacts_phone_trgm
    ON contacts USING GIN (phone gin_trgm_ops);

CREATE INDEX IF NOT EXISTS ix_opt_companies_industry_status
    ON companies (industry, status);

-- Эти два индекса создаёт миграция 003. Здесь они повторены, чтобы бенчмарк
-- после DROP INDEX вернул их командой из этого файла.
CREATE INDEX IF NOT EXISTS ix_script_nodes_script_parent
    ON script_nodes (script_id, parent_node_id);

CREATE INDEX IF NOT EXISTS ix_call_steps_node_call
    ON call_steps (node_id, call_id);
