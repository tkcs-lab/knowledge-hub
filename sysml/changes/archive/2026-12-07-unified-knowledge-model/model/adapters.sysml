package Adapters {
    doc /* Adapters to the database, the embedding and blob services, and the metrics output. */

    part def Persistence {
        doc /* Database connection pools (application, indexer and review roles), per caller transactions, the migration runner and the schema migration files. */
    }
    part def EmbedBlobs {
        doc /* Embedding providers behind one factory, and the S3 compatible store that holds record bodies and immutable document revisions. */
    }
    part def Observability {
        doc /* Prometheus style metrics counters and their text output. */
    }

    dependency from Persistence to HubRuntime::AuthOAuth;
}
