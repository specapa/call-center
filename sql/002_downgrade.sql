-- Откат 002. Колонки, добавленные этой ревизией, удаляются.
-- Имя компании, звонки, сделки и остальные данные 001 остаются.

DROP FUNCTION IF EXISTS fn_recalculate_lead_scores();

ALTER TABLE calls DROP CONSTRAINT IF EXISTS ck_calls_quality_rating;
ALTER TABLE calls DROP COLUMN IF EXISTS quality_rating;

ALTER TABLE companies DROP CONSTRAINT IF EXISTS ck_companies_lead_score;
ALTER TABLE companies DROP COLUMN IF EXISTS federal_district;
ALTER TABLE companies DROP COLUMN IF EXISTS lead_score;
