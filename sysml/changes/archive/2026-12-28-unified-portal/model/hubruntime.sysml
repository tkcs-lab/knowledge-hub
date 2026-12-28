// Serving runtime of the knowledge hub (derived from the code under src/knowledge_hub).
package HubRuntime {
    doc /* The process that answers callers: the web app, the MCP tools, the browser session and REST API of the unified application, the review API, the read page behind citation links, authentication, knowledge governance and the dataset service. */

    part def AppWiring {
        doc /* Builds the web application and its lifespan, wires pools and clients into one dependency object, registers only the interfaces the settings turn on (the MCP endpoint, the browser application and the read page), and hosts the command line entry point. */
    }
    part def McpTools {
        doc /* The MCP server and its guarded tool implementations: search, documents, source sync, records, datasets and usage reporting. */
    }
    part def AuthOAuth {
        doc /* Verifies caller credentials and runs the built-in OAuth authorization server, with administrator-registered confidential clients in the local zone, including rate limits and the upstream login flow. */
    }
    part def TrustZone {
        doc /* The trust zone of a process, public or local, fixed at start: which local-only groups a caller may hold, set on every transaction and checked again by the database. */
    }
    part def Governance {
        doc /* Authority categories, ingestion policies and their database copy, the immutable revision store with publication and withdrawal, and the audit trail. */
    }
    part def ReviewPage {
        doc /* The review API of the unified application, on every instance that serves the application: the list and diff of pending revisions with the extracted text of processed originals, and approve, reject, request-changes and accept-degraded decisions through the review database role; the old review addresses redirect to the application. */
    }
    part def WebSession {
        doc /* Browser sign-in through the upstream OIDC provider, the signed session cookie, the per-request resolution of a person's groups, approver groups and administrator flag, and the CSRF token. */
    }
    part def WebApi {
        doc /* The REST API under /api/v1 for people: capabilities, branding, facets, document lists, details, revision history, content, original downloads and search, with the confidentiality of each item, each inside a caller transaction under row-level security; it also serves the built browser application with its security headers. */
    }
    part def ReaderPage {
        doc /* The read-only document page behind citation links, switched on by its own setting and independent of the browser application: its own sign-in built from the shared browser sign-in and the browser session key, for any person who holds a group, and one document or record shown under that person's own groups, so a citation link opens only what the person may read. */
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
    dependency from AppWiring to WebSession;
    dependency from AppWiring to WebApi;
    dependency from WebSession to AuthOAuth;
    dependency from WebSession to Ingestion::DirectorySync;
    dependency from WebSession to Governance;
    dependency from WebApi to WebSession;
    dependency from WebApi to McpTools;
    dependency from WebApi to Datasets;
    dependency from WebApi to Governance;
    dependency from WebApi to Adapters::Persistence;
    dependency from WebApi to Adapters::EmbedBlobs;
    dependency from ReviewPage to WebSession;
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
    dependency from AuthOAuth to TrustZone;
    dependency from WebSession to TrustZone;
    dependency from ReviewPage to TrustZone;
    dependency from McpTools to TrustZone;
    dependency from TrustZone to Adapters::Persistence;
    dependency from AuthOAuth to Ingestion::DirectorySync;
    dependency from AuthOAuth to Adapters::Observability;
    dependency from Governance to Adapters::Persistence;
    dependency from Governance to Adapters::EmbedBlobs;
    dependency from ReviewPage to Governance;
    dependency from ReviewPage to AuthOAuth;
    dependency from ReviewPage to Ingestion::DirectorySync;
    dependency from ReviewPage to Adapters::Persistence;
    dependency from ReviewPage to Ingestion::DocumentProcessing;
    dependency from ReaderPage to WebSession;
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
