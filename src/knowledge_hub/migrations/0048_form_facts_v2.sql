-- 0048: version 2 of the source fact no_form_controls (plan 163, 3.17; fix-7 IR06).
--
-- Version 2 confirms less than version 1: an XFA form (xfa_form), an AcroForm without any widget
-- (form_without_widgets) and a form that was not read in full (form_unreadable) are unknown on every page
-- that nothing disproves, where version 1 could confirm them. A version 1 fact may therefore be a confirmed
-- absence that version 2 would not give, so it no longer counts: kh.auto_eligibility and the fact guard read
-- the version of kh.fact_versions, and the hub's ensure_assessment runs evidence again for a rendition whose
-- facts of the current versions are missing. Stored version 1 rows stay (insert only) and are history.

UPDATE kh.fact_versions SET version = 2 WHERE fact = 'no_form_controls';
