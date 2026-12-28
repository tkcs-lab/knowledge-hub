package Operations {
    doc /* Components for administrators: the web panel and the command line tools. */

    part def AdminPanel {
        doc /* The administration build of the unified application and its API, served as a separate process on its own address with its own sign-in, for groups, labels, datasets, authority categories, policies, processing, hub keys, audit, usage counts and pipeline operations, each operation audited. */
    }
    part def AdminSetup {
        doc /* Command line tools that edit the configuration file, provision the database, the governance tables, the blob store and the embedding service, and administer authority, keys, reindexing and the audit trail. */
    }
    part def Distribution {
        doc /* The product distribution: the compose bundle and the khctl host command shipped in the hub image, the deployment configuration and its rendering, generated internal secrets, the object store bootstrap, full backup and restore, upgrade, the consolidated status and the optional second hub service of the local zone, with separate switches per instance for the browser application, the read page and the MCP endpoint. */
    }

    part def LocalConsumer {
        doc /* The isolated Open WebUI deployment profile: a pinned chat frontend on a network whose only way out is a gateway to the model host and the private hub, with an egress check. */
    }

    dependency from LocalConsumer to HubRuntime::AuthOAuth;
    dependency from LocalConsumer to HubRuntime::McpTools;
    dependency from AdminPanel to Ingestion::Indexer;
    dependency from AdminPanel to Ingestion::DirectorySync;
    dependency from AdminPanel to HubRuntime::Datasets;
    dependency from AdminPanel to HubRuntime::AuthOAuth;
    dependency from AdminPanel to Adapters::Persistence;
    dependency from AdminPanel to HubRuntime::Governance;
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
