-- 0034: the functions that switch the index of a document (plan 163, 3.7). Nothing calls them yet; 0035
-- and later migrations make the publication definers use them.
--
-- kh.index_fingerprint() (internal): the index fingerprint of the one row of kh.index_identity, computed
-- exactly as processing/fingerprints.index computes it in the hub; null without a row, so no build fits.
--
-- kh.publication_rule(revision) (internal): the publication checks of kh.rendition_ready (0028), copied
-- without its side effects: the stored publish rule and the one the CURRENT policy gives (the stricter
-- applies), source, scope, content type, operation, authority ceiling, the group, and the live submitter
-- key. It answers {rule, reason}; reason null means the revision publishes on its own, any other reason
-- means a person decides: review_required (the stored rule asks for an approver, a revision that
-- kh.rendition_ready does not consider), policy_changed or submitter_revoked (the reasons with which
-- kh.rendition_ready holds).
--
-- kh.activate_build(document, revision, build) (internal, no role may execute it): in one transaction it
-- retires the document's active build, makes the given one active, deletes the document's rows of
-- kh.chunks and inserts those of the build under the given revision, which must be the published one. The
-- owner trigger (chunks_inherit_owner) copies the current labels, authority and group. It raises P0K19
-- unless the document is published with that revision, the build is finished (ready, active or retired)
-- and of the document's active rendition, of the revision's original, of its current group and of the
-- current index identity, and the number of staged rows is the build's.
--
-- kh.refresh_active_build(build) (kh_indexer): the build of the active rendition replaces the chunks
-- without publishing anything, also when it is already active, so a reindex repairs lost chunks. It ignores
-- the quality state and origin of the rendition. Under any other condition it changes nothing and answers
-- {"action": "none"}.
--
-- One lock order: the document's advisory lock first, then its row.

-- ---------------------------------------------------------------------------
-- The index fingerprint of the present index identity.
-- ---------------------------------------------------------------------------

