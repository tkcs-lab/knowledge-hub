package Operations {
    doc /* Components for administrators: the web panel and the command line tools. */

    part def AdminPanel {
        doc /* The administration web interface and its API, served as a separate process, for labels, groups, repositories, datasets and pipeline operations. */
    }
    part def AdminSetup {
        doc /* Command line tools that edit the configuration file and provision the database, the forge, the blob store and the embedding service. */
    }

    dependency from AdminPanel to Ingestion::Indexer;
    dependency from AdminPanel to Ingestion::DirectorySync;
    dependency from AdminPanel to HubRuntime::Datasets;
    dependency from AdminPanel to HubRuntime::AuthOAuth;
    dependency from AdminPanel to Adapters::Persistence;
    dependency from AdminSetup to HubRuntime::McpTools;
    dependency from AdminSetup to Ingestion::Indexer;
    dependency from AdminSetup to Ingestion::DirectorySync;
    dependency from AdminSetup to Adapters::Persistence;
    dependency from AdminSetup to Adapters::ForgejoClient;
}
