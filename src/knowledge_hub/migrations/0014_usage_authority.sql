-- 0014: usage events by authority (plan 109, 3.8): min_tier becomes min_authority, the FTS hit counters are
-- renamed. Existing rows are mapped T0 -> authoritative, T0a -> reference, T3 -> unverified.

ALTER TABLE kh.usage_events DROP CONSTRAINT usage_events_min_tier_check;
ALTER TABLE kh.usage_events RENAME COLUMN min_tier TO min_authority;
UPDATE kh.usage_events
   SET min_authority = CASE min_authority
                           WHEN 'T0' THEN 'authoritative'
                           WHEN 'T0a' THEN 'reference'
                           WHEN 'T3' THEN 'unverified'
                           ELSE min_authority
                       END
 WHERE min_authority IS NOT NULL;

ALTER TABLE kh.usage_events RENAME COLUMN t0_fts_hits TO top_fts_hits;
ALTER TABLE kh.usage_events RENAME COLUMN t3_fts_hits TO record_fts_hits;
ALTER TABLE kh.usage_events RENAME CONSTRAINT usage_events_t0_fts_hits_check TO usage_events_top_fts_hits_check;
ALTER TABLE kh.usage_events RENAME CONSTRAINT usage_events_t3_fts_hits_check TO usage_events_record_fts_hits_check;
