-- 0040: hold, verification and override rules of a policy (plan 163, 3.8 and 3.9).
--
-- A policy can make two rules strict: a required enhancement (enhancement on_request or automatic without
-- provisional: allow) and a required verification (verification: required). Neither is opened by an
-- ordinary approval. The requirements a text does not meet are computed by one internal function,
-- kh.hold_reasons(rendition, content_type, fresh), from the policy of the document, kh.promotions and
-- kh.verifications; the state of kh.enhancements never decides, it only chooses which of the four
-- enhancement reasons people see:
--
-- * the enhancement is required for a native text (an enhanced one meets it): the reason is
--   enhancement_not_available when the policy names no enhancement profile or kh.profile_state says that
--   profile does not take the content type (unsupported_content_type, unsupported_combination);
--   otherwise, by the newest kh.enhancements row of the document and original, enhancement_failed after a
--   failure, enhancement_unresolved after a cancellation or when a person rejected or rolled back an
--   enhanced text of that request, and awaiting_enhancement in every other case (no row, not_queued,
--   queued, running, waiting_runtime, a candidate that waits). A missing policy counts as requiring both.
-- * verification is required and kh.is_verified(rendition) is false: verification_required.
-- * Only converted originals are held (kh.is_processed_type; an unknown content type counts as
--   converted); authored Markdown and plain text follow publish and on_update as before.
-- * A rollback, an override and an accept_native row take clock_timestamp() as created_at (the moment of the
--   insert under the document's lock), so decisions and rollbacks are ordered as they happened.
-- * A decision counts only for what it names (kh.decision_counts): an accept_native, or an override whose
--   stored unmet list names the enhancement, meets the enhancement requirement, and an override whose list
--   names verification_required meets that one; each only for the same document, original and
--   derivation_id (a text without a derivation: the same rendition), and only while no rollback of the
--   document was made after it. A promotion of an enhanced text never meets the requirement for a native
--   one. With fresh (a rollback) no earlier decision counts.
--
-- kh.check_hold raises P0K18 with the first reason as its message and every reason as its detail when a
-- text is held; with the list a person saw (an override) it raises P0K12 unless that list is exactly the
-- present one. Nothing is held when mode is off and verification is none: such a policy behaves as in
-- 0.13.1.
--
-- New versions, copied from their newest definition (0039 for kh.rendition_ready, kh.promote_candidate,
-- kh.rollback_rendition and kh.revision_view, 0035 for kh.publish_revision) and changed only as follows:
--
-- * kh.rendition_ready holds a passed text with the reason, and audits rendition_held with every
--   requirement, before a pending revision is published with it and before a reprocessed native text
--   replaces the active one of the published original. An earlier published text stays.
-- * The bodies of kh.publish_revision (five arguments), kh.promote_candidate and kh.rollback_rendition are
--   now the internal functions kh.publish_revision_as, kh.promote_candidate_as and
--   kh.rollback_rendition_as, with one more argument: the unmet list of an override (null: an ordinary
--   decision). The definers call them with null, so each raises P0K18 for a held text, also with the accept
--   decision for a degraded one; only kh.publish_with_override passes a list. kh.promote_candidate holds
--   a native text under hold too, and kh.rollback_rendition checks its target as fresh.
-- * kh.revision_view computes hold_reason (the first reason), hold_reasons (the list an override names),
--   provisional and may_override. For a pending revision they are those of the shown text, for the
--   published one those of the candidate (a held native replacement or a rollback target is offered
--   there); the candidate also carries its own hold_reasons. may_override is true for a member of the
--   policy's override_approvers when a text is held or the published text is provisional.
--
-- New definers:
--
-- * kh.publish_with_override (kh_review): an approver of the policy, in a zone that serves the group, who is
--   at that moment a member of the policy's override_approvers (the caller's groups of this request;
--   P0K20 otherwise), with a reason of at least ten characters; never with override_approvers null,
--   never for another principal type than reviewer. It names the unmet list it saw, which must be the present one, and otherwise
--   every id and check of the decision it stands for: a pending revision with a native text
--   (kh.publish_revision_as), a text of the published original that was active before (a rollback target,
--   kh.rollback_rendition_as), or any other candidate, a held native replacement included
--   (kh.promote_candidate_as). It writes kh.promotions with the action override and the list in its
--   evidence, and the audit event publication_overridden with the requirements, the person, the reason
--   and the derivation_id.
-- * kh.accept_native (kh_review): the same conditions; it accepts the published provisional native text
--   without the enhancement: kh.promotions action accept_native, audit event enhancement_waived.
-- * kh.provisional(document) (kh_app, kh_review, kh_indexer): null for a document the caller cannot read
--   (kh_indexer reads every one); false when nothing converted is published, the policy has mode off, the
--   active text is enhanced or a counting decision accepted exactly this native text; true otherwise.

-- ---------------------------------------------------------------------------
-- Internal helpers.
-- ---------------------------------------------------------------------------

-- The reason people see while a required enhancement holds a native text. It never decides a hold.
CREATE FUNCTION kh.enhancement_hold_reason(p_rendition uuid, p_content_type text) RETURNS text
    LANGUAGE plpgsql STABLE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rn  kh.renditions%ROWTYPE;
    pol kh.policies%ROWTYPE;
    e   kh.enhancements%ROWTYPE;
BEGIN
    SELECT * INTO rn FROM kh.renditions WHERE id = p_rendition;
    SELECT p.* INTO pol FROM kh.policies p JOIN kh.documents d ON d.policy = p.name WHERE d.id = rn.document_id;
    IF pol.name IS NOT NULL AND (
           pol.enhancement_profile IS NULL
           OR EXISTS (SELECT 1 FROM kh.profile_state s
                       WHERE s.kind = 'profile' AND s.profile = pol.enhancement_profile
                         AND s.content_type = p_content_type AND jsonb_typeof(s.problems) = 'array'
                         AND EXISTS (SELECT 1 FROM jsonb_array_elements(s.problems) x(v)
                                      WHERE x.v ->> 'code' IN ('unsupported_content_type',
                                                               'unsupported_combination')))) THEN
        RETURN 'enhancement_not_available';
    END IF;
    SELECT * INTO e FROM kh.enhancements
     WHERE document_id = rn.document_id AND sha256 = rn.sha256
     ORDER BY updated_at DESC, created_at DESC, id DESC LIMIT 1;
    IF e.state = 'failed' THEN
        RETURN 'enhancement_failed';
    ELSIF e.state = 'cancelled' THEN
        RETURN 'enhancement_unresolved';
    ELSIF e.state = 'succeeded' AND EXISTS (
              SELECT 1 FROM kh.promotions p
                JOIN kh.renditions x ON x.id = CASE WHEN p.action = 'reject' THEN p.to_rendition
                                                    ELSE p.from_rendition END
                JOIN kh.recognitions y ON y.id = x.recognition_id
               WHERE p.document_id = rn.document_id AND p.action IN ('reject', 'rollback')
                 AND y.kind = 'enhanced' AND y.sha256 = rn.sha256 AND y.fingerprint = e.fingerprint) THEN
        RETURN 'enhancement_unresolved';
    END IF;
    RETURN 'awaiting_enhancement';
