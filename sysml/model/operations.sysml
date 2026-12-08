package Operations {
    doc /* Components for administrators: the web panel and the command line tools. */

    part def AdminPanel {
        doc /* The administration web interface and its API, served as a separate process, for labels, groups, authority categories, policies, datasets and pipeline operations. */
    }
    part def AdminSetup {
        doc /* Command line tools that edit the configuration file, provision the database, the governance tables, the blob store and the embedding service, and administer authority, keys, reindexing and the audit trail. */
    }
    part def Distribution {
        doc /* The product distribution: the compose bundle and the khctl host command shipped in the hub image, the deployment configuration and its rendering, generated internal secrets, the object store bootstrap, full backup and restore, upgrade and the consolidated status. */
    }

    dependency from AdminPanel to Ingestion::Indexer;
    dependency from AdminPanel to Ingestion::DirectorySync;
    dependency from AdminPanel to HubRuntime::Datasets;
    dependency from AdminPanel to HubRuntime::AuthOAuth;
    dependency from AdminPanel to Adapters::Persistence;
    dependency from AdminSetup to HubRuntime::McpTools;
    dependency from AdminSetup to HubRuntime::Governance;
    dependency from AdminSetup to Ingestion::Indexer;
    dependency from AdminSetup to Ingestion::DocumentProcessing;
    dependency from AdminSetup to Ingestion::DirectorySync;
    dependency from AdminSetup to Adapters::Persistence;
    dependency from AdminSetup to Adapters::EmbedBlobs;
    dependency from Distribution to AdminSetup;
    dependency from Distribution to Adapters::Persistence;
    dependency from Distribution to Adapters::EmbedBlobs;
}
