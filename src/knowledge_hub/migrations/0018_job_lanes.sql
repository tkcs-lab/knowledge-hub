-- Job leases (a job whose worker died is claimed again) and the process_revision kind.
ALTER TABLE kh.index_jobs
    ADD COLUMN claimed_at timestamptz NULL,
    ADD COLUMN lease_until timestamptz NULL;

ALTER TABLE kh.index_jobs DROP CONSTRAINT index_jobs_kind_check;
ALTER TABLE kh.index_jobs ADD CONSTRAINT index_jobs_kind_check
    CHECK (kind IN ('embed_record', 'dataset_refresh', 'index_document', 'process_revision'));
