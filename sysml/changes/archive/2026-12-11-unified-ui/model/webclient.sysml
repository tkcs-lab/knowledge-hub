// The browser application of the unified UI (derived from the code under web/).
package WebClient {
    doc /* The company-branded browser application built from web/: the reader, review and processing views served by the hub, and the administration build served by the panel. */

    part def UnifiedApplication {
        doc /* The React application: application shell, permission-aware navigation, Knowledge Library, search, document preview, reviews, processing status and the shared API client; one codebase with a reader build and an administration build. */
    }

    dependency from UnifiedApplication to HubRuntime::WebApi;
    dependency from UnifiedApplication to HubRuntime::ReviewPage;
    dependency from UnifiedApplication to Operations::AdminPanel;
}