END $$;
REVOKE EXECUTE ON FUNCTION kh.enhancement_hold_reason(uuid, text) FROM PUBLIC;

-- A person's decision that counts for exactly this text: p_kind enhancement (accept_native, or an override
-- that named the enhancement) or verification (an override that named verification_required); the same
-- document, original and derivation (without a derivation: the same rendition), and no rollback of the
-- document after it.
CREATE FUNCTION kh.decision_counts(p_rendition uuid, p_kind text) RETURNS boolean
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT EXISTS (
        SELECT 1 FROM kh.renditions rn JOIN kh.promotions p ON p.document_id = rn.document_id
         WHERE rn.id = p_rendition AND p.sha256 = rn.sha256
           AND ((rn.derivation_id IS NOT NULL AND p.derivation_id = rn.derivation_id)
                OR (rn.derivation_id IS NULL AND p.derivation_id IS NULL AND p.to_rendition = rn.id))
           AND CASE p_kind
                   WHEN 'enhancement' THEN
                        p.action = 'accept_native'
                        OR (p.action = 'override' AND jsonb_typeof(p.evidence -> 'unmet') = 'array'
                            AND (p.evidence -> 'unmet') ?| ARRAY['awaiting_enhancement', 'enhancement_failed',
                                                                 'enhancement_unresolved',
                                                                 'enhancement_not_available'])
                   WHEN 'verification' THEN
                        p.action = 'override' AND jsonb_typeof(p.evidence -> 'unmet') = 'array'
                        AND (p.evidence -> 'unmet') ? 'verification_required'
                   ELSE false END
           AND NOT EXISTS (SELECT 1 FROM kh.promotions b
                            WHERE b.document_id = p.document_id AND b.action = 'rollback'
                              AND b.created_at > p.created_at))
$$;
REVOKE EXECUTE ON FUNCTION kh.decision_counts(uuid, text) FROM PUBLIC;

-- The strict requirements a text of an original of p_content_type does not meet now, the enhancement
-- reason first. With p_fresh no earlier decision counts (a rollback). Empty: nothing holds it.
CREATE FUNCTION kh.hold_reasons(p_rendition uuid, p_content_type text, p_fresh boolean) RETURNS text[]
    LANGUAGE plpgsql STABLE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rn    kh.renditions%ROWTYPE;
    pol   kh.policies%ROWTYPE;
    v_out text[] := '{}';
BEGIN
    SELECT * INTO rn FROM kh.renditions WHERE id = p_rendition;
    IF NOT FOUND THEN
        RETURN ARRAY['awaiting_enhancement', 'verification_required'];
    END IF;
    IF NOT coalesce(kh.is_processed_type(p_content_type), true) THEN
        RETURN v_out;
    END IF;
    SELECT p.* INTO pol FROM kh.policies p JOIN kh.documents d ON d.policy = p.name WHERE d.id = rn.document_id;
    IF pol.enhancement IS DISTINCT FROM 'off' AND pol.provisional IS DISTINCT FROM 'allow'
       AND rn.origin IS DISTINCT FROM 'enhanced'
       AND (coalesce(p_fresh, true) OR NOT kh.decision_counts(rn.id, 'enhancement')) THEN
        v_out := array_append(v_out, kh.enhancement_hold_reason(rn.id, p_content_type));
    END IF;
    IF pol.verification IS DISTINCT FROM 'none' AND NOT kh.is_verified(rn.id)
       AND (coalesce(p_fresh, true) OR NOT kh.decision_counts(rn.id, 'verification')) THEN
        v_out := array_append(v_out, 'verification_required');
    END IF;
    RETURN v_out;
END $$;
REVOKE EXECUTE ON FUNCTION kh.hold_reasons(uuid, text, boolean) FROM PUBLIC;

-- An ordinary decision (p_unmet null) on a held text raises P0K18 with the reason; an override must name
-- exactly the present list (P0K12 otherwise, also when nothing holds the text). Returns the present list.
CREATE FUNCTION kh.check_hold(p_rendition uuid, p_content_type text, p_unmet text[], p_fresh boolean)
    RETURNS text[]
    LANGUAGE plpgsql STABLE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_now text[] := kh.hold_reasons(p_rendition, p_content_type, p_fresh);
BEGIN
    IF p_unmet IS NULL THEN
        IF cardinality(v_now) > 0 THEN
            RAISE EXCEPTION '%', v_now[1] USING ERRCODE = 'P0K18', DETAIL = array_to_string(v_now, ',');
        END IF;
    ELSIF cardinality(v_now) = 0
          OR ARRAY(SELECT DISTINCT x FROM unnest(v_now) x ORDER BY 1)
             IS DISTINCT FROM ARRAY(SELECT DISTINCT x FROM unnest(p_unmet) x ORDER BY 1) THEN
        RAISE EXCEPTION 'the unmet requirements are not those that were shown' USING ERRCODE = 'P0K12';
    END IF;
    RETURN v_now;
END $$;
REVOKE EXECUTE ON FUNCTION kh.check_hold(uuid, text, text[], boolean) FROM PUBLIC;

-- The caller may set a strict rule of the policy aside: a reviewer person who is a member of its
-- override_approvers in this request, in a zone that serves that group (P0K20 otherwise, always with
-- override_approvers null), with a reason of at least ten characters (22023 otherwise). The caller has
-- already been checked as an approver of the policy.
CREATE FUNCTION kh.check_override_right(p_policy text, p_reason text) RETURNS void
    LANGUAGE plpgsql STABLE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    pol kh.policies%ROWTYPE;
BEGIN
    SELECT * INTO pol FROM kh.policies WHERE name = p_policy;
    IF pol.name IS NULL OR pol.override_approvers IS NULL
       OR kh.caller_type() IS DISTINCT FROM 'reviewer' OR kh.caller_sub() IS NULL
       OR kh.caller_sub() NOT LIKE 'u:%'
       OR NOT coalesce(pol.override_approvers = ANY (kh.caller_audiences()), false)
       OR NOT kh.zone_allows(pol.override_approvers) THEN
        RAISE EXCEPTION 'the caller may not override this policy' USING ERRCODE = 'P0K20';
    END IF;
    IF p_reason IS NULL OR length(btrim(p_reason)) < 10 THEN
        RAISE EXCEPTION 'an override needs a reason of at least ten characters' USING ERRCODE = '22023';
    END IF;
END $$;
REVOKE EXECUTE ON FUNCTION kh.check_override_right(text, text) FROM PUBLIC;

-- The published text of the document is provisional (3.8): null without the document; false when nothing
-- converted is published, the policy has mode off, the active text is enhanced or a counting decision
-- accepted exactly this native text.
CREATE FUNCTION kh.text_provisional(p_doc uuid) RETURNS boolean
    LANGUAGE plpgsql STABLE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    d   kh.documents%ROWTYPE;
    pub kh.document_revisions%ROWTYPE;
    pol kh.policies%ROWTYPE;
    x   kh.renditions%ROWTYPE;
