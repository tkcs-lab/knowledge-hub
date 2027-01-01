package Ingestion {
    doc /* Components that bring content, people and groups into the hub. */

    part def Indexer {
        doc /* Runs the job worker lanes that chunk and embed published document revisions and records, process uploaded originals, refresh dataset mirrors and run maintenance jobs such as reindexing and retries. */
    }
    part def DocumentProcessing {
        doc /* Turns an uploaded original into a searchable text in separate, repeatable stages: recognition, derivation, assessment and index building. It keeps the configuration, the attempt and the result of a stage apart and binds every later result to the exact one it was made from. It computes the assessment of the reading and of the derived text from the measurements of the converter, against a fixed list of the checks that apply to each format and pipeline, stores the source facts that the converter measured for the exact result and original, and publishes text and index together through the governance definers. */
    }
    part def Converter {
        doc /* The separate stateless conversion service built on Docling. It recognizes an original, derives Markdown and chunks from a stored recognition, and measures evidence on the reading and on the derived text against the original of its format (the text layer of a PDF, an independent reading of a picture, the markup of an Office or HTML file), together with source facts about text layers and form controls, each as its own operation; the first contract stays for the legacy profile. A second instance of it runs the optional full page enhancement. It holds no database or blob credentials. */
    }
    part def ProfileResolver {
        doc /* Part of the conversion service: lists the options that the installed Docling offers, checks a declarative processing profile against them and against the security policy of the administrator, and returns the effective configuration and what identifies each stage. */
    }
    part def PictureGate {
        doc /* The only way from the converter to the local vision model: it accepts one picture, builds the whole request from the configured model and prompt, holds the model credential, allows only private destinations and returns the answer with its finish reason and token use. It has no database or blob access. */
    }
    part def DocumentGate {
        doc /* The only way from the enhancement instance of the converter to the approved local document model: it accepts one page image, builds the whole request, holds the model credential, allows only the approved private endpoint over an encrypted and authenticated connection (or on the same machine), checks the second hop behind a router, follows no redirect and logs no content. */
    }
    part def Enhancement {
        doc /* The optional second recognition: a durable queue with admission, pause, drain, cancellation and leases that waits for an offline model runtime and hands a finished result over as a candidate. No state of the queue opens a publication rule. It reports stopped admission, a drained queue, an ended converter process and completed model requests separately. */
    }
    part def CandidateReview {
        doc /* Lets a named person evaluate a candidate text and index under that person's own access rights, records a person's verification of an exact text, and promotes, rejects, rolls back or overrides through the governance definers, which hold the fixed conditions of an automatic promotion and read the measured source facts for the further conditions of a policy. */
    }
    part def DirectorySync {
        doc /* Reads people and groups from the configured directory providers, applies the configured rules, stores a snapshot and the list of approvers. */
    }

    dependency from Indexer to HubRuntime::Governance;
    dependency from Indexer to HubRuntime::AuthOAuth;
    dependency from Indexer to DocumentProcessing;
    dependency from Indexer to Enhancement;
    dependency from Indexer to Adapters::Persistence;
    dependency from Indexer to Adapters::EmbedBlobs;
    dependency from Indexer to Adapters::Observability;
    dependency from DocumentProcessing to Converter;
    dependency from DocumentProcessing to HubRuntime::Governance;
    dependency from DocumentProcessing to Adapters::Persistence;
    dependency from DocumentProcessing to Adapters::EmbedBlobs;
    dependency from DocumentProcessing to Adapters::Observability;
    dependency from Converter to PictureGate;
    dependency from Converter to ProfileResolver;
    dependency from Converter to DocumentGate;
    dependency from Enhancement to DocumentProcessing;
    dependency from Enhancement to Converter;
    dependency from Enhancement to Adapters::Persistence;
    dependency from Enhancement to Adapters::EmbedBlobs;
    dependency from Enhancement to Adapters::Observability;
    dependency from CandidateReview to HubRuntime::Governance;
    dependency from CandidateReview to HubRuntime::AuthOAuth;
    dependency from CandidateReview to Adapters::Persistence;
    dependency from DirectorySync to Adapters::Persistence;
    dependency from DirectorySync to Adapters::Observability;
}
