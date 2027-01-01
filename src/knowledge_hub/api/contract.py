"""The route lists of the REST API: one ``ApiRoute`` per path and method (plan 115, 3.7, 3.8)."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel

from knowledge_hub.api import admin_models as a
from knowledge_hub.api import models as m


@dataclass(frozen=True)
class ApiRoute:
    method: str
    path: str
    params_model: type[BaseModel] | None
    body_model: type[BaseModel] | None
    answer_model: type[BaseModel] | None  # None: a binary answer
    summary: str


ROUTES_HUB: list[ApiRoute] = [
    ApiRoute("GET", "/api/v1/me", None, None, m.Me, "The signed-in person"),
    ApiRoute("GET", "/api/v1/ui/config", None, None, m.UiConfigAnswer, "Branding and facets (no sign-in)"),
    ApiRoute("GET", "/api/v1/facets", None, None, m.FacetsAnswer, "Facet values with counts"),
    ApiRoute("GET", "/api/v1/documents", m.DocumentListParams, None, m.DocumentPage, "List documents"),
    ApiRoute("GET", "/api/v1/documents/{id}", None, None, m.DocumentDetail, "One document"),
    ApiRoute("GET", "/api/v1/documents/{id}/revisions", None, None, m.RevisionList, "Revision history"),
    ApiRoute(
        "GET", "/api/v1/documents/{id}/content", m.ContentParams, None, m.ContentAnswer, "Readable text"
    ),
    ApiRoute(
        "GET", "/api/v1/documents/{id}/original", m.ContentParams, None, None, "Download the original"
    ),
    ApiRoute("GET", "/api/v1/search", m.SearchParams, None, m.SearchAnswer, "Search"),
    ApiRoute("GET", "/api/v1/records/{id}", None, None, m.RecordDetail, "One record"),
    ApiRoute("GET", "/api/v1/datasets", None, None, m.DatasetsAnswer, "List datasets"),
    ApiRoute(
        "GET", "/api/v1/datasets/{name}/rows", m.DatasetRowsParams, None, m.DatasetRowsAnswer, "Dataset rows"
    ),
    ApiRoute("GET", "/api/v1/reviews", None, None, m.ReviewList, "Pending reviews"),
    ApiRoute("GET", "/api/v1/reviews/{rev}", None, None, m.ReviewDetail, "One proposal"),
    ApiRoute(
        "POST",
        "/api/v1/reviews/{rev}/decision",
        None,
        m.DecisionRequest,
        m.DecisionAnswer,
        "Decide a proposal",
    ),
]

ROUTES_ADMIN: list[ApiRoute] = [
    ApiRoute("GET", "/api/me", None, None, a.AdminMe, "The signed-in administrator"),
    ApiRoute("GET", "/api/ui/config", None, None, m.UiConfigAnswer, "Branding and facets"),
    ApiRoute("GET", "/api/labels", None, None, a.LabelList, "Labels with usage"),
    ApiRoute("GET", "/api/groups", None, None, a.GroupList, "Groups, people and statistics"),
    ApiRoute("GET", "/api/authority", None, None, a.AuthorityAnswer, "Authority levels"),
    ApiRoute("GET", "/api/policies", None, None, a.PolicyList, "Stored policies"),
    ApiRoute("GET", "/api/datasets", None, None, a.DatasetAdminList, "Datasets with columns"),
    ApiRoute("GET", "/api/pipeline", None, None, a.PipelineAnswer, "Indexing pipeline"),
    ApiRoute("GET", "/api/health", None, None, a.HealthAnswer, "Health checks"),
    ApiRoute("POST", "/api/ops", None, a.OpRequest, a.OpAccepted, "Start an operation"),
    ApiRoute("GET", "/api/ops/{id}", None, None, a.OpJob, "State of an operation"),
    ApiRoute(
        "GET", "/api/renditions", a.RenditionListParams, None, a.RenditionPage, "Renditions, newest first"
    ),
    ApiRoute("GET", "/api/renditions/{id}", None, None, a.RenditionRow, "One rendition"),
    ApiRoute(
        "GET", "/api/documents", a.AdminDocumentParams, None, a.AdminDocumentPage, "Documents with state"
    ),
    ApiRoute("GET", "/api/keys", None, None, a.KeyList, "API keys (no secrets)"),
    ApiRoute("GET", "/api/audit", a.AuditParams, None, a.AuditPage, "Audit events"),
    ApiRoute("GET", "/api/usage", a.UsageParams, None, a.UsageAnswer, "Usage counts"),
    ApiRoute("GET", "/api/profiles", None, None, a.ProfileList, "Profiles, problems and the catalogue"),
    ApiRoute("GET", "/api/documents/{id}/stages", None, None, a.DocumentStages, "Stages of one document"),
    ApiRoute(
        "GET", "/api/enhancement/queue", a.QueueParams, None, a.QueueAnswer, "Enhancement queue and rows"
    ),
    ApiRoute("GET", "/api/candidates", a.CandidateParams, None, a.CandidatePage, "Candidates with numbers"),
]
