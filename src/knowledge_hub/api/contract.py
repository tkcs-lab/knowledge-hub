"""The route lists of the REST API: one ``ApiRoute`` per path and method (plan 115, 3.7, 3.8)."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel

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

ROUTES_ADMIN: list[ApiRoute] = []  # p2 fills it
