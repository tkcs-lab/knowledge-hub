-- 0045: the texts a rollback would accept now (plan 163, 3.9; review API for candidates, p35b).
--
-- kh.revision_view shows no earlier text: after a promotion the replaced text is 'superseded', and the
-- review role reads no table. A person who rolls back must name the rendition, build and assessment they
-- saw, so an approver needs those ids from the database.
--
-- * kh.rollback_targets(revision) (kh_review): for the published revision of a document, the earlier texts
--   of its original that kh.rollback_rendition would accept now for an ordinary decision, as a JSON array of
--   {rendition, build, assessment, origin, first_active_at}: ids, the origin word and one timestamp, never
--   a text, a name or a finding. The caller must be what kh.rollback_rendition requires: a reviewer person
--   who approves the document's policy in a zone that serves its group (kh.person_may_decide). For anyone
--   else, a missing or withdrawn document, or a revision that is not the published one, the answer is null,
--   the same for all of them. A text that a strict rule holds, that a person rejected, that was never active,
--   that has no figures of the text check, or whose recognition or derivation does not fit is not listed,
--   and nor is one without a build that fits it (a rollback to it would only queue the build).

CREATE FUNCTION kh.rollback_targets(p_revision uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT CASE WHEN NOT kh.person_may_decide(d.audience, d.policy) OR kh.caller_type() IS DISTINCT FROM 'reviewer'
                THEN NULL
                ELSE coalesce((
        SELECT jsonb_agg(jsonb_build_object('rendition', t.id, 'build', t.build, 'assessment', t.assessment,
                                            'origin', t.origin, 'first_active_at', t.first_active_at)
                         ORDER BY t.first_active_at DESC, t.id)
          FROM (SELECT rn.id, rn.origin, rn.first_active_at, kh.text_build(rn.id) AS build,
                       kh.counting_assessment(rn.id) AS assessment
                  FROM kh.renditions rn
                  LEFT JOIN kh.recognitions rec ON rec.id = rn.recognition_id
                 WHERE rn.document_id = d.id AND rn.sha256 = r.sha256
                   AND rn.id <> d.active_rendition
                   AND rn.state IN ('passed', 'degraded', 'superseded')
                   AND rn.first_active_at IS NOT NULL
                   AND jsonb_typeof(rn.quality #> '{metrics,text_integrity}') = 'object'
                   AND NOT (rn.recognition_id IS NULL AND rn.origin <> 'native')
                   AND NOT (rn.recognition_id IS NOT NULL AND rec.state IS DISTINCT FROM 'succeeded')
                   AND NOT (rn.origin = 'enhanced' AND rn.derivation_id IS NULL)
                   AND NOT kh.text_rejected(rn.id)
                   AND cardinality(coalesce(kh.hold_reasons(rn.id, r.content_type, true), '{}')) = 0) t
         WHERE t.build IS NOT NULL), '[]'::jsonb) END
      FROM kh.document_revisions r
      JOIN kh.documents d ON d.id = r.document_id AND d.published_revision = r.id
     WHERE r.id = p_revision AND r.state = 'published' AND d.state <> 'withdrawn'
       AND d.active_rendition IS NOT NULL
$$;
REVOKE EXECUTE ON FUNCTION kh.rollback_targets(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.rollback_targets(uuid) TO kh_review;