BEGIN
    SELECT * INTO d FROM kh.documents WHERE id = p_doc;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT * INTO pub FROM kh.document_revisions WHERE id = d.published_revision AND state = 'published';
    IF d.state <> 'published' OR pub.id IS NULL OR NOT coalesce(kh.is_processed_type(pub.content_type), true) THEN
        RETURN false;
    END IF;
    SELECT * INTO pol FROM kh.policies WHERE name = d.policy;
    IF pol.name IS NOT NULL AND pol.enhancement = 'off' THEN
        RETURN false;
    END IF;
    SELECT * INTO x FROM kh.renditions WHERE id = d.active_rendition;
    IF x.id IS NULL THEN
        RETURN true;
    END IF;
    IF x.origin = 'enhanced' THEN
        RETURN false;
    END IF;
    RETURN NOT kh.decision_counts(x.id, 'enhancement');
END $$;
REVOKE EXECUTE ON FUNCTION kh.text_provisional(uuid) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- kh.provisional (kh_app, kh_review, kh_indexer).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.provisional(p_doc uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT CASE WHEN EXISTS (SELECT 1 FROM kh.documents d
                              WHERE d.id = p_doc
                                AND (session_user = 'kh_indexer'
                                     OR (d.state = 'published' AND kh.can_read(d.audience)
                                         AND kh.zone_allows(d.audience))))
                THEN kh.text_provisional(p_doc) END
$$;
REVOKE EXECUTE ON FUNCTION kh.provisional(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.provisional(uuid) TO kh_app, kh_review, kh_indexer;

-- ---------------------------------------------------------------------------
-- kh.rendition_ready, from 0039: a strict rule holds the text.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.rendition_ready(p_rendition uuid) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rn        kh.renditions%ROWTYPE;
    d         kh.documents%ROWTYPE;
    n         kh.document_revisions%ROWTYPE;
    pub       kh.document_revisions%ROWTYPE;
    pol       kh.policies%ROWTYPE;
    v_doc     uuid;
    v_restore uuid;
    v_restore_number int;
    v_held    text;
    v_holds   text[];
    v_build   uuid;
    v_pub_same boolean := false;
BEGIN
    SELECT document_id INTO v_doc FROM kh.renditions WHERE id = p_rendition;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'rendition not found' USING ERRCODE = 'P0K13';
    END IF;
    -- the advisory lock first, then the row (3.7)
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_doc));
    SELECT * INTO STRICT d FROM kh.documents WHERE id = v_doc FOR UPDATE;
    -- read again under the document lock
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF d.state = 'withdrawn' THEN
        RETURN jsonb_build_object('action', 'none');
    END IF;
    -- an enhanced result is published only as the active rendition (3.9); a promotion activates it
    IF rn.origin = 'enhanced' AND rn.id IS DISTINCT FROM d.active_rendition THEN
        RETURN jsonb_build_object('action', 'none');
    END IF;

    IF rn.state = 'degraded' THEN
        PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, d.policy,
            jsonb_build_object('rendition', rn.id, 'reasons', coalesce(rn.quality -> 'reasons', '[]'::jsonb)));
        RETURN jsonb_build_object('action', 'held');
    ELSIF rn.state = 'failed' THEN
        PERFORM kh.audit_put('rendition_failed', 'doc:' || d.id, d.policy,
            jsonb_build_object('rendition', rn.id, 'reasons', coalesce(rn.quality -> 'reasons', '[]'::jsonb)));
        RETURN jsonb_build_object('action', 'failed');
    ELSIF rn.state <> 'passed' THEN
        RETURN jsonb_build_object('action', 'none');     -- queued, running or superseded
    END IF;

    -- passed, but an extraction without the figures of the text check publishes and activates nothing
    IF rn.quality #> '{metrics,text_integrity}' IS NULL THEN
        PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, d.policy,
            jsonb_build_object('rendition', rn.id, 'reason', 'not_checked'));
        RETURN jsonb_build_object('action', 'held');
    END IF;

    -- a text that a promotion or a rollback made active is not replaced by another text of the same
    -- original: an approver takes this one with kh.promote_candidate (3.7)
    IF d.active_rendition IS NOT NULL AND rn.id <> d.active_rendition
       AND rn.sha256 IS NOT DISTINCT FROM (SELECT x.sha256 FROM kh.renditions x WHERE x.id = d.active_rendition)
       AND kh.chosen_text_active(d.id) THEN
        PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, d.policy,
            jsonb_build_object('rendition', rn.id, 'reason', 'promoted_text_active',
                               'active', d.active_rendition));
        RETURN jsonb_build_object('action', 'held', 'reason', 'promoted_text_active');
    END IF;

    -- the rendition is of the published content (a reprocessing): a pending update of other content does
    -- not stop its activation below
    IF d.published_revision IS NOT NULL THEN
        SELECT (sha256 IS NOT DISTINCT FROM rn.sha256) INTO v_pub_same
          FROM kh.document_revisions WHERE id = d.published_revision;
    END IF;

    -- passed: the newest pending revision that the policy would publish on its own
    SELECT * INTO n FROM kh.document_revisions
     WHERE document_id = d.id AND state = 'pending'
       AND base_revision IS NOT DISTINCT FROM d.published_revision
       AND publish_rule IN ('now', 'reduced')
     ORDER BY created_at DESC, id DESC LIMIT 1;
    IF FOUND AND NOT (v_pub_same AND n.sha256 IS DISTINCT FROM rn.sha256) THEN
        IF n.sha256 IS DISTINCT FROM rn.sha256 THEN
            -- the rendition belongs to an older pending revision that a newer upload replaced
            UPDATE kh.document_revisions
               SET state = 'stale', decided_at = now()
             WHERE document_id = d.id AND state = 'pending' AND id <> n.id
               AND sha256 = rn.sha256 AND publish_rule IN ('now', 'reduced')
               AND base_revision IS NOT DISTINCT FROM d.published_revision;
            RETURN jsonb_build_object('action', 'none');
        END IF;
        -- the publication checks of 0028, shared with the automatic promotion (kh.publication_rule)
        v_held := kh.publication_rule(n.id) ->> 'reason';
        IF v_held IS NOT NULL THEN
            PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, n.policy,
                jsonb_build_object('rendition', rn.id, 'revision', n.id, 'reason', v_held));
            RETURN jsonb_build_object('action', 'held');
        END IF;
        -- a strict rule of the policy holds the text (3.8); only an override publishes it
        v_holds := kh.hold_reasons(rn.id, n.content_type, false);
        IF cardinality(v_holds) > 0 THEN
            PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, n.policy,
                jsonb_build_object('rendition', rn.id, 'revision', n.id, 'reason', v_holds[1],
                                   'requirements', to_jsonb(v_holds)));
            RETURN jsonb_build_object('action', 'held', 'reason', v_holds[1]);
        END IF;

        -- the index of this text must be ready: a metadata-only revision reuses the active build
        v_build := kh.fitting_build(rn.id);
        IF v_build IS NULL THEN
            PERFORM kh.queue_build(d.id, rn.id);
            RETURN jsonb_build_object('action', 'awaiting_index', 'revision', n.id);
        END IF;

        SELECT * INTO STRICT pol FROM kh.policies WHERE name = n.policy;
        PERFORM kh.revision_make_published(n.id, n.publish_authority, NULL);
        UPDATE kh.renditions SET state = 'superseded'
         WHERE id = d.active_rendition AND id <> rn.id AND state IN ('passed', 'degraded');
        UPDATE kh.documents SET active_rendition = rn.id WHERE id = d.id;
        PERFORM kh.activate_build(d.id, n.id, v_build);
        PERFORM kh.audit_put('published', 'doc:' || d.id, n.policy,
            jsonb_build_object('revision', n.id, 'number', n.number, 'authority', n.publish_authority,
                               'submitter', n.submitted_by_sub, 'approver', NULL,
                               'rendition', rn.id, 'rule', n.publish_rule));
        IF n.publish_authority IS DISTINCT FROM n.authority THEN
            -- a pending revision with the same content restores the requested authority; it shares the
            -- content and so reuses this rendition and its build
            v_restore := gen_random_uuid();
            SELECT coalesce(max(number), 0) + 1 INTO v_restore_number
              FROM kh.document_revisions WHERE document_id = d.id;
            INSERT INTO kh.document_revisions (id, document_id, number, blob_key, sha256, size, content_type,
                title, labels, review_by, supersedes, derived_from, authority, base_revision, source_revision,
                source_url, policy, digest, submitted_by_sub, submitted_by_type, summary, state, publish_rule)
            VALUES (v_restore, d.id, v_restore_number, n.blob_key, n.sha256, n.size, n.content_type, n.title,
                n.labels, n.review_by, n.supersedes, n.derived_from, n.authority, n.id, n.source_revision,
                n.source_url, n.policy,
                kh.revision_digest(n.sha256, n.content_type, pol.kind, n.title, n.labels, n.review_by,
                                   n.supersedes, n.derived_from, n.authority, n.id, n.policy, d.id),
                n.submitted_by_sub, n.submitted_by_type, 'restores authority ' || n.authority, 'pending',
                'pending');
            PERFORM kh.audit_put('submitted', 'doc:' || d.id, n.policy,
                jsonb_build_object('revision', v_restore, 'number', v_restore_number, 'operation', 'update',
                                   'rule', 'pending', 'restores', n.authority));
        END IF;
        RETURN jsonb_build_object('action', 'published', 'revision', n.id, 'restore_revision_id', v_restore);
    END IF;

    -- no such revision: a reprocessing of the published content activates the new rendition
    IF d.published_revision IS NOT NULL THEN
        SELECT * INTO STRICT pub FROM kh.document_revisions WHERE id = d.published_revision;
        IF pub.sha256 IS NOT DISTINCT FROM rn.sha256 AND d.active_rendition IS DISTINCT FROM rn.id THEN
            -- the same rules hold a native replacement of the published text (3.8)
            v_holds := kh.hold_reasons(rn.id, pub.content_type, false);
            IF cardinality(v_holds) > 0 THEN
                PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, pub.policy,
                    jsonb_build_object('rendition', rn.id, 'revision', pub.id, 'reason', v_holds[1],
                                       'requirements', to_jsonb(v_holds)));
                RETURN jsonb_build_object('action', 'held', 'reason', v_holds[1]);
            END IF;
            v_build := kh.fitting_build(rn.id);
            IF v_build IS NULL THEN
                PERFORM kh.queue_build(d.id, rn.id);
                RETURN jsonb_build_object('action', 'awaiting_index', 'revision', pub.id);
            END IF;
            UPDATE kh.renditions SET state = 'superseded'
             WHERE id = d.active_rendition AND state IN ('passed', 'degraded');
            UPDATE kh.documents SET active_rendition = rn.id WHERE id = d.id;
            PERFORM kh.activate_build(d.id, pub.id, v_build);
            PERFORM kh.audit_put('rendition_activated', 'doc:' || d.id, pub.policy,
                jsonb_build_object('rendition', rn.id, 'previous', d.active_rendition));
            RETURN jsonb_build_object('action', 'activated', 'revision', pub.id);
        END IF;
    END IF;
    RETURN jsonb_build_object('action', 'none');
