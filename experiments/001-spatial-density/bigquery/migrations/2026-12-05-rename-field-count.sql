-- One-off: bronze tables created before 2026-12-05 named this column _field_count.
-- BigQuery renames columns starting with _field_ on load (it arrived as _field_55),
-- so the column is now _source_field_count. Run once with:
--   bq --project_id=computational-experiments --location=US query --use_legacy_sql=false < bigquery/migrations/2026-12-05-rename-field-count.sql
ALTER TABLE `computational-experiments.fcc_asr_bronze.app_at` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.app_co` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.app_ec` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.app_en` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.app_hs` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.app_ra` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.app_re` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.app_rs` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.app_sc` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.det_de` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.det_dp` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.det_dr` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.reg_co` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.reg_en` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.reg_hs` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.reg_ra` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.reg_re` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
ALTER TABLE `computational-experiments.fcc_asr_bronze.reg_sc` RENAME COLUMN IF EXISTS _field_count TO _source_field_count;