-- Canonical JSON as fingerprints.canonical writes it: sorted keys, no spaces, strings escaped as JSON (to_json
-- escapes the same characters as Python's json.dumps with ensure_ascii off).
CREATE FUNCTION kh.index_fingerprint() RETURNS text
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT encode(sha256(convert_to(
               '{"dimension":' || i.dimension
               || ',"kind":"index","model":' || to_json(i.model)::text
               || ',"provider":' || to_json(i.provider)::text
               || ',"schema_version":' || i.schema_version || '}', 'UTF8')), 'hex')
      FROM kh.index_identity i
$$;
REVOKE EXECUTE ON FUNCTION kh.index_fingerprint() FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- The publication rule of a pending revision.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.publication_rule(p_revision uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    n      kh.document_revisions%ROWTYPE;
    d      kh.documents%ROWTYPE;
    pol    kh.policies%ROWTYPE;
    v_op   text;
    v_cur  text;
    v_rule text;
BEGIN
    SELECT * INTO n FROM kh.document_revisions WHERE id = p_revision;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'revision not found' USING ERRCODE = 'P0K13';
    END IF;
    SELECT * INTO STRICT d FROM kh.documents WHERE id = n.document_id;
    IF n.publish_rule NOT IN ('now', 'reduced') THEN
        -- stored for an approver: kh.rendition_ready never publishes such a revision
        RETURN jsonb_build_object('rule', n.publish_rule, 'reason', 'review_required');
    END IF;

    -- From here on a copy of kh.rendition_ready (0028): the stored rule is re-checked against the CURRENT
    -- policy row, computed as kh.submit_revision computes it, and the stricter of the two applies.
    v_op := CASE WHEN n.base_revision IS NULL THEN 'create' ELSE 'update' END;
    SELECT * INTO pol FROM kh.policies WHERE name = n.policy;
    IF pol.name IS NOT NULL THEN
        IF v_op = 'update' THEN
            v_cur := CASE pol.on_update WHEN 'publish' THEN 'now' WHEN 'publish_reduced' THEN 'reduced'
                                        ELSE 'pending' END;
        ELSE
            v_cur := CASE pol.publish WHEN 'auto' THEN 'now' ELSE 'pending' END;
        END IF;
        v_rule := CASE WHEN 'pending' IN (n.publish_rule, v_cur) THEN 'pending'
                       WHEN 'reduced' IN (n.publish_rule, v_cur) THEN 'reduced'
                       ELSE 'now' END;
    END IF;
    IF pol.name IS NULL OR pol.kind <> 'document' OR pol.audience IS DISTINCT FROM d.audience
       OR NOT EXISTS (SELECT 1 FROM kh.groups g WHERE g.name = d.audience)
       OR (d.source = ANY (pol.sources)) IS NOT TRUE
       OR (cardinality(pol.scope) > 0
           AND NOT EXISTS (SELECT 1 FROM unnest(pol.scope) p WHERE left(d.source_ref, length(p)) = p))
       OR (n.content_type = ANY (pol.content_types)) IS NOT TRUE
       OR (v_op = ANY (pol.operations)) IS NOT TRUE
       OR v_rule NOT IN ('now', 'reduced')
       OR (kh.authority_rank(n.authority) <= kh.authority_rank(pol.max_authority)) IS NOT TRUE
       OR (kh.authority_rank(n.publish_authority) <= kh.authority_rank(pol.max_authority)) IS NOT TRUE
       OR (v_rule = 'reduced'
           AND (kh.authority_rank(n.publish_authority)
                <= kh.authority_rank(pol.reduced_authority)) IS NOT TRUE) THEN
        RETURN jsonb_build_object('rule', coalesce(v_rule, n.publish_rule), 'reason', 'policy_changed');
    END IF;
    -- a revision submitted by a hub key publishes on its own only while that key is live and still bound to
    -- the revision's policy; a workflow revision whose subject is not key:<id> matches no key
    IF (n.submitted_by_sub LIKE 'key:%' OR n.submitted_by_type = 'n8n_workflow')
       AND NOT EXISTS (SELECT 1 FROM kh.api_keys k
                        WHERE 'key:' || k.id = n.submitted_by_sub AND k.revoked_at IS NULL
                          AND (k.expires_at IS NULL OR k.expires_at > now())
                          AND k.policy IS NOT DISTINCT FROM n.policy) THEN
        RETURN jsonb_build_object('rule', v_rule, 'reason', 'submitter_revoked');
    END IF;
    RETURN jsonb_build_object('rule', v_rule, 'reason', NULL);
END $$;
REVOKE EXECUTE ON FUNCTION kh.publication_rule(uuid) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- Activation: the chunks of a build become the document's kh.chunks.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.activate_build(p_document uuid, p_revision uuid, p_build uuid) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    d          kh.documents%ROWTYPE;
    b          kh.index_builds%ROWTYPE;
    v_rev_sha  text;
    v_rend_sha text;
    v_previous uuid;
    v_staged   int;
    v_inserted int;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || p_document));
    SELECT * INTO d FROM kh.documents WHERE id = p_document FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'document % not found', p_document USING ERRCODE = 'P0K13';
    END IF;
    IF d.state <> 'published' OR d.published_revision IS DISTINCT FROM p_revision THEN
        RAISE EXCEPTION 'document % is not published with revision %', p_document, p_revision
            USING ERRCODE = 'P0K19';
    END IF;
    SELECT * INTO b FROM kh.index_builds WHERE id = p_build FOR UPDATE;
    IF NOT FOUND OR b.document_id <> p_document THEN
        RAISE EXCEPTION 'build % is not of document %', p_build, p_document USING ERRCODE = 'P0K19';
    END IF;
    IF b.state NOT IN ('ready', 'active', 'retired') THEN
        RAISE EXCEPTION 'build % is %', p_build, b.state USING ERRCODE = 'P0K19';
    END IF;
    IF b.rendition_id IS DISTINCT FROM d.active_rendition THEN
        RAISE EXCEPTION 'build % is not of the active rendition', p_build USING ERRCODE = 'P0K19';
    END IF;
    SELECT sha256 INTO v_rev_sha FROM kh.document_revisions WHERE id = p_revision;
    SELECT sha256 INTO v_rend_sha FROM kh.renditions WHERE id = b.rendition_id;
    IF v_rev_sha IS DISTINCT FROM v_rend_sha THEN
        RAISE EXCEPTION 'build % is not of the original of revision %', p_build, p_revision
            USING ERRCODE = 'P0K19';
    END IF;
    IF b.audience IS DISTINCT FROM d.audience THEN
        RAISE EXCEPTION 'build % is not of the group of document %', p_build, p_document
            USING ERRCODE = 'P0K19';
    END IF;
    IF b.fingerprint IS DISTINCT FROM kh.index_fingerprint() THEN
        RAISE EXCEPTION 'build % is not of the present index identity', p_build USING ERRCODE = 'P0K19';
    END IF;
    SELECT count(*) INTO v_staged FROM kh.staged_chunks WHERE build_id = p_build;
    IF b.chunks IS NULL OR v_staged <> b.chunks THEN
        RAISE EXCEPTION 'build % has % staged rows, not %', p_build, v_staged, b.chunks
            USING ERRCODE = 'P0K19';
    END IF;

    SELECT id INTO v_previous FROM kh.index_builds
     WHERE document_id = p_document AND state = 'active' AND id <> p_build;
    UPDATE kh.index_builds SET state = 'retired' WHERE id = v_previous;
    IF b.state <> 'active' THEN
        UPDATE kh.index_builds SET state = 'active', activated_at = now() WHERE id = p_build;
    END IF;

    DELETE FROM kh.chunks WHERE document_id = p_document;
    -- the owner columns are written by chunks_inherit_owner from the document as it is now
    INSERT INTO kh.chunks (document_id, revision_id, rendition_id, ordinal, heading_path, text, content_sha,
                           embedding, embedding_model, page_from, page_to, locator,
                           owner_key, owner_created_at, audience)
    SELECT p_document, p_revision, b.rendition_id, s.ordinal, s.heading_path, s.text, s.content_sha,
           s.embedding, s.embedding_model, s.page_from, s.page_to, s.locator, '', now(), ''
      FROM kh.staged_chunks s
     WHERE s.build_id = p_build
     ORDER BY s.ordinal;
    GET DIAGNOSTICS v_inserted = ROW_COUNT;
    IF v_inserted <> b.chunks THEN
        RAISE EXCEPTION 'build % gave % chunks, not %', p_build, v_inserted, b.chunks USING ERRCODE = 'P0K19';
    END IF;
    RETURN jsonb_build_object('build', p_build, 'previous', v_previous, 'revision', p_revision,
                              'chunks', v_inserted);
