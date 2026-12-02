package Adapters {
    doc /* Adapters to the database, the forge, the embedding and blob services, and the metrics output. */

    part def Persistence {
        doc /* Database connection pools, per caller transactions, the migration runner and the schema migration files. */
    }
    part def ForgejoClient {
        doc /* Clients for the git forge that holds the documents: a reader, a bot account client and an administration client. */
    }
    part def EmbedBlobs {
        doc /* Embedding providers behind one factory, and the S3 compatible store that holds record bodies. */
    }
    part def Observability {
        doc /* Prometheus style metrics counters and their text output. */
    }

    dependency from Persistence to HubRuntime::AuthOAuth;
}
