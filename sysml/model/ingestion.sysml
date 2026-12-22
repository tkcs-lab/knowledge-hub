package Ingestion {
    doc /* Components that bring content, people and groups into the hub. */

    part def Indexer {
        doc /* Runs the job worker lanes that chunk and embed published document revisions and records, process uploaded originals, refresh dataset mirrors and run maintenance jobs such as reindexing and retries. */
    }
    part def DocumentProcessing {
        doc /* Turns an uploaded original into renditions: sends it to the converter, normalizes and checks the result, stores the derived artifacts, decides passed, degraded or failed and activates a rendition through the governance definers. */
    }
    part def Converter {
        doc /* The separate stateless conversion service built on Docling: it receives one original over the internal network and returns the structured document, the extracted Markdown, chunks with source locations and diagnostics. It holds no database or blob credentials. */
    }
    part def PictureGate {
        doc /* The only way from the converter to the local vision model: it accepts one picture, builds the whole request from the configured model and prompt, holds the model credential, allows only private destinations and returns the answer with its finish reason and token use. It has no database or blob access. */
    }
    part def DirectorySync {
        doc /* Reads people and groups from the configured directory providers, applies the configured rules, stores a snapshot and the list of approvers. */
    }

    dependency from Indexer to HubRuntime::Governance;
    dependency from Indexer to HubRuntime::AuthOAuth;
    dependency from Indexer to DocumentProcessing;
    dependency from Indexer to Adapters::Persistence;
    dependency from Indexer to Adapters::EmbedBlobs;
    dependency from Indexer to Adapters::Observability;
    dependency from DocumentProcessing to Converter;
    dependency from DocumentProcessing to HubRuntime::Governance;
    dependency from DocumentProcessing to Adapters::Persistence;
    dependency from DocumentProcessing to Adapters::EmbedBlobs;
    dependency from DocumentProcessing to Adapters::Observability;
    dependency from Converter to PictureGate;
    dependency from DirectorySync to Adapters::Persistence;
    dependency from DirectorySync to Adapters::Observability;
}