END $$;
REVOKE EXECUTE ON FUNCTION kh.activate_build(uuid, uuid, uuid) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- Refreshing the index of the active rendition: not a publication.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.refresh_active_build(p_build uuid) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_doc     uuid;
    d         kh.documents%ROWTYPE;
    b         kh.index_builds%ROWTYPE;
    v_pub_sha text;
    v_rn_sha  text;
    v_done    jsonb;
BEGIN
    SELECT document_id INTO v_doc FROM kh.index_builds WHERE id = p_build;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('action', 'none');
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_doc));
    SELECT * INTO d FROM kh.documents WHERE id = v_doc FOR UPDATE;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('action', 'none');
    END IF;
    -- read again under the document lock: a move or a withdrawal deletes the builds
    SELECT * INTO b FROM kh.index_builds WHERE id = p_build;
    IF NOT FOUND OR b.document_id <> d.id THEN
        RETURN jsonb_build_object('action', 'none');
    END IF;
    IF d.state <> 'published' OR d.published_revision IS NULL OR d.active_rendition IS NULL
       OR b.rendition_id <> d.active_rendition
       OR b.state NOT IN ('ready', 'active', 'retired')
       OR b.audience IS DISTINCT FROM d.audience
       OR b.fingerprint IS DISTINCT FROM kh.index_fingerprint() THEN
        RETURN jsonb_build_object('action', 'none');
    END IF;
    SELECT sha256 INTO v_pub_sha FROM kh.document_revisions WHERE id = d.published_revision;
    SELECT sha256 INTO v_rn_sha FROM kh.renditions WHERE id = b.rendition_id;
    IF v_pub_sha IS DISTINCT FROM v_rn_sha THEN
        RETURN jsonb_build_object('action', 'none');
    END IF;
    v_done := kh.activate_build(d.id, d.published_revision, b.id);
    RETURN jsonb_build_object('action', 'refreshed', 'build', b.id, 'revision', d.published_revision,
                              'previous', v_done -> 'previous', 'chunks', v_done -> 'chunks');
END $$;
REVOKE EXECUTE ON FUNCTION kh.refresh_active_build(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.refresh_active_build(uuid) TO kh_indexer;
