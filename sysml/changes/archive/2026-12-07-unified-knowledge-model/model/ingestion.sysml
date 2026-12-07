package Ingestion {
    doc /* Components that bring content, people and groups into the hub. */

    part def Indexer {
        doc /* Runs the job worker that chunks and embeds published document revisions and records, refreshes dataset mirrors and runs maintenance jobs such as reindexing and retries. */
    }
    part def DirectorySync {
        doc /* Reads people and groups from the configured directory providers, applies the configured rules, stores a snapshot and the list of approvers. */
    }

    dependency from Indexer to HubRuntime::Governance;
    dependency from Indexer to HubRuntime::AuthOAuth;
    dependency from Indexer to Adapters::Persistence;
    dependency from Indexer to Adapters::EmbedBlobs;
    dependency from Indexer to Adapters::Observability;
    dependency from DirectorySync to Adapters::Persistence;
    dependency from DirectorySync to Adapters::Observability;
}
