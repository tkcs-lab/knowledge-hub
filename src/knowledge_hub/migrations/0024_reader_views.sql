-- 0024: reader history definers and the Library indexes (plan 115, 3.9).
--
-- kh_app still has no SELECT on kh.document_revisions or kh.audit_events: the web reader sees revision
-- history only through these two definers. A revision is shown only when the document is published and
-- readable by the caller's groups, the revision was really published at some point (published_authority is set
-- only by a publication; kh.retire_pending also retires never-approved pending proposals with decided_at set,
-- which must stay hidden) and it was created after the document's last move (before a move the content belonged to another group).

CREATE FUNCTION kh.document_history(p_doc uuid) RETURNS SETOF jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT jsonb_build_object(
               'number', r.number, 'title', r.title, 'authority', r.authority,
               'published_authority', r.published_authority, 'state', r.state,
               'approved_by',
               CASE WHEN r.decided_by LIKE 'u:%' THEN substr(r.decided_by, 3) ELSE '' END,
               'published_at', r.decided_at, 'summary', r.summary,
               'source_revision', r.source_revision, 'sha256', r.sha256,
               'content_type', r.content_type, 'size', r.size)
      FROM kh.document_revisions r
     WHERE r.document_id = p_doc
       AND EXISTS (SELECT 1 FROM kh.documents d
                    WHERE d.id = p_doc AND d.state = 'published' AND kh.can_read(d.audience))
       AND r.state IN ('published', 'retired')
       AND r.decided_at IS NOT NULL
       AND r.published_authority IS NOT NULL
       AND r.created_at > coalesce((SELECT max(a.at) FROM kh.audit_events a
                                     WHERE a.action = 'moved' AND a.target = 'doc:' || p_doc::text),
                                   '-infinity'::timestamptz)
     ORDER BY r.number DESC
$$;
REVOKE ALL ON FUNCTION kh.document_history(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.document_history(uuid) TO kh_app;

CREATE FUNCTION kh.reader_revision(p_doc uuid, p_number int) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT jsonb_build_object(
               'blob_key', r.blob_key, 'sha256', r.sha256, 'content_type', r.content_type,
               'size', r.size, 'number', r.number, 'revision_id', r.id)
      FROM kh.document_revisions r
     WHERE r.document_id = p_doc AND r.number = p_number
       AND EXISTS (SELECT 1 FROM kh.documents d
                    WHERE d.id = p_doc AND d.state = 'published' AND kh.can_read(d.audience))
       AND r.state IN ('published', 'retired')
       AND r.decided_at IS NOT NULL
       AND r.published_authority IS NOT NULL
       AND r.created_at > coalesce((SELECT max(a.at) FROM kh.audit_events a
                                     WHERE a.action = 'moved' AND a.target = 'doc:' || p_doc::text),
                                   '-infinity'::timestamptz)
$$;
REVOKE ALL ON FUNCTION kh.reader_revision(uuid, int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.reader_revision(uuid, int) TO kh_app;

CREATE INDEX documents_updated_idx ON kh.documents (updated_at DESC, id);
CREATE INDEX documents_labels_idx ON kh.documents USING gin (labels);
