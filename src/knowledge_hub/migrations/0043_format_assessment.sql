-- 0043: quality version 2, the check set per format and pipeline (plan 163, 3.18 and 3.9).
--
-- * kh.required_checks gains not_applicable: for each check that does not apply to the content type and
--   pipeline, the property of the format that it lacks (check -> reason). The rows of quality version 1 keep
--   the default '{}'. A check is never both required and not applicable.
-- * The rows of quality version 2 for the twelve (content type, pipeline) pairs of version 1 (the table of
--   3.18). The PDF rows equal those of version 1. Pictures now have all nine base checks: their source is
--   the image itself (Tesseract words, ruled lines, drawn boxes). The Office formats and HTML have every
--   base check except table_alignment: a markup cell has a grid position and no box, so a shifted value is
--   found by table_text_coverage. cross_recognition needs a second reading, so only the vlm pipeline has it.
--   The five derived checks apply everywhere.
-- * No assessment is changed or added. kh.auto_eligibility asks for the newest quality version, so every
--   assessment of version 1 is evidence_stale for an automatic promotion from now on; it stays readable, and
--   `kh processing reassess` adds a version 2 row without recognition or derivation.

ALTER TABLE kh.required_checks
    ADD COLUMN not_applicable jsonb NOT NULL DEFAULT '{}',
    ADD CONSTRAINT required_checks_not_applicable_object CHECK (jsonb_typeof(not_applicable) = 'object'),
    ADD CONSTRAINT required_checks_not_applicable_disjoint CHECK (NOT (not_applicable ?| checks));

WITH sets (name, checks) AS (
    VALUES
    ('derived', ARRAY['derived_tables', 'derived_headings', 'derived_unknown_header', 'derived_coverage',
                      'derived_doubt']),
    ('base', ARRAY['table_text_coverage', 'table_header', 'table_groups', 'table_boundary',
                   'table_alignment', 'control_state', 'label_value', 'text_agreement', 'heading_scope']),
    ('markup', ARRAY['table_text_coverage', 'table_header', 'table_groups', 'table_boundary',
                     'control_state', 'label_value', 'text_agreement', 'heading_scope'])
), rows (content_type, pipeline, base, compare, not_applicable) AS (
    VALUES
    ('application/pdf', 'standard', 'base', false, '{"cross_recognition": "no_second_reading"}'::jsonb),
    ('application/pdf', 'vlm', 'base', true, '{}'::jsonb),
    ('image/png', 'standard', 'base', false, '{"cross_recognition": "no_second_reading"}'::jsonb),
    ('image/png', 'vlm', 'base', true, '{}'::jsonb),
    ('image/jpeg', 'standard', 'base', false, '{"cross_recognition": "no_second_reading"}'::jsonb),
    ('image/jpeg', 'vlm', 'base', true, '{}'::jsonb),
    ('image/tiff', 'standard', 'base', false, '{"cross_recognition": "no_second_reading"}'::jsonb),
    ('image/tiff', 'vlm', 'base', true, '{}'::jsonb),
    ('application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'simple', 'markup', false,
     '{"table_alignment": "grid_from_source", "cross_recognition": "no_second_reading"}'::jsonb),
    ('application/vnd.openxmlformats-officedocument.presentationml.presentation', 'simple', 'markup', false,
     '{"table_alignment": "grid_from_source", "cross_recognition": "no_second_reading"}'::jsonb),
    ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'simple', 'markup', false,
     '{"table_alignment": "grid_from_source", "cross_recognition": "no_second_reading"}'::jsonb),
    ('text/html', 'simple', 'markup', false,
     '{"table_alignment": "grid_from_source", "cross_recognition": "no_second_reading"}'::jsonb)
)
INSERT INTO kh.required_checks (quality_version, content_type, pipeline, checks, not_applicable)
SELECT 2, r.content_type, r.pipeline,
       b.checks || CASE WHEN r.compare THEN ARRAY['cross_recognition'] ELSE ARRAY[]::text[] END || d.checks,
       r.not_applicable
  FROM rows r JOIN sets b ON b.name = r.base JOIN sets d ON d.name = 'derived';
