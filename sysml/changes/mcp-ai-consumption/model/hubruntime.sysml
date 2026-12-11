// Serving runtime of the knowledge hub (derived from the code under src/knowledge_hub).
package HubRuntime {
    doc /* The process that answers callers: the web app, the MCP tools, the review page, authentication, knowledge governance and the dataset service. */

    part def AppWiring {
        doc /* Builds the web application and its lifespan, wires pools and clients into one dependency object, and hosts the command line entry point. */
    }
    part def McpTools {
        doc /* The MCP server and its guarded tool implementations: search, documents, source sync, records, datasets and usage reporting. */
    }
    part def AuthOAuth {
        doc /* Verifies caller credentials and runs the built-in OAuth authorization server, including rate limits and the upstream login flow. */
    }
    part def Governance {
        doc /* Authority categories, ingestion policies and their database copy, the immutable revision store with publication and withdrawal, and the audit trail. */
    }
    part def ReviewPage {
        doc /* The approver web page served on the public host: sign-in, the list and diff of pending revisions with the extracted text of processed originals, and approve, reject, request-changes and accept-degraded decisions through the review database role. */
    }
    part def ReaderPage {
        doc /* The read-only document page on the public host: its own sign-in for any person who holds a group, and one document or record shown under that person's own groups, so a citation link opens only what the person may read. */
    }
    part def UploadIngress {
        doc /* The upload endpoint for hub keys: checks the key's policy, size and file type, streams one original to the blob store and records a single-use upload that sync_document consumes. */
    }
    part def Datasets {
        doc /* Tabular datasets: table definitions, row upserts, queries, saved queries and read-only database roles for reporting. */
    }

    dependency from AppWiring to McpTools;
    dependency from AppWiring to AuthOAuth;
    dependency from AppWiring to ReviewPage;
    dependency from AppWiring to UploadIngress;
    dependency from AppWiring to ReaderPage;
    dependency from AppWiring to Ingestion::Indexer;
    dependency from AppWiring to Ingestion::DirectorySync;
    dependency from AppWiring to Adapters::Persistence;
    dependency from AppWiring to Adapters::EmbedBlobs;
    dependency from AppWiring to Adapters::Observability;
    dependency from McpTools to Datasets;
    dependency from McpTools to AuthOAuth;
    dependency from McpTools to Governance;
    dependency from McpTools to Ingestion::Indexer;
    dependency from McpTools to Ingestion::DirectorySync;
    dependency from McpTools to Adapters::Persistence;
    dependency from McpTools to Adapters::EmbedBlobs;
    dependency from McpTools to Adapters::Observability;
    dependency from AuthOAuth to Ingestion::DirectorySync;
    dependency from AuthOAuth to Adapters::Observability;
    dependency from Governance to Adapters::Persistence;
    dependency from Governance to Adapters::EmbedBlobs;
    dependency from ReviewPage to Governance;
    dependency from ReviewPage to AuthOAuth;
    dependency from ReviewPage to Ingestion::DirectorySync;
    dependency from ReviewPage to Adapters::Persistence;
    dependency from ReviewPage to Ingestion::DocumentProcessing;
    dependency from ReaderPage to AuthOAuth;
    dependency from ReaderPage to McpTools;
    dependency from ReaderPage to Ingestion::DirectorySync;
    dependency from ReaderPage to Adapters::Persistence;
    dependency from ReaderPage to Adapters::EmbedBlobs;
    dependency from UploadIngress to AuthOAuth;
    dependency from UploadIngress to Governance;
    dependency from UploadIngress to Adapters::Persistence;
    dependency from UploadIngress to Adapters::EmbedBlobs;
    dependency from McpTools to Ingestion::DocumentProcessing;
    dependency from Datasets to McpTools;
    dependency from Datasets to AuthOAuth;
    dependency from Datasets to Adapters::Persistence;
}
