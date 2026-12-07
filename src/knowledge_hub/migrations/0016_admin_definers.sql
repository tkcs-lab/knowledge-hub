-- 0016: the admin definers (plan 109, 3.6 and 3.11): kh.set_authority and kh.move_document for kh_migrator
-- (the admin commands connect as kh_migrator and name the administrator in kh.sub), and
-- kh.documents_purge for kh_indexer (kh daily).
--
-- SQLSTATEs: P0K13 not found (no such document or record); 22023 an invalid id or an unknown authority
-- category; P0K0B a dataset mirror record (its category is fixed); P0K12 the document was withdrawn;
-- P0K09 the document is not in from_aud; P0K0A the document is linked (supersede links or a record names
-- it as replacement). A target group that does not exist fails the foreign key, a document of the same
-- identity in the target group the unique key.

-- ---------------------------------------------------------------------------
-- kh.set_authority (kh_migrator): the administrator sets the category of a document or a record.
-- A document keeps its published revision; the category is recorded on that revision as the published
-- authority (a decision field) and on the document, from which the chunks follow by trigger.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.set_authority(p_id text, p_authority text) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_uuid uuid;
    v_old  text;
    v_pol  text;
BEGIN
    IF p_id IS NULL OR p_id !~ '^(doc|rec):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
        RAISE EXCEPTION 'id is invalid' USING ERRCODE = '22023';
    END IF;
    IF kh.authority_rank(p_authority) IS NULL THEN
        RAISE EXCEPTION 'authority is unknown' USING ERRCODE = '22023';
    END IF;
    v_uuid := substr(p_id, 5)::uuid;
    IF left(p_id, 3) = 'doc' THEN
        SELECT authority, policy INTO v_old, v_pol FROM kh.documents WHERE id = v_uuid FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'not found' USING ERRCODE = 'P0K13';
        END IF;
        UPDATE kh.documents SET authority = p_authority, updated_at = now() WHERE id = v_uuid;
        UPDATE kh.document_revisions SET published_authority = p_authority
         WHERE id = (SELECT published_revision FROM kh.documents WHERE id = v_uuid);
    ELSE
        SELECT authority INTO v_old FROM kh.records WHERE id = v_uuid FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'not found' USING ERRCODE = 'P0K13';
        END IF;
        IF EXISTS (SELECT 1 FROM kh.records WHERE id = v_uuid AND dataset_row <> '') THEN
            RAISE EXCEPTION 'record mirrors a dataset row' USING ERRCODE = 'P0K0B';
        END IF;
        UPDATE kh.records SET authority = p_authority WHERE id = v_uuid;
        UPDATE kh.chunks SET authority = p_authority WHERE record_id = v_uuid;
    END IF;
    PERFORM kh.audit_put('authority_changed', p_id, v_pol,
                         jsonb_build_object('from', v_old, 'to', p_authority));
END $$;
REVOKE EXECUTE ON FUNCTION kh.set_authority(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.set_authority(text, text) TO kh_migrator;

-- ---------------------------------------------------------------------------
-- kh.move_document (kh_migrator): move a document, with its revisions and chunks, to another group.
-- The id, the revisions and the blobs stay; only the audience changes (revisions carry none, the chunks
-- follow by trigger). Returns the group the document was in, NULL when there is no such document.
-- A published document is queued for indexing again: whether its chunks are embedded depends on the group.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.move_document(p_doc uuid, p_from text, p_to text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    d kh.documents%ROWTYPE;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || p_doc::text));
    SELECT * INTO d FROM kh.documents WHERE id = p_doc FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF d.state = 'withdrawn' THEN
        RAISE EXCEPTION 'document was withdrawn' USING ERRCODE = 'P0K12';
    END IF;
    IF p_from = p_to OR d.audience <> p_from THEN
        RAISE EXCEPTION 'document is not in from_group' USING ERRCODE = 'P0K09';
    END IF;
    IF d.superseded_by IS NOT NULL OR cardinality(coalesce(d.supersedes, '{}')) > 0
       OR EXISTS (SELECT 1 FROM kh.documents WHERE superseded_by = p_doc)
       OR EXISTS (SELECT 1 FROM kh.records WHERE replaced_by = 'doc:' || p_doc::text) THEN
        RAISE EXCEPTION 'the document is linked to another item' USING ERRCODE = 'P0K0A';
    END IF;
    UPDATE kh.documents SET audience = p_to, updated_at = now() WHERE id = p_doc;
    UPDATE kh.chunks SET audience = p_to WHERE document_id = p_doc;
    IF d.published_revision IS NOT NULL THEN
        INSERT INTO kh.index_jobs (kind, payload)
        VALUES ('index_document', jsonb_build_object('revision_id', d.published_revision));
    END IF;
    PERFORM kh.audit_put('moved', 'doc:' || p_doc, d.policy,
                         jsonb_build_object('from', p_from, 'to', p_to));
    RETURN p_from;
END $$;
REVOKE EXECUTE ON FUNCTION kh.move_document(uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.move_document(uuid, text, text) TO kh_migrator;

-- ---------------------------------------------------------------------------
-- kh.documents_purge (kh_indexer): delete the documents withdrawn more than p_days days ago (their
-- revisions go with them), clear the replacements that name them, and return the blob keys the caller
-- deletes from the object store. Withdrawal already removed the chunks.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.documents_purge(p_days int) RETURNS SETOF text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    d record;
BEGIN
    IF p_days IS NULL OR p_days < 1 THEN
        RAISE EXCEPTION 'days must be at least 1' USING ERRCODE = '22023';
    END IF;
    FOR d IN
        SELECT id, policy FROM kh.documents
         WHERE state = 'withdrawn' AND withdrawn_at < now() - make_interval(days => p_days)
         ORDER BY id
           FOR UPDATE
    LOOP
        RETURN QUERY SELECT blob_key FROM kh.document_revisions WHERE document_id = d.id ORDER BY number;
        UPDATE kh.records SET replaced_by = '' WHERE replaced_by = 'doc:' || d.id::text;
        DELETE FROM kh.chunks WHERE document_id = d.id;
        DELETE FROM kh.documents WHERE id = d.id;
        PERFORM kh.audit_put('purged', 'doc:' || d.id, d.policy, '{}'::jsonb);
    END LOOP;
END $$;
REVOKE EXECUTE ON FUNCTION kh.documents_purge(int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.documents_purge(int) TO kh_indexer;