END $$;
REVOKE EXECUTE ON FUNCTION kh.rendition_ready(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.rendition_ready(uuid) TO kh_indexer;

-- ---------------------------------------------------------------------------
-- kh.publish_revision (five arguments), from 0035: its body is kh.publish_revision_as.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.publish_revision_as(p_rev uuid, p_digest text, p_authority text, p_rendition uuid,
                                       p_accept_degraded boolean, p_unmet text[]) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    r      kh.document_revisions%ROWTYPE;
    pol    kh.policies%ROWTYPE;
    d      kh.documents%ROWTYPE;
    rn     kh.renditions%ROWTYPE;
    v_doc  uuid;
    v_auth text;
    v_build uuid;
    done   jsonb;
    v_processed boolean;
    v_accepted  boolean := false;
BEGIN
    -- the advisory lock first; kh.revision_for_decision then locks the row (3.7). An unknown revision takes
    -- no lock and is refused there.
    SELECT document_id INTO v_doc FROM kh.document_revisions WHERE id = p_rev;
    IF FOUND THEN
        PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_doc));
    END IF;
    r := kh.revision_for_decision(p_rev, p_digest);
    SELECT * INTO STRICT pol FROM kh.policies WHERE name = r.policy;
    SELECT * INTO STRICT d FROM kh.documents WHERE id = r.document_id;
    IF d.state = 'withdrawn' OR r.base_revision IS DISTINCT FROM d.published_revision THEN
        RAISE EXCEPTION 'the document changed since this proposal' USING ERRCODE = 'P0K12';
    END IF;
    v_auth := coalesce(nullif(p_authority, ''), r.authority);
    IF kh.authority_rank(v_auth) IS NULL
       OR kh.authority_rank(v_auth) > kh.authority_rank(pol.max_authority) THEN
        RAISE EXCEPTION 'no ingestion policy permits this authority' USING ERRCODE = 'P0K10';
    END IF;

    v_processed := coalesce(kh.is_processed_type(r.content_type), true);    -- unknown: converted (0040)
    IF v_processed THEN
        SELECT * INTO rn FROM kh.renditions
         WHERE id = p_rendition AND document_id = r.document_id AND sha256 = r.sha256
           AND (state = 'passed' OR (state = 'degraded' AND coalesce(p_accept_degraded, false)))
           AND quality #> '{metrics,text_integrity}' IS NOT NULL
           AND (origin <> 'enhanced' OR id = d.active_rendition);
        IF NOT FOUND THEN
            RAISE EXCEPTION 'the extraction is not usable' USING ERRCODE = 'P0K15';
        END IF;
        -- a strict rule of the policy holds the text (3.8), also with the accept decision; only an
        -- override names the list of unmet requirements
        PERFORM kh.check_hold(rn.id, r.content_type, p_unmet, false);
        v_build := kh.fitting_build(rn.id);
        IF v_build IS NULL THEN
            RAISE EXCEPTION 'the index of this text is not ready' USING ERRCODE = 'P0K17';
        END IF;
        IF rn.state = 'degraded' THEN
            UPDATE kh.renditions SET accepted_by = substr(kh.caller_sub(), 3) WHERE id = rn.id;
            v_accepted := true;
        END IF;
    END IF;

    done := kh.revision_make_published(r.id, v_auth, kh.caller_sub());
    IF v_processed THEN
        UPDATE kh.renditions SET state = 'superseded'
         WHERE id = d.active_rendition AND id <> rn.id AND state IN ('passed', 'degraded');
        UPDATE kh.documents SET active_rendition = rn.id WHERE id = r.document_id;
        PERFORM kh.activate_build(r.document_id, r.id, v_build);
        PERFORM kh.audit_put('published', 'doc:' || r.document_id, r.policy,
            jsonb_build_object('revision', r.id, 'number', r.number, 'authority', v_auth,
                               'submitter', r.submitted_by_sub, 'approver', kh.caller_sub(),
                               'rendition', rn.id, 'accepted_degraded', v_accepted));
    ELSE
        INSERT INTO kh.index_jobs (kind, payload)
        VALUES ('index_document', jsonb_build_object('revision_id', r.id));
        PERFORM kh.audit_put('published', 'doc:' || r.document_id, r.policy,
            jsonb_build_object('revision', r.id, 'number', r.number, 'authority', v_auth,
                               'submitter', r.submitted_by_sub, 'approver', kh.caller_sub()));
    END IF;
    RETURN jsonb_build_object('document_id', r.document_id, 'revision_id', r.id, 'number', r.number,
                              'state', 'published', 'authority', v_auth,
                              'previous_revision', done -> 'previous', 'stale', done -> 'stale');
