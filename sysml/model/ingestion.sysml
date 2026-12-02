package Ingestion {
    doc /* Components that bring documents, people and groups into the hub. */

    part def Indexer {
        doc /* Handles the forge webhook, runs the index job worker, splits documents into chunks and runs maintenance jobs such as rebuilds and retries. */
    }
    part def DirectorySync {
        doc /* Reads people and groups from the configured directory providers, applies the configured rules and stores a snapshot. */
    }

    dependency from Indexer to HubRuntime::McpTools;
    dependency from Indexer to HubRuntime::AuthOAuth;
    dependency from Indexer to Adapters::ForgejoClient;
    dependency from Indexer to Adapters::Observability;
    dependency from DirectorySync to Adapters::Persistence;
    dependency from DirectorySync to Adapters::Observability;
}
