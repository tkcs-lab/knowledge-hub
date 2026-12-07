## REMOVED Requirements

### Requirement: Ingest a record
**Reason**: Records now carry an authority and are written under the key's ingestion policy.
**Migration**: Every hub key gets a policy (`kh key set-policy`); the pilot records are deleted at the cut-over and fed again by n8n.

## ADDED Requirements

### Requirement: Ingest a record under the key's policy
The system SHALL provide `ingest_record`, for hub keys only, which stores one record readable by the key's group when the key's record policy permits the source, the source_ref prefix and the content type, with the authority argument (default the policy default, refused above the policy maximum), the policy's labels added to the given ones, and the policy name stored on the record; dataset mirror records keep the lowest-ranked authority and need no policy.

#### Scenario: Record gets the policy's authority
- **WHEN** a key whose policy default is unverified ingests a record without authority
- **THEN** the record and its chunks carry authority unverified and the record names the policy