END $$;
REVOKE EXECUTE ON FUNCTION kh.publish_revision_as(uuid, text, text, uuid, boolean, text[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION kh.publish_revision(p_rev uuid, p_digest text, p_authority text, p_rendition uuid,
                                    p_accept_degraded boolean) RETURNS jsonb
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT kh.publish_revision_as(p_rev, p_digest, p_authority, p_rendition, p_accept_degraded, NULL) $$;
REVOKE EXECUTE ON FUNCTION kh.publish_revision(uuid, text, text, uuid, boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.publish_revision(uuid, text, text, uuid, boolean) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.promote_candidate, from 0039: its body is kh.promote_candidate_as.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.promote_candidate_as(p_rendition uuid, p_build uuid, p_assessment uuid, p_revision uuid,
                                        p_digest text, p_authority text, p_accept boolean, p_unmet text[])
    RETURNS jsonb
    LANGUAGE plpgsql VOLATILE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    who        text := kh.caller_sub();
    d          kh.documents%ROWTYPE;
    pol        kh.policies%ROWTYPE;
    rn         kh.renditions%ROWTYPE;
    rec        kh.recognitions%ROWTYPE;
    r          kh.document_revisions%ROWTYPE;
    a          kh.assessments%ROWTYPE;
    v_pending  boolean;
    v_auth     text;
    v_prev     uuid;
    v_prev_b   uuid;
    v_accepted boolean := false;
    v_elig     text[];
    v_id       uuid;
BEGIN
    d := kh.lock_for_person(p_rendition);
    -- read again under the document lock
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    r := kh.shown_revision(d.id, p_revision, p_digest, rn.sha256);
    v_pending := r.state = 'pending';
    IF rn.id IS NOT DISTINCT FROM d.active_rendition THEN
        RAISE EXCEPTION 'the text is already active' USING ERRCODE = 'P0K12';
    END IF;
    IF rn.state NOT IN ('passed', 'degraded')
       OR (rn.state = 'degraded' AND NOT coalesce(p_accept, false))
       OR jsonb_typeof(rn.quality #> '{metrics,text_integrity}') IS DISTINCT FROM 'object'
       OR (rn.recognition_id IS NULL AND rn.origin <> 'native')
       OR (rn.recognition_id IS NOT NULL AND rec.state IS DISTINCT FROM 'succeeded')
       OR (rn.origin = 'enhanced' AND rn.derivation_id IS NULL)
       OR (rn.origin = 'native' AND v_pending)          -- an approver approves a pending native text
       OR kh.text_rejected(rn.id) THEN
        RAISE EXCEPTION 'the text is not usable' USING ERRCODE = 'P0K15';
    END IF;
    a := kh.shown_assessment(rn.id, p_assessment);
    -- a strict rule of the policy holds the text (3.8): a promotion of an enhanced text never meets the
    -- enhancement for a native one, so a native text is held under hold too; only an override names the list
    PERFORM kh.check_hold(rn.id, r.content_type, p_unmet, false);
    IF p_build IS NULL OR NOT kh.build_fits_text(rn.id, p_build) THEN
        IF kh.text_build(rn.id) IS NULL THEN
            PERFORM kh.queue_build(d.id, rn.id);
            RETURN jsonb_build_object('action', 'awaiting_index', 'document_id', d.id, 'rendition', rn.id);
        END IF;
        RAISE EXCEPTION 'the index is not the one that was shown' USING ERRCODE = 'P0K12';
    END IF;

    -- kept as evidence, read before anything changes; it decides nothing for a person
    v_elig := kh.auto_eligibility(rn.id);
    SELECT id INTO v_prev_b FROM kh.index_builds WHERE document_id = d.id AND state = 'active';
    IF rn.state = 'degraded' THEN
        UPDATE kh.renditions SET accepted_by = substr(who, 3) WHERE id = rn.id;
        v_accepted := true;
    END IF;
    IF v_pending THEN
        -- a publication: the checks of kh.publish_revision for the revision the person saw
        r := kh.revision_for_decision(r.id, p_digest);
        SELECT * INTO pol FROM kh.policies WHERE name = r.policy;
        v_auth := coalesce(nullif(p_authority, ''), r.authority);
        IF pol.name IS NULL OR kh.authority_rank(v_auth) IS NULL
           OR kh.authority_rank(v_auth) > kh.authority_rank(pol.max_authority) THEN
            RAISE EXCEPTION 'no ingestion policy permits this authority' USING ERRCODE = 'P0K10';
        END IF;
        PERFORM kh.revision_make_published(r.id, v_auth, who);
        v_prev := kh.switch_text(d.id, r.id, rn.id, p_build);
        PERFORM kh.audit_put('published', 'doc:' || d.id, r.policy,
            jsonb_build_object('revision', r.id, 'number', r.number, 'authority', v_auth,
                               'submitter', r.submitted_by_sub, 'approver', who, 'rendition', rn.id,
                               'accepted_degraded', v_accepted, 'promotion', true));
    ELSE
        v_prev := kh.switch_text(d.id, r.id, rn.id, p_build);
    END IF;

    INSERT INTO kh.promotions (document_id, action, from_rendition, to_rendition, from_build, to_build,
                               assessment_id, sha256, fingerprint, derivation_id, person, evidence)
    VALUES (d.id, 'promote', v_prev, rn.id, v_prev_b, p_build, a.id, rn.sha256, rec.fingerprint,
            rn.derivation_id, lower(substr(who, 3)),
            jsonb_build_object('revision', r.id, 'digest', r.digest, 'published', v_pending,
                               'authority', v_auth, 'origin', rn.origin, 'state', rn.state,
                               'accepted_degraded', v_accepted, 'assessment', a.id,
                               'outcome', a.outcome, 'quality_version', a.quality_version,
                               'checks', kh.check_outcomes(a.checks),
                               'eligibility', to_jsonb(v_elig)))
    RETURNING id INTO v_id;
    PERFORM kh.audit_put('rendition_promoted', 'doc:' || d.id, d.policy,
        jsonb_build_object('promotion', v_id, 'rendition', rn.id, 'previous', v_prev, 'build', p_build,
                           'assessment', a.id, 'revision', r.id, 'origin', rn.origin,
                           'accepted_degraded', v_accepted, 'rule', NULL));
    RETURN jsonb_build_object('action', 'promoted', 'document_id', d.id, 'rendition', rn.id,
                              'previous', v_prev, 'build', p_build, 'revision', r.id,
                              'published', v_pending, 'authority', v_auth, 'promotion', v_id);
END $$;
REVOKE EXECUTE ON FUNCTION kh.promote_candidate_as(uuid, uuid, uuid, uuid, text, text, boolean, text[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION kh.promote_candidate(p_rendition uuid, p_build uuid, p_assessment uuid, p_revision uuid,
                                     p_digest text, p_authority text, p_accept boolean) RETURNS jsonb
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT kh.promote_candidate_as(p_rendition, p_build, p_assessment, p_revision, p_digest, p_authority,
                                         p_accept, NULL) $$;
REVOKE EXECUTE ON FUNCTION kh.promote_candidate(uuid, uuid, uuid, uuid, text, text, boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.promote_candidate(uuid, uuid, uuid, uuid, text, text, boolean) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.rollback_rendition, from 0039: its body is kh.rollback_rendition_as.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.rollback_rendition_as(p_rendition uuid, p_build uuid, p_assessment uuid, p_revision uuid,
                                         p_digest text, p_reason text, p_unmet text[]) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    who      text := kh.caller_sub();
    d        kh.documents%ROWTYPE;
    rn       kh.renditions%ROWTYPE;
    rec      kh.recognitions%ROWTYPE;
    cur      kh.renditions%ROWTYPE;
    cur_rec  kh.recognitions%ROWTYPE;
    r        kh.document_revisions%ROWTYPE;
    a        kh.assessments%ROWTYPE;
    v_prev   uuid;
    v_prev_b uuid;
    v_id     uuid;
BEGIN
    d := kh.lock_for_person(p_rendition);
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    r := kh.shown_revision(d.id, p_revision, p_digest, rn.sha256);
    IF r.state <> 'published' THEN
        RAISE EXCEPTION 'a rollback returns to a text of the published original' USING ERRCODE = 'P0K12';
    END IF;
    IF d.active_rendition IS NULL OR rn.id = d.active_rendition THEN
        RAISE EXCEPTION 'the text is already active' USING ERRCODE = 'P0K12';
    END IF;
    IF rn.state NOT IN ('passed', 'degraded', 'superseded')
       OR rn.first_active_at IS NULL
       OR jsonb_typeof(rn.quality #> '{metrics,text_integrity}') IS DISTINCT FROM 'object'
       OR (rn.recognition_id IS NULL AND rn.origin <> 'native')
       OR (rn.recognition_id IS NOT NULL AND rec.state IS DISTINCT FROM 'succeeded')
       OR (rn.origin = 'enhanced' AND rn.derivation_id IS NULL)
       OR kh.text_rejected(rn.id) THEN
        RAISE EXCEPTION 'the text is not usable' USING ERRCODE = 'P0K15';
    END IF;
    IF p_assessment IS DISTINCT FROM kh.counting_assessment(rn.id) THEN
        RAISE EXCEPTION 'the assessment is not the one that counts' USING ERRCODE = 'P0K12';
    END IF;
    IF p_assessment IS NOT NULL THEN
        a := kh.shown_assessment(rn.id, p_assessment);
    END IF;
    -- a strict rule of the policy holds the target (3.8); after a rollback no earlier decision counts
    PERFORM kh.check_hold(rn.id, r.content_type, p_unmet, true);
    IF p_build IS NULL OR NOT kh.build_fits_text(rn.id, p_build) THEN
        IF kh.text_build(rn.id) IS NULL THEN
            -- rebuilt from the stored chunks; refused until it is ready
            PERFORM kh.queue_build(d.id, rn.id);
            RETURN jsonb_build_object('action', 'awaiting_index', 'document_id', d.id, 'rendition', rn.id);
        END IF;
        RAISE EXCEPTION 'the index is not the one that was shown' USING ERRCODE = 'P0K12';
    END IF;

    SELECT * INTO cur FROM kh.renditions WHERE id = d.active_rendition;
    IF cur.recognition_id IS NOT NULL THEN
        SELECT * INTO cur_rec FROM kh.recognitions WHERE id = cur.recognition_id;
    END IF;
    SELECT id INTO v_prev_b FROM kh.index_builds WHERE document_id = d.id AND state = 'active';
    -- a superseded text comes back in the state its quality says
    UPDATE kh.renditions
       SET state = CASE WHEN quality ->> 'state' IN ('passed', 'degraded') THEN quality ->> 'state'
                        WHEN jsonb_typeof(quality -> 'reasons') = 'array'
                             AND jsonb_array_length(quality -> 'reasons') > 0 THEN 'degraded'
                        ELSE 'passed' END
     WHERE id = rn.id AND state = 'superseded';
    v_prev := kh.switch_text(d.id, r.id, rn.id, p_build);

    -- the row names the original and the recognition fingerprint of the text that was rolled back, so the
    -- automatic rule never repeats it (kh.auto_eligibility, person_decided)
    -- created_at is the moment of the insert under the document's lock, not the start of the transaction,
    -- so a decision and a rollback are ordered as they happened (kh.decision_counts)
    INSERT INTO kh.promotions (document_id, action, from_rendition, to_rendition, from_build, to_build,
                               assessment_id, sha256, fingerprint, derivation_id, person, reason, evidence,
                               created_at)
    VALUES (d.id, 'rollback', v_prev, rn.id, v_prev_b, p_build, a.id, cur.sha256, cur_rec.fingerprint,
            cur.derivation_id, lower(substr(who, 3)), nullif(p_reason, ''),
            jsonb_build_object('revision', r.id, 'digest', r.digest, 'target', rn.id,
                               'target_origin', rn.origin, 'target_derivation_id', rn.derivation_id,
                               'target_fingerprint', rec.fingerprint, 'previous_origin', cur.origin,
                               'assessment', a.id, 'outcome', a.outcome),
            clock_timestamp())
    RETURNING id INTO v_id;
    PERFORM kh.audit_put('rendition_rolled_back', 'doc:' || d.id, d.policy,
        jsonb_build_object('promotion', v_id, 'rendition', rn.id, 'previous', v_prev, 'build', p_build,
                           'revision', r.id));
    RETURN jsonb_build_object('action', 'rolled_back', 'document_id', d.id, 'rendition', rn.id,
                              'previous', v_prev, 'build', p_build, 'revision', r.id, 'promotion', v_id);
END $$;
REVOKE EXECUTE ON FUNCTION kh.rollback_rendition_as(uuid, uuid, uuid, uuid, text, text, text[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION kh.rollback_rendition(p_rendition uuid, p_build uuid, p_assessment uuid, p_revision uuid,
                                      p_digest text, p_reason text) RETURNS jsonb
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT kh.rollback_rendition_as(p_rendition, p_build, p_assessment, p_revision, p_digest, p_reason,
                                          NULL) $$;
REVOKE EXECUTE ON FUNCTION kh.rollback_rendition(uuid, uuid, uuid, uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.rollback_rendition(uuid, uuid, uuid, uuid, text, text) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.revision_view, from 0039: hold_reason, hold_reasons, provisional and may_override.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.revision_view(p_rev uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT jsonb_build_object(
               'id', r.id, 'document_id', r.document_id, 'number', r.number, 'state', r.state,
               'blob_key', r.blob_key, 'sha256', r.sha256, 'size', r.size, 'content_type', r.content_type,
               'title', r.title, 'labels', r.labels, 'review_by', r.review_by, 'supersedes', r.supersedes,
               'derived_from', r.derived_from, 'authority', r.authority, 'base_revision', r.base_revision,
               'source_revision', r.source_revision, 'source_url', r.source_url, 'policy', r.policy,
               'digest', r.digest, 'submitted_by_sub', r.submitted_by_sub,
               'submitted_by_type', r.submitted_by_type, 'summary', r.summary, 'created_at', r.created_at,
               'decided_by', r.decided_by, 'decided_at', r.decided_at, 'decision_note', r.decision_note,
               'published_authority', r.published_authority,
               'audience', d.audience, 'source', d.source, 'source_ref', d.source_ref,
               'document_state', d.state, 'document_authority', d.authority,
               'published_revision', d.published_revision,
               'max_authority', p.max_authority, 'approver_group', p.approver_group,
               'processing', CASE WHEN n.id IS NULL THEN NULL ELSE jsonb_build_object(
                                  'rendition', n.id, 'state', n.state, 'quality', n.quality,
                                  'reasons', coalesce(n.quality -> 'reasons', '[]'::jsonb),
                                  'markdown_key', n.artifacts -> 'markdown' ->> 'key',
                                  'markdown_sha256', n.artifacts -> 'markdown' ->> 'sha256',
                                  'origin', n.origin) END,
               'assessment', kh.assessment_outcome(n.id),
               'index_ready', CASE WHEN kh.is_processed_type(r.content_type)
                                   THEN n.id IS NOT NULL AND kh.fitting_build(n.id) IS NOT NULL END,
               'hold_reason', (CASE WHEN r.state = 'pending' THEN h.shown ELSE h.cand END)[1],
               'hold_reasons', to_jsonb(CASE WHEN r.state = 'pending' THEN h.shown ELSE h.cand END),
               'provisional', h.provisional,
               'may_override', coalesce(dp.override_approvers = ANY (kh.caller_audiences())
                                        AND kh.zone_allows(dp.override_approvers)
                                        AND kh.caller_type() = 'reviewer'
                                        AND (cardinality(CASE WHEN r.state = 'pending' THEN h.shown
                                                              ELSE h.cand END) > 0
                                             OR h.provisional), false),
               'candidate', CASE WHEN c.id IS NULL THEN NULL ELSE jsonb_build_object(
                                  'rendition', c.id, 'origin', c.origin, 'state', c.state, 'quality', c.quality,
                                  'reasons', coalesce(c.quality -> 'reasons', '[]'::jsonb),
                                  'markdown_key', c.artifacts -> 'markdown' ->> 'key',
                                  'markdown_sha256', c.artifacts -> 'markdown' ->> 'sha256',
                                  'derivation_id', c.derivation_id,
                                  'assessment_id', kh.counting_assessment(c.id),
                                  'assessment', kh.assessment_outcome(c.id),
                                  'build', kh.text_build(c.id),
                                  'index_ready', kh.text_build(c.id) IS NOT NULL,
                                  'hold_reasons', to_jsonb(h.cand)) END)
      FROM kh.document_revisions r
      JOIN kh.documents d ON d.id = r.document_id
      JOIN kh.policies p ON p.name = r.policy
      LEFT JOIN kh.policies dp ON dp.name = d.policy
      -- the active rendition when it is of this original, else the newest native one (3.9)
      LEFT JOIN LATERAL (
            SELECT x.* FROM kh.renditions x
             WHERE x.document_id = r.document_id AND x.sha256 = r.sha256
               AND (x.origin = 'native' OR x.id = d.active_rendition)
             ORDER BY (x.id = d.active_rendition) DESC, x.created_at DESC, x.id DESC
             LIMIT 1) n ON true
      -- the candidate: never the shown text, the active one or a rejected one (3.7, 3.9)
      LEFT JOIN LATERAL (
            SELECT x.* FROM kh.renditions x
             WHERE x.document_id = r.document_id AND x.sha256 = r.sha256
               AND x.state IN ('passed', 'degraded')
               AND x.id IS DISTINCT FROM d.active_rendition
               AND x.id IS DISTINCT FROM n.id
               AND (x.origin = 'enhanced' OR n.id IS NOT DISTINCT FROM d.active_rendition)
               AND NOT EXISTS (SELECT 1 FROM kh.promotions q
                                WHERE q.document_id = x.document_id AND q.action = 'reject'
                                  AND q.to_rendition = x.id)
             ORDER BY x.created_at DESC, x.id DESC
             LIMIT 1) c ON true
      -- the strict rules (3.8): of the shown text of a pending revision, and of the candidate (as a rollback
      -- target when it was active before); provisional for the published revision
      LEFT JOIN LATERAL (
            SELECT CASE WHEN r.state = 'pending' AND n.state IN ('passed', 'degraded')
                        THEN kh.hold_reasons(n.id, r.content_type, false) END AS shown,
                   CASE WHEN c.id IS NOT NULL
                        THEN kh.hold_reasons(c.id, r.content_type,
                                             r.state = 'published' AND c.first_active_at IS NOT NULL) END AS cand,
                   CASE WHEN r.state = 'published' AND r.id = d.published_revision
                        THEN kh.text_provisional(d.id) END AS provisional) h ON true
     WHERE r.id = p_rev
       AND kh.zone_allows(d.audience)
       AND kh.caller_sub() LIKE 'u:%'
       AND EXISTS (SELECT 1 FROM kh.approvers a
                    WHERE a.audience = p.approver_group AND a.email = lower(substr(kh.caller_sub(), 3)))
$$;
REVOKE EXECUTE ON FUNCTION kh.revision_view(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.revision_view(uuid) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.publish_with_override (kh_review).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.publish_with_override(p_revision uuid, p_digest text, p_rendition uuid, p_build uuid,
                                         p_assessment uuid, p_authority text, p_accept boolean,
                                         p_unmet text[], p_reason text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    who      text := kh.caller_sub();
    d        kh.documents%ROWTYPE;
    rn       kh.renditions%ROWTYPE;
    rec      kh.recognitions%ROWTYPE;
    r        kh.document_revisions%ROWTYPE;
    a        kh.assessments%ROWTYPE;
    v_path   text;
    v_unmet  text[];
    v_prev   uuid;
    v_prev_b uuid;
    v_build  uuid;
    v_res    jsonb;
    v_id     uuid;
BEGIN
    -- an approver of the policy in a zone that serves the group (P0K13), under the document's locks
    d := kh.lock_for_person(p_rendition);
    PERFORM kh.check_override_right(d.policy, p_reason);
    IF p_unmet IS NULL OR cardinality(p_unmet) = 0 THEN
        RAISE EXCEPTION 'an override names the unmet requirements it sets aside' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    SELECT * INTO r FROM kh.document_revisions WHERE id = p_revision;
    IF r.id IS NULL OR r.document_id <> d.id OR r.sha256 IS DISTINCT FROM rn.sha256
       OR r.state NOT IN ('pending', 'published') OR NOT coalesce(kh.is_processed_type(r.content_type), true) THEN
        RAISE EXCEPTION 'the proposal does not match its digest' USING ERRCODE = 'P0K12';
    END IF;
    IF r.state = 'pending' AND rn.origin = 'native' THEN
        v_path := 'publish';
    ELSIF r.state = 'published' AND rn.id IS DISTINCT FROM d.active_rendition AND rn.first_active_at IS NOT NULL THEN
        v_path := 'rollback';
    ELSE
        v_path := 'promote';
    END IF;
    -- the list the person saw must be the present one; the decision below checks it again
    v_unmet := kh.check_hold(rn.id, r.content_type, p_unmet, v_path = 'rollback');
    v_prev := d.active_rendition;
    SELECT id INTO v_prev_b FROM kh.index_builds WHERE document_id = d.id AND state = 'active';

    -- every other check stays: those of the decision the override stands for
    IF v_path = 'publish' THEN
        v_res := kh.publish_revision_as(p_revision, p_digest, p_authority, p_rendition, p_accept, p_unmet);
    ELSIF v_path = 'rollback' THEN
        v_res := kh.rollback_rendition_as(p_rendition, p_build, p_assessment, p_revision, p_digest, p_reason,
                                          p_unmet);
    ELSE
        v_res := kh.promote_candidate_as(p_rendition, p_build, p_assessment, p_revision, p_digest, p_authority,
                                         p_accept, p_unmet);
    END IF;
    IF v_res ->> 'action' = 'awaiting_index' THEN
        RETURN v_res;      -- nothing changed; the build was queued
    END IF;

    SELECT id INTO v_build FROM kh.index_builds WHERE document_id = d.id AND state = 'active';
    SELECT * INTO a FROM kh.assessments WHERE id = kh.counting_assessment(rn.id);
    INSERT INTO kh.promotions (document_id, action, from_rendition, to_rendition, from_build, to_build,
                               assessment_id, sha256, fingerprint, derivation_id, person, reason, evidence,
                               created_at)
    VALUES (d.id, 'override', v_prev, rn.id, v_prev_b, v_build, a.id, rn.sha256, rec.fingerprint,
            rn.derivation_id, lower(substr(who, 3)), btrim(p_reason),
            jsonb_build_object('unmet', to_jsonb(v_unmet), 'path', v_path, 'revision', r.id,
                               'digest', r.digest, 'origin', rn.origin, 'state', rn.state,
                               'override_approvers', (SELECT override_approvers FROM kh.policies
                                                       WHERE name = d.policy),
                               'assessment', a.id, 'outcome', a.outcome, 'quality_version', a.quality_version,
                               'checks', kh.check_outcomes(a.checks)),
            clock_timestamp())
    RETURNING id INTO v_id;
    PERFORM kh.audit_put('publication_overridden', 'doc:' || d.id, d.policy,
        jsonb_build_object('promotion', v_id, 'requirements', to_jsonb(v_unmet), 'person', lower(substr(who, 3)),
                           'reason', btrim(p_reason), 'derivation_id', rn.derivation_id, 'rendition', rn.id,
                           'revision', r.id, 'path', v_path));
    RETURN jsonb_build_object('action', 'overridden', 'document_id', d.id, 'rendition', rn.id,
                              'revision', r.id, 'published', r.state = 'pending', 'path', v_path,
                              'unmet', to_jsonb(v_unmet), 'promotion', v_id);
END $$;
REVOKE EXECUTE ON FUNCTION kh.publish_with_override(uuid, text, uuid, uuid, uuid, text, boolean, text[], text)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.publish_with_override(uuid, text, uuid, uuid, uuid, text, boolean, text[], text)
    TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.accept_native (kh_review).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.accept_native(p_rendition uuid, p_revision uuid, p_digest text, p_reason text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    who  text := kh.caller_sub();
    d    kh.documents%ROWTYPE;
    rn   kh.renditions%ROWTYPE;
    rec  kh.recognitions%ROWTYPE;
    r    kh.document_revisions%ROWTYPE;
    a    kh.assessments%ROWTYPE;
    v_id uuid;
BEGIN
    d := kh.lock_for_person(p_rendition);
    PERFORM kh.check_override_right(d.policy, p_reason);
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    r := kh.shown_revision(d.id, p_revision, p_digest, rn.sha256);
    IF r.state <> 'published' OR rn.id IS DISTINCT FROM d.active_rendition OR rn.origin <> 'native'
       OR NOT coalesce(kh.text_provisional(d.id), false) THEN
        RAISE EXCEPTION 'the text is not the published provisional text' USING ERRCODE = 'P0K12';
    END IF;
    SELECT * INTO a FROM kh.assessments WHERE id = kh.counting_assessment(rn.id);
    INSERT INTO kh.promotions (document_id, action, to_rendition, assessment_id, sha256, fingerprint,
                               derivation_id, person, reason, evidence, created_at)
    VALUES (d.id, 'accept_native', rn.id, a.id, rn.sha256, rec.fingerprint, rn.derivation_id,
            lower(substr(who, 3)), btrim(p_reason),
            jsonb_build_object('revision', r.id, 'digest', r.digest, 'origin', rn.origin, 'state', rn.state,
                               'override_approvers', (SELECT override_approvers FROM kh.policies
                                                       WHERE name = d.policy),
                               'assessment', a.id, 'outcome', a.outcome),
            clock_timestamp())
    RETURNING id INTO v_id;
    PERFORM kh.audit_put('enhancement_waived', 'doc:' || d.id, d.policy,
        jsonb_build_object('promotion', v_id, 'person', lower(substr(who, 3)), 'reason', btrim(p_reason),
                           'derivation_id', rn.derivation_id, 'rendition', rn.id, 'revision', r.id));
    RETURN jsonb_build_object('action', 'accepted_native', 'document_id', d.id, 'rendition', rn.id,
                              'revision', r.id, 'promotion', v_id);
END $$;
REVOKE EXECUTE ON FUNCTION kh.accept_native(uuid, uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.accept_native(uuid, uuid, text, text) TO kh_review;
