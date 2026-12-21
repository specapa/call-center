-- Миграция 002: lead_score и федеральный округ компаний, оценка качества звонка.
-- Существующие строки сохраняются и дополняются, а не пересоздаются.

ALTER TABLE companies
    ADD COLUMN lead_score SMALLINT NOT NULL DEFAULT 10;

ALTER TABLE companies
    ADD CONSTRAINT ck_companies_lead_score CHECK (lead_score BETWEEN 0 AND 100);

ALTER TABLE companies
    ADD COLUMN federal_district TEXT;

ALTER TABLE calls
    ADD COLUMN quality_rating SMALLINT;

ALTER TABLE calls
    ADD CONSTRAINT ck_calls_quality_rating
        CHECK (quality_rating IS NULL OR quality_rating BETWEEN 1 AND 5);

-- Разделение региона: субъект остаётся в companies.region,
-- макрорегион выносится в federal_district по уже загруженным данным.
UPDATE companies
SET federal_district = CASE region
    WHEN 'Москва' THEN 'ЦФО'
    WHEN 'Московская область' THEN 'ЦФО'
    WHEN 'Санкт-Петербург' THEN 'СЗФО'
    WHEN 'Калининградская область' THEN 'СЗФО'
    WHEN 'Республика Татарстан' THEN 'ПФО'
    WHEN 'Нижегородская область' THEN 'ПФО'
    WHEN 'Свердловская область' THEN 'УФО'
    WHEN 'Челябинская область' THEN 'УФО'
    WHEN 'Новосибирская область' THEN 'СФО'
    WHEN 'Красноярский край' THEN 'СФО'
    WHEN 'Краснодарский край' THEN 'ЮФО'
    WHEN 'Ростовская область' THEN 'ЮФО'
    WHEN 'Приморский край' THEN 'ДФО'
    WHEN 'Хабаровский край' THEN 'ДФО'
    ELSE 'НЕ ОПРЕДЕЛЁН'
END;

-- Оценка уже совершённых звонков. Новые звонки могут прийти без оценки.
UPDATE calls
SET quality_rating = CASE outcome
    WHEN 'interested' THEN 5
    WHEN 'callback_requested' THEN 4
    WHEN 'rejected' THEN 3
    WHEN 'voicemail' THEN 2
    WHEN 'no_answer' THEN 2
    WHEN 'busy' THEN 2
    WHEN 'wrong_number' THEN 1
    WHEN 'dnc_request' THEN 1
    ELSE NULL
END
WHERE quality_rating IS NULL;

CREATE FUNCTION fn_recalculate_lead_scores()
RETURNS VOID
LANGUAGE plpgsql
AS $fn$
BEGIN
    UPDATE companies co
    SET lead_score = src.score
    FROM (
        SELECT
            co2.id,
            LEAST(
                100,
                GREATEST(
                    0,
                    10
                    + CASE co2.status
                        WHEN 'customer' THEN 20
                        WHEN 'active_lead' THEN 10
                        WHEN 'churned' THEN 0
                        ELSE 5
                      END
                    + LEAST(40, COALESCE(cs.interested_calls, 0) * 10)
                    + CASE WHEN COALESCE(ds.won_deals, 0) > 0 THEN 30 ELSE 0 END
                    - LEAST(20, COALESCE(cs.dnc_contacts, 0) * 10)
                )
            )::SMALLINT AS score
        FROM companies co2
        LEFT JOIN (
            SELECT
                ct.company_id,
                COUNT(DISTINCT cl.id) FILTER (WHERE cl.outcome = 'interested')::INTEGER AS interested_calls,
                COUNT(DISTINCT ct.id) FILTER (WHERE ct.is_dnc)::INTEGER AS dnc_contacts
            FROM contacts ct
            LEFT JOIN calls cl ON cl.contact_id = ct.id
            GROUP BY ct.company_id
        ) cs ON cs.company_id = co2.id
        LEFT JOIN (
            SELECT company_id, COUNT(*) FILTER (WHERE stage = 'won')::INTEGER AS won_deals
            FROM deals
            GROUP BY company_id
        ) ds ON ds.company_id = co2.id
    ) src
    WHERE co.id = src.id;
END;
$fn$;

SELECT fn_recalculate_lead_scores();

REVOKE ALL ON FUNCTION fn_recalculate_lead_scores() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fn_recalculate_lead_scores() TO coldcall_app;
